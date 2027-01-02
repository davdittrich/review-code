"""Choose lanes, models and caps for one run and write <run>/plan.json (mode 0600). Stdlib only, Python 3.9 grammar.

    plan.py plan --run DIR [--tier lean|quick|standard|deep] {FLAGS}
                                    stdout: one JSON line (status, reason, detail, tier, mode, calls (the entries
                                    {lane, agent, prompt, model, effort, shard[, input: serial mode only]}), skipped,
                                    lost_guarantees, lost_capabilities, confirm, preview, wave_size, verifier,
                                    spec_verifier)
    stdin (optional, not a TTY): key=value lines, keys in CONFIG_KEYS; empty values and `${...}` (an unset
    userConfig reference) are ignored; anything else invalid refuses `bad-config`, naming only the key.
    Off Claude Code (--host), the same lines in ~/.config/review-code/settings apply first; stdin wins.

plan.json (sort_keys): version, agent_prefix, tier, mode (parallel|serial), calls[{lane, axis, agent, model, effort, input, shard,
prompt}], verifier{agent, model, effort}, spec_verifier{...}, caps{max_packs,
wave_size}, max_turns{name: n}, packs, shards[{id, run, files, risk[, ranges{path: [first, last]}: the coverage.py rows of a file
that several shards share]}], skipped[{what, why}], lost_guarantees, tools, lost_capabilities, sota_inventory, preview,
confirm, effective_overrides{key: value}, ai, host (only with a --host other than claude; hosts.py), nit (only with --nit), strict (only with --strict), sweep (only with --sweep), no_text[{path, reason}] (only when an
included file has no line to read). The orchestrator obeys it; report.py reads skipped.
"""
import sys

if sys.version_info < (3, 9):
    print('{"reason": "python-too-old", "status": "refuse"}')
    sys.exit(1)

import contextlib
import fnmatch
import json
import os
import re
import shutil
import tempfile
from typing import NamedTuple, Optional

import coverage
import hosts
import ledger
import report
import sanitize
import target

STDOUT_KEYS = {"status", "reason", "detail", "tier", "mode", "calls", "skipped", "lost_guarantees", "lost_capabilities", "confirm", "preview",
               "wave_size", "verifier", "spec_verifier"}
DEFAULT_TIER = "standard"
# (model, effort) per role. Unvalidated defaults: evals/ holds a harness but no baseline has been recorded to tune them against. The quick and standard
# verifiers are opus so they differ from the sonnet finder: the verifier must not share the finder's model. Routine tiers run sonnet at medium or high,
# deep keeps opus for risky diffs, haiku runs only at high (README, "Why these models").
TIERS = {
    "lean": {"lanes": ("standards",), "finder": ("opus", "medium"), "verifier": ("sonnet", "high"),
             "max_packs": 2},  # cleanup only: no Defects or Spec lane
    "quick": {"lanes": ("defects", "standards"), "finder": ("sonnet", "medium"), "verifier": ("opus", "medium"),
              "max_packs": 2},
    "standard": {"lanes": ("defects", "standards", "spec"), "finder": ("sonnet", "high"),
                 "verifier": ("opus", "medium"), "max_packs": 4},
    "deep": {"lanes": ("defects", "standards", "spec", "sota"), "finder": ("opus", "xhigh"),
             "verifier": ("sonnet", "high"), "max_packs": 9},
}
SETTING_TIERS = tuple(t for t in TIERS if t != "lean")  # lean is flag-only: a setting may not hold it
STANDARDS_DEFAULT = ("haiku", "high")  # the Standards lane never reports Blocking and its findings are verified; every tier
LANE_AGENT = {"defects": "finder", "standards": "standards", "spec": "spec", "sota": "sota"}  # agent name; the prefix is a plugin option
PREFIX_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
NAV_MAX = 300
# Ceilings, not per-tier values: maxTurns is frontmatter-only (sub-agents doc), so a call cannot lower it.
MAX_TURNS = {"finder": 40, "standards": 60, "spec": 30, "sota": 20, "verifier": 30, "spec-verifier": 30}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
ALIASES = ("opus", "sonnet", "haiku", "fable")  # the family aliases plugin.json offers
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/()\[\]-]{0,63}")
CAP_BOUNDS = {"max_packs": (1, 9)}
CONFIG_KEYS = {"default_tier", "finder_model", "finder_effort", "standards_model", "standards_effort", "verifier_model",
               "verifier_effort", "agent_prefix", "nav_hint"} | set(CAP_BOUNDS)
MAX_STDIN = 65536
SETTINGS = "~/.config/review-code/settings"  # hosts without plugin settings (--host); key=value lines as on stdin


def parse_config(text):
    """Validated {key: value} from key=value lines. Never echoes a rejected value (T-04-18)."""
    cfg = {}
    for line in text.splitlines():
        key, eq, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if not (key or eq or val):
            continue
        if not eq or key not in CONFIG_KEYS:
            raise target.Refuse("bad-config", "unknown or malformed config line")
        if not val or val.startswith("${"):
            continue  # unset userConfig reference: the tier's value stands
        if key == "nav_hint":  # free text: sanitized, never refused
            while "${" in val:  # one pass can join "$" and "{" into a new opener
                val = val.replace("${", "")
            hint = " ".join(val.split())[:NAV_MAX].strip()
            if hint:
                cfg[key] = hint
            continue
        if key == "agent_prefix":
            ok = PREFIX_RE.fullmatch(val) is not None
        elif key in CAP_BOUNDS:
            lo, hi = CAP_BOUNDS[key]
            ok = re.fullmatch(r"[0-9]{1,4}", val) is not None and lo <= int(val) <= hi
        elif key.endswith("_model"):
            ok = MODEL_RE.fullmatch(val) is not None
        else:
            ok = val in (EFFORTS if key.endswith("_effort") else SETTING_TIERS)
        if not ok:
            why = ": lean is available only as the --lean flag" if (key, val) == ("default_tier", "lean") else ""
            raise target.Refuse("bad-config", "invalid value for " + key + why)
        cfg[key] = int(val) if key in CAP_BOUNDS else val
    return cfg


def _parse_capped(fh):
    text = fh.read(MAX_STDIN + 1)
    if len(text) > MAX_STDIN:
        raise target.Refuse("bad-config", "config input too large")
    return parse_config(text)


def _read_config(host="claude"):
    cfg = {}
    if hosts.off_claude({"host": host}):
        try:
            with open(os.path.expanduser(SETTINGS), encoding="utf-8") as fh:
                cfg = _parse_capped(fh)
        except FileNotFoundError:
            pass
    if sys.stdin is not None and not sys.stdin.isatty():
        cfg.update(_parse_capped(sys.stdin))
    return cfg

# Domain packs. Row: (name, file globs, content regex, content rule applies only to files matching these globs).
# A file matches by glob (on the path or its base name) or by the regex over its scanned lines: the added lines of
# change.diff for a change target, the first SCAN_BYTES of its scope rows for path and repo targets. Heuristics: a
# hit loads a pack for the lane to read, it is never a finding. llm-generated-code loads only through the ai flag
# or the deep tier (ccr-contract: authorship is not knowable from a diff). Names come from this table only.
RISK_TOKENS = ("auth", "login", "passw", "secret", "token", "crypt", "session", "admin", "payment", "billing",
               "upload", "sql", "migrat", "exec", "shell", "serial", "pickle", "permission")
# security-owasp applies by path too: the risk words, minus the two that name their own packs. shortcut: lowercase
# paths only (fnmatchcase), upgrade when a repo names its auth files in capitals.
OWASP_PATHS = tuple("*%s*" % t for t in RISK_TOKENS if t not in ("sql", "migrat"))
LLM_PACK = "llm-generated-code"
PACKS = (
    ("python", ("*.py", "pyproject.toml"), None, None),
    ("r", ("*.R", "*.r", "*.Rmd", "*.rmd", "DESCRIPTION", "NAMESPACE"), None, None),
    ("js-ts", ("*.js", "*.jsx", "*.ts", "*.tsx", "*.mjs", "*.cjs", "package.json"), None, None),
    ("sql", ("*.sql",), re.compile(
        r"\.(?:executemany|executescript)\("
        r"|(?:\b|_)(?:db|conn|connection|client|pool|knex|session|sequelize|engine|cursor|cur|tx|trx)(?:\(\))?\.(?:execute|query)\("
        r"|\.execute\(\s*\w{0,2}[\"']+\s*(?i:select|insert\s+into|update\s+\w+|delete\s+from|with|create|alter|drop|truncate|pragma)\b"
        r"|\.objects\.(?:all|filter|get|exclude|values|raw|create|bulk_create|select_related|prefetch_related|get_or_create"
        r"|update_or_create|annotate|aggregate|order_by|count|first|last|exists|in_bulk|using)\("
        r"|\bSELECT\b[^\n]*\bFROM\b"), None),
    ("data-migrations", ("migrations/*", "*/migrations/*", "migrate/*", "*/migrate/*", "alembic/*", "*/alembic/*"),
     re.compile(r"\b(?:CREATE|ALTER|DROP|TRUNCATE)\b", re.I), ("*.sql",)),
    ("security-owasp", OWASP_PATHS, re.compile(
        r"\bsubprocess\b|\beval\(|\bexec\(|innerHTML|\bpickle\b|yaml\.load\b|os\.system\b"
        r"|\b(?:select|insert\s+into|update|delete\s+from)\b[^\n]*(?:[\"']\s*(?:%|\+)|\.format\(|\{[^{}]*\})", re.I), None),
    ("concurrency", (), re.compile(
        r"\b(?:[Tt]hread\w*|asyncio|await|\w*Lock|[Mm]utex|goroutine|Promise\.all|multiprocessing)\b"), None),
    ("api-compat", ("__init__.py", "index.ts", "index.js", "openapi*", "*.proto", "NAMESPACE", "package.json"), None, None),
    ("test-quality", ("test_*.py", "*_test.*", "*.test.*", "*.spec.*", "*_spec.rb", "*Tests.cs", "tests/*", "*/tests/*",
                      "__tests__/*", "*/__tests__/*"), None, None),
    (LLM_PACK, (), None, None),
)
SCAN_BYTES = 65536  # per file read for content rules
LINE_MAX = 2000  # per line, so the regexes above stay cheap on a minified line
REFS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "references")


def _glob(path, globs):
    base = path.rpartition("/")[2]
    return any(fnmatch.fnmatchcase(path, g) or fnmatch.fnmatchcase(base, g) for g in globs)


def _counts(tj, blobs):
    """{path: newline count of its pinned blob} for `blobs` ({path: (size, blob id)}), from one `cat-file --batch`: the reviewed
    content, whatever the checkout holds now (review-code-zcrc, l895). A blob over MAX_FILE gives none."""
    count = {oid: None if data is None else data.count(b"\n")  # reduced per blob: peak memory is one blob
             for oid, _, data in ledger._blob_stream(tj["repo"], sorted({oid for _, oid in blobs.values()}))}
    return {p: count[oid] for p, (_, oid) in blobs.items() if count.get(oid) is not None}


def _scan_lines(run, tj):
    """{path: [(line number, text)]} of the added lines of change.diff of the included files, up to SCAN_BYTES per file."""
    inc, out = set(tj["included"]), {}
    with open(os.path.join(run, "change.diff"), encoding="utf-8", errors="replace") as fh:
        diff, used = fh.read(), {}
    for _, path, tag, _, n, body, _ in sanitize.walk(diff):
        if tag == "+" and path in inc and used.get(path, 0) < SCAN_BYTES:
            used[path] = used.get(path, 0) + len(body) + 1
            out.setdefault(path, []).append((n, body[:LINE_MAX]))
    return out


def _spool(tj, blobs, fh):
    """Write the scope text of every included file of a path or repo target to the binary file `fh`, a file above SHARD_BYTES in pieces,
    and keep nothing else of a file than its head. Returns ({path: [([first row, last row], offset, bytes)]}, {path: [(line number,
    text)] of its rows up to SCAN_BYTES}, {path: line count}, {path: reason}); a file without text has only its reason."""
    pieces, heads, counts, no_text = {}, {}, {}, {}
    for p, rows, why in coverage.files(tj, blobs):
        pieces[p], used = [], 0
        if not rows:
            no_text[p] = why
        for (span,) in coverage.cut(rows, [[1, len(rows)]], SHARD_BYTES):
            at = fh.tell()
            pieces[p].append((span, at, fh.write(coverage.render(rows, [span]).encode("utf-8"))))
        for r in rows:
            counts[p] = r.line
            if used < SCAN_BYTES:
                used += len(r.text) + 1
                heads.setdefault(p, []).append((r.line, r.text))
        rows = None  # the next file is read while none is held here
    return pieces, heads, counts, no_text


def _match_packs(files, lines, with_llm):
    """[(pack name, sorted matching files)] ranked by file count descending, then PACKS order."""
    found = []
    for name, globs, rx, only in PACKS:
        if name == LLM_PACK:
            hit = list(files) if with_llm else []
        else:
            hit = [p for p in files if _glob(p, globs) or (rx is not None and (only is None or _glob(p, only))
                                                          and any(rx.search(t) for _, t in lines.get(p, ())))]
        if hit:
            found.append((name, sorted(hit)))
    return sorted(found, key=lambda f: -len(f[1]))  # stable: PACKS order breaks ties


def _ref(*parts):
    with open(os.path.join(REFS, *parts), encoding="utf-8") as fh:
        return fh.read()


def _put_sections(path, sections):
    """Replace or append `## head` sections at the end of a run input file; a rerun never doubles one."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    for head, _ in sections:  # a body of None only removes the section
        text = re.sub(r"^## %s\n.*?(?=^## |\Z)" % re.escape(head), "", text, flags=re.M | re.S)
    target.write_private(path, text.rstrip("\n") + "".join("\n\n## %s\n\n%s\n" % hb for hb in sections if hb[1] is not None))


NIT_MARK = "\n<!-- review-code:nit-mode -->\n"  # spec.md prose passes sanitize_prose, which removes every HTML comment: author text cannot hold this


def _put_spec_modes(path, nit, strict):
    """The Spec lane's `## Scope`, `## Nit mode` and `## Strict mode` sections (the last two text or None), appended after NIT_MARK and removed from the last mark to the end,
    whatever wording an earlier run wrote: spec.md holds change-author text, which a heading-based strip could eat."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    i = text.rfind(NIT_MARK)
    text = text[:i] if i >= 0 else text
    target.write_private(path, text + NIT_MARK + "\n".join("## %s\n\n%s\n" % hb for hb in (
        ("Scope", SCOPE_SPEC), ("Nit mode", nit), ("Strict mode", strict)) if hb[1]))


def _put_nav(path, hint):
    """One `Navigation preference:` line at the end of a lane input file. _install_packs ran just before and cut the end of
    the file from its first section, an earlier line included, so nothing is searched in text the change author wrote."""
    if hint:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\nNavigation preference: " + hint + "\n")


SCOPE = "Scope file: %s (%d lines). " + coverage.READ + "\n"
SCOPE_TREE = SCOPE + coverage.ROW % "`line`"
SCOPE_DIFF = SCOPE + "In a finding, `line` is counted from the hunk header, not the number that the tool adds."
SCOPE_SPEC = "Scope file: this file. " + coverage.READ + """
`spec_line` is the number that the tool adds here. In a finding, `line` is a line of the reviewed file."""
NIT_MODE = """The lane may also report `nit` findings, of two kinds.
- A rule nit: category `convention`, severity `nit`, with `rule` and `rule_source` exactly as for a convention finding.
- A norm nit: category `norm`, severity `nit`, with `norm_for` (the idiom most lines use), `norm_against` (the idiom the
  quoted line uses; the quote must contain it) and `norm_glob` (a file glob such as `*.py`). All three are literal
  strings, never patterns. The skill counts lines in the pinned tree and the finding stands only with at least 20 lines naming
  either idiom and `norm_for` the majority, so do not send a norm you did not see on many lines.
Changed lines only (a repo or path target: the files under review). Never report what a linter, formatter or CI of the repo enforces. No rule and no counted norm means no finding."""
NIT_DEFECTS = """Severity `nit` is allowed here, in addition to the severities in your prompt. A nit is a defect of trivial impact that you traced: a misleading name,
dead code, a branch nothing reaches, an unchecked edge that a reachable input trips. It keeps its own category and the whole gate
(file:line, quote, concrete trigger, evidence). A concern you could not trace is not a nit. Changed lines only (a repo or path target: the files under review)."""
NIT_SPEC = """Severity `nit` is allowed here, beside the severities above: a minor deviation from a quoted spec line, with its `spec_line`
and a `spec-*` category as for any Spec finding. Changed lines only (a repo or path target: the files under review)."""
STRICT_MODE = """Under `--strict` a concern you read from the source but did not trace end to end keeps its real severity: send it at that
severity, never lowered to `suggestion` for lack of a full trace. It still needs `file:line`, the quote and a concrete trigger; a concern
with no trigger you can name is not sent. The verifier decides whether it stands. Changed lines only."""
NIT_ONLY = "\nThis run reports nits only (`--nit --lean`): send severity `nit` and no other severity."


class Modes(NamedTuple):
    """The mode texts of one plan."""
    nit: Optional[str] = None
    strict: Optional[str] = None


def _install_packs(run, packs, modes=Modes(), scope=None):
    """Copy packs [(name, files)] and smells.md under run/inputs and list them in the defects and standards inputs;
    scope and the modes are the Scope, Nit mode and Strict mode section text for the standards input (None drops a stale one)."""
    nit, strict = modes
    inp = os.path.join(run, "inputs")
    shutil.rmtree(os.path.join(inp, "packs"), ignore_errors=True)
    for name, _ in packs:
        ledger.write(os.path.join(inp, "packs", name + ".md"), _ref("packs", name + ".md"))
    ledger.write(os.path.join(inp, "smells.md"), _ref("smells.md"))
    listed = "\n".join("- " + json.dumps(os.path.join(inp, "packs", n + ".md")) for n, _ in packs) or "none"
    _put_sections(os.path.join(inp, "defects.md"), [("Scope", scope), ("Domain packs", listed), ("Nit mode", NIT_DEFECTS if nit else None),
                                                       ("Strict mode", strict)])
    _put_spec_modes(os.path.join(inp, "spec.md"), NIT_SPEC if nit else None, strict)
    _put_sections(os.path.join(inp, "standards.md"), [
        ("Scope", scope), ("Domain packs", listed), ("Smells", "- " + json.dumps(os.path.join(inp, "smells.md"))),
        ("Nit mode", nit), ("Strict mode", strict)])


SHARD_BYTES = coverage.SIZES[0]  # about 100k tokens: lanes told to read their scope read all of it at this size
CHURN_DAYS = 180  # about two release cycles
CHURN_COMMITS = 5000  # shortcut: only the last 5000 commits count, upgrade when a monorepo needs more


def _groups(files, size, cap=None):
    """Ordered file lists: top-level directory groups (root files form "."), a group above SHARD_BYTES split by its
    second path component, each cut in path order at SHARD_BYTES and at `cap` files (default ledger.CAP_FIND, so no shard's input
    list is cut off; a diff lane also opens the source around each hunk, so a diff gives its turn limit), small groups packed
    first-fit decreasing up to the same limits (shards ordered by first path). Only a single larger file exceeds SHARD_BYTES."""
    by = {}
    for p in sorted(files):
        by.setdefault(p.split("/")[0] if "/" in p else ".", []).append(p)
    groups = []
    for top in sorted(by):
        if top != "." and sum(size[p] for p in by[top]) > SHARD_BYTES:
            sub = {}
            for p in by[top]:
                parts = p.split("/")
                sub.setdefault(parts[1] if len(parts) > 2 else ".", []).append(p)
            groups += [sub[k] for k in sorted(sub)]
        else:
            groups.append(by[top])
    cap, runs = cap or ledger.CAP_FIND, []
    for g in groups:
        n = 0
        for i, p in enumerate(g):
            if i == 0 or len(runs[-1]) == cap or n + size[p] > SHARD_BYTES:
                runs.append([])
                n = 0
            runs[-1].append(p)
            n += size[p]
    groups = runs
    bins = []  # first-fit decreasing: a small group fills an earlier gap, so fewer shards (each pays a fixed start)
    for g in sorted(groups, key=lambda g: -sum(size[p] for p in g)):
        n = sum(size[p] for p in g)
        b = next((b for b in bins if b[1] + n <= SHARD_BYTES and len(b[0]) + len(g) <= cap), None)
        if b:
            b[0], b[1] = b[0] + g, b[1] + n
        else:
            bins.append([list(g), n])
    return sorted((sorted(b[0]) for b in bins), key=lambda fs: fs[0])


def _churn(repo, names):
    """{path: lines added + deleted over CHURN_DAYS} from one git log call; empty when git fails."""
    out = target.git_bytes(["-c", "core.quotepath=off", "log", "--numstat", "--format=", "--no-renames",
                            "--since=%d.days" % CHURN_DAYS, "--max-count=%d" % CHURN_COMMITS], repo, check=False)
    churn = {}
    for ln in out.decode("utf-8", "surrogateescape").splitlines():  # exact names, as every other listing
        added, _, rest = ln.partition("\t")
        deleted, _, path = rest.partition("\t")
        if path in names and added.isdigit() and deleted.isdigit():
            churn[path] = churn.get(path, 0) + int(added) + int(deleted)
    return churn


def _rank_shards(tj, groups, stats):
    """[(risk, files)] riskiest first. Risk = files whose path holds a RISK_TOKENS entry, plus 1 when no file of the
    shard is a test, plus churn over the line count of its counted files. Weights are
    unvalidated: ties break by first path."""
    churn = _churn(tj["repo"], {p for g in groups for p in g})
    ranked = []
    for g in groups:
        tokens = sum(1 for p in g if any(t in p.lower() for t in RISK_TOKENS))
        untested = 0 if any(map(ledger._is_test, g)) else 1
        known = [p for p in g if stats[p][1] is not None]  # shortcut: a file with no line count (over MAX_FILE) leaves both sums, so a shard of only such files ranks on tokens and tests alone; upgrade when a count exists for it
        ranked.append((tokens + untested + sum(churn.get(p, 0) for p in known) / max(1, sum(stats[p][1] for p in known)), g))
    return sorted(ranked, key=lambda r: (-r[0], r[1][0]))


def _diff_parts(run, included):
    """[(included name or None, text)] of each file section of change.diff; None: a section of no included file."""
    inc = set(included)
    return [(next((n for n in (new, old) if n in inc), None), text) for new, old, text in report.diff_sections(run)]


def _put_scope(run, fh, pieces):
    """Write <run>/scope.txt, the numbered text that a path or repo lane reads, from the _spool `pieces`; return its `## Scope` text."""
    path, lines = os.path.join(run, "scope.txt"), 0
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as out:
        for _, at, n in pieces:
            fh.seek(at)
            data = fh.read(n)
            lines += data.count(b"\n")
            out.write(data)
    return SCOPE_TREE % (json.dumps(path), lines)


def _diff_scope(run):
    path = os.path.join(run, "change.diff")
    with open(path, encoding="utf-8", errors="replace", newline="") as fh:
        return SCOPE_DIFF % (json.dumps(path), fh.read().count("\n"))


def _build_shard(run, tj, shard, trust, packs, modes=Modes(), tools=(), parts=(), put_scope=None):
    """<run>/shards/<id>/ for `shard`, its row of plan.json: target.json for its files, change.diff with their sections and those of no included file, own ledger and tree, the run's trust answer,
    and the global packs that match its files. `put_scope` writes the scope.txt of a path or repo shard and returns its `## Scope` text (None
    for a diff)."""
    files, ranges = shard["files"], shard.get("ranges")
    d = os.path.join(run, "shards", str(shard["id"]))
    os.makedirs(d, mode=0o700)
    own = dict(tj, included=files, run=d, **({"ranges": ranges} if ranges else {}))
    target.write_private(os.path.join(d, "target.json"), json.dumps(own, sort_keys=True, indent=2))
    mine = set(files)
    target.write_private(os.path.join(d, "change.diff"), "".join(t for n, t in parts if n is None or n in mine))
    ledger.copy_rubrics(run, d)  # gh#83: the run's rubric copies and hashes, so a shard's rule check finds them
    ledger.build(d, nit=bool(modes.nit), spec_text=False)
    if trust in ledger.TRUST_VALUES:
        ledger.trust_set(d, trust)
    ledger.tools_set(d, tools)
    _install_packs(d, [(n, [f for f in fs if f in mine]) for n, fs in packs if mine & set(fs)], modes, put_scope(d) if put_scope else _diff_scope(d))
    return d


# SOTA inventory: dependency, import, library and called API names and pinned versions only, so the web lane's prompt
# holds no repository text. Path and line stay in plan.json; the prompt numbers each item instead (WR-04).
INVENTORY_MAX = 50  # keeps the task message small and bounds the lane's search budget
NAME_RE = re.compile(r"[A-Za-z0-9@/._-]{1,100}")
VERSION_RE = re.compile(r"[0-9][0-9A-Za-z.+_-]{0,39}")
KINDS = ("dependency", "import", "api")  # inventory order: manifest pins outrank imports and calls under the cap
_CALL = re.compile(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\s*\(")
# Call roots kept without an import in the change: modules whose algorithm or API choices age (weak hashes, unsafe
# deserialisers, non-crypto randomness). shortcut: a fixed list, Python and JS only; extend when a lane misses one.
KNOWN_ROOTS = frozenset(("hashlib", "hmac", "random", "pickle", "marshal", "shelve", "ssl", "crypt", "tempfile",
                         "subprocess", "os", "yaml", "xml", "datetime", "telnetlib", "ftplib", "Math", "crypto"))
_V = r"""([^\s,;"')\]=]+)"""  # a candidate version, kept only when VERSION_RE matches all of it
_PIN_PY = re.compile(r"(?<![<>!~=])===?\s*" + _V)  # an exact pin; ranges and wildcards carry no version
_PIN_NPM = re.compile(r':\s*"=?v?' + _V + '"')
_PIN_R = re.compile(r"\(\s*==\s*" + _V + r"\s*\)")
_DEP = r"([A-Za-z0-9][A-Za-z0-9._-]*)"
_PY_IMPORT = re.compile(r"^\s*(?:from\s+([A-Za-z_][\w.]*)\s+import\b|import\s+([A-Za-z_][\w., ]*))")
_JS_IMPORT = re.compile(r"""(?:\bfrom\s+|\brequire\(\s*|\bimport\s+)['"]([^'"\s]+)['"]""")
_R_LIB = re.compile(r"""\b(?:library|require)\(\s*["']?([A-Za-z][\w.]*)""")
_REQ = re.compile(r"^\s*" + _DEP + r"\s*(?:[<>=!~;\[@]|$)")
# shortcut: a quoted bare word such as a keyword also passes; upgrade to a TOML parse if that noise matters
_TOML_DEP = re.compile(r"""^\s*["']""" + _DEP + r"""\s*(?:[<>=!~;\[@]|["'])""")
_PKG_JSON = re.compile(r'^\s*"(@?[A-Za-z0-9][A-Za-z0-9._/-]*)"\s*:\s*"(?:[\^~<>=]*\d|latest|\*)')
_DESC = re.compile(r"^(?:Imports:\s*|\s+)([A-Za-z][A-Za-z0-9.]*)\s*(?:\([^)]*\))?\s*,?\s*$")
_JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")


def _code(text, marker):
    """The line without its comment. shortcut: a marker inside a string also cuts the line (a URL before an import
    loses it); a block comment is dropped when it opens or continues the line. Upgrade to a tokenizer when a lane
    misses an import over this."""
    t = text.lstrip()
    return "" if t.startswith(("/*", "*")) else re.sub(r"/\*.*?\*/", "", text).split(marker)[0]


def _bare(code, start):
    """True when no quote opens before `start`: the match is code, not text inside a string."""
    return not re.search("[\'\"`]", code[:start])


def _names(path, text):
    """[(kind, name, version or None)] of one line: imports, or a manifest entry with its exact pinned version."""
    base = path.rpartition("/")[2]
    if base.endswith(".py"):
        m = _PY_IMPORT.match(text)
        if not m:
            return []
        if m.group(1):
            return [("import", m.group(1).split(".")[0], None)]
        return [("import", x.split()[0].split(".")[0], None) for x in m.group(2).split(",") if x.split()]
    if base.endswith(_JS_EXT):  # T-04-21: comment text and string text are not code, so neither becomes a name
        code = _code(text, "//")
        return [("import", "/".join(n.split("/")[:2]) if n.startswith("@") else n.split("/")[0], None)
                for m in _JS_IMPORT.finditer(code) if _bare(code, m.start()) for n in m.groups()
                if not n.startswith((".", "/"))]
    if base.endswith((".R", ".r")):
        code = _code(text, "#")
        return [("import", m.group(1), None) for m in _R_LIB.finditer(code) if _bare(code, m.start())]
    rx, pin = ((_REQ, _PIN_PY) if fnmatch.fnmatchcase(base, "requirements*.txt") else
               (_TOML_DEP, _PIN_PY) if base == "pyproject.toml" else (_PKG_JSON, _PIN_NPM) if base == "package.json"
               else (_DESC, _PIN_R) if base == "DESCRIPTION" else (None, None))
    m = rx.match(text) if rx else None
    if not m or m.group(1) in ("version", "R"):
        return []
    v = pin.search(text, m.end(1))
    return [("dependency", m.group(1), v.group(1) if v and VERSION_RE.fullmatch(v.group(1)) else None)]


def _inventory(lines):
    """[{item, kind, name, path, line[, version]}] of safe names, first location per (kind, name, version),
    dependencies first, at most INVENTORY_MAX, item numbered from 1."""
    seen, out = set(), []
    for path in sorted(lines):
        found = [(n, x) for n, text in lines[path] for x in _names(path, text)]
        roots = KNOWN_ROOTS | {x[1] for _, x in found if x[0] == "import"} if path.endswith((".py",) + _JS_EXT) else ()
        for n, text in lines[path]:  # a call is code only: the comment after # or // is cut first
            body = text.split("#" if path.endswith(".py") else "//")[0]
            found += [(n, ("api", c, None)) for c in _CALL.findall(body) if c.split(".")[0] in roots]
        for n, (kind, name, ver) in found:
            if (kind, name, ver) not in seen and NAME_RE.fullmatch(name):
                seen.add((kind, name, ver))
                out.append(dict({"kind": kind, "name": name, "path": path, "line": n}, **({"version": ver} if ver else {})))
    out.sort(key=lambda i: KINDS.index(i["kind"]))  # stable: path and line order within a kind
    return [dict(i, item=n) for n, i in enumerate(out[:INVENTORY_MAX], 1)]


def _included(call):
    """The included file list of the call's target.json, or None for a call without an input file or an unreadable one."""
    if call["input"] is None:
        return None
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(call["input"])), "target.json"), encoding="utf-8") as fh:
            return json.load(fh).get("included", [])
    except (OSError, ValueError):
        return None


def _estimate(call, included, sizes):
    """Input tokens, as bytes over 4 (a rough average for English and code): the input file and the scope file, or without one the
    diff and the included files.

    Only the included files count (a floor: lanes also open context files), each at its size in the pinned tree
    (`sizes` {path: bytes}), the content the lanes review, not what the checkout holds now (review-code-zcrc)."""
    if call["input"] is None:
        return (len(call["prompt"].encode("utf-8")) + 3) // 4
    base = os.path.dirname(os.path.dirname(call["input"]))
    scope = os.path.join(base, "scope.txt")
    if call["lane"] != "spec" and os.path.isfile(scope):
        return (os.path.getsize(call["input"]) + os.path.getsize(scope) + 3) // 4
    files = [call["input"], os.path.join(base, "change.diff")]
    return (sum(os.path.getsize(f) for f in files if os.path.isfile(f)) + sum(sizes.get(p, 0) for p in included or []) + 3) // 4


def _files_ceiling(call, included, max_turns):
    """(included file count, turn ceiling) of a lane call, or None for a call without both (sota, main thread, a host without ceilings)."""
    ceiling = None if call["agent"] == "main-thread" else max_turns.get(LANE_AGENT[call["lane"]])
    return None if included is None or ceiling is None else (len(included), ceiling)


def _who(x):
    """The model and effort words of a call or verifier entry."""
    if x["agent"] == "main-thread":
        return "main thread"
    return (x["model"] or "host default") + ("/" + x["effort"] if x["effort"] else "")


def _preview(doc, sizes, whole):
    """Lines built only from numbers, fixed words, tier, model and effort values, lane and pack names and shard ids."""
    ver, calls = doc["verifier"], doc["calls"]
    agents = sum(1 for c in calls if c["agent"] != "main-thread")
    serial = doc["mode"] != "parallel"
    out = ["Tier %s, mode %s" % (doc["tier"], doc["mode"])]
    if doc["shards"]:
        out.append("Shards: %d" % len(doc["shards"]))
    warns = []
    for c in calls:
        name = "%s%s" % (c["lane"], ", shard %d" % c["shard"] if c["shard"] else "")
        inc = _included(c)
        fc = _files_ceiling(c, inc, doc["max_turns"])
        out.append("Call %s: %s, about %d input tokens (estimate)%s" % (
            name, _who(c), _estimate(c, inc, sizes),
            ", %d files, ceiling %d turns" % fc if fc else ""))
        if fc and not whole and fc[0] * 2 > fc[1]:  # gh#36: over one file per two turns the lane may hit its ceiling before its report; one scope file costs few turns
            warns.append("Warning: call %s has %d files against a %d-turn ceiling; it may stop before its report "
                         "and the skill then resumes it once" % (name, fc[0], fc[1]))
    if serial and doc.get("strict"):  # gh#82: serial self-scores, so report.py never lifts a concern
        warns.append("Warning: --strict has no effect in serial mode: the main thread self-scores, so no concern is lifted into a finding")
    out += warns
    model = _who(ver)
    if serial:
        out += ["Verifier ids: every candidate, self-scored by the main thread, %s" % model, "Agent calls: 0 (0 lane calls plus 0 verifier calls)"]
    else:  # gh#73: the candidate count is unknown until the lanes report, so no number is promised
        out += ["Verifier ids: every candidate (calls of up to %d ids in one shard), %s" % (report.VERIFY_BATCH, model),
                "Agent calls: %d lane calls plus verifier calls of up to %d candidates per shard and verifier agent" % (agents, report.VERIFY_BATCH)]
    out.append("Turn ceilings: " + (", ".join("%s %d" % kv for kv in sorted(doc["max_turns"].items())) or "none"))
    out.append("Packs: " + (", ".join(x["name"] for x in doc["packs"]) or "none"))
    return out + ["Estimate only: real token use varies; no prices are shown."]


BOOL_FLAGS = {"--sota": ("sota", True), "--no-sota": ("sota", False), "--serial": ("serial", True),
              "--ai": ("ai", True), "--nit": ("nit", True), "--strict": ("strict", True),
              "--sweep": ("sweep", True)}
# Lost-guarantee sentences are fixed text plus a validated model name; never repository text (T-04-19).
SERIAL_LOST = ["no independent verifier: candidates are self-scored and nothing is Blocking",
               "no lane isolation: the main thread reads target code holding web tools and the whole session's context",
               "Spec axis skipped: the main thread never opens inputs/spec.md",
               "SOTA skipped: no isolated web lane"]
HEURISTIC = "(heuristic: settings env may not reach this script)"
# The navigation tools of gh#47: `agent` the tool names skills/review-code/agents/*.md carry, `loss` what a lane loses without it (gh#48), `runs`
# whether the trust filter in plan() drops it for external code. A record with `agent` is selectable by --tool (the main thread
# passes the tools the session has); the navigation lanes list exactly the records with runs False, in this order, and every
# agent also lists lean-ctx (tests/test_lanes.py). lean-ctx has runs False by owner ruling (review-code-wcmq, 2026-12-01)
# although ctx_shell and ctx_execute run commands: its wildcard is static frontmatter on all 8 agents whatever the trust, so
# filtering it would only misreport it as lost; references/untrusted-input.md states the limit. Fixed text, never repository text.
TOOLS = {
    "lean-ctx": {"runs": False, "agent": ("mcp__lean-ctx__*",), "loss": "search, raw reads and archive recovery"},
    "codegraph": {"runs": False, "agent": ("mcp__codegraph__codegraph_explore",), "loss": "callers and blast radius"},
}


def lost_line(t):
    """The fixed line that names the lost tool `t`; post.py lets exactly these lines through."""
    return "%s: %s" % (t, TOOLS[t]["loss"])


def _selectable():
    return sorted(t for t, r in TOOLS.items() if r["agent"])


def _env_lost():
    lost = []
    if os.environ.get("CLAUDE_CODE_SUBAGENT_MODEL_FORCE", "").strip().lower() in ("1", "true", "yes"):
        lost.append("per-lane models ignored: CLAUDE_CODE_SUBAGENT_MODEL_FORCE is set " + HEURISTIC)
    if os.environ.get("CLAUDE_CODE_EFFORT_LEVEL"):
        lost.append("per-lane effort ignored: CLAUDE_CODE_EFFORT_LEVEL is set " + HEURISTIC)
    return lost


def plan(run, tier, cfg, flag_tier=False, sota=None, serial=False, ai=False, nit=False, tools=(), strict=False, sweep=False, host="claude"):
    tj = target.load_target(run)
    led = target.load_json(run, "ledger.json")
    tools = [t for t in tools if ledger.stored_trust(led) == "own" or not TOOLS[t]["runs"]]  # external code: drop records that run code (lean-ctx stays: see TOOLS)
    spec = led.get("spec")
    spec_none = not isinstance(spec, dict) or spec.get("status") == "none"
    t = TIERS[tier]
    host_keys = {"host": host}  # the plan.json keys hosts.py reads
    if "agent_prefix" in cfg:
        host_keys["agent_prefix"] = cfg["agent_prefix"]
    off = hosts.off_claude(host_keys)  # no tier default there: the host has no such model, so an unset one stays null
    def pick(role, default):
        d = (None, None) if off else default
        return cfg.get(role + "_model", d[0]), cfg.get(role + "_effort", d[1])
    fm, fe = pick("finder", t["finder"])
    vm, ve = pick("verifier", t["verifier"])
    lane_me = {"standards": pick("standards", STANDARDS_DEFAULT)}
    caps = {k: cfg.get(k, t[k]) for k in CAP_BOUNDS}
    wave = hosts.HOSTS[host].wave
    hint = cfg.get("nav_hint")
    lanes = [x for x in t["lanes"] if x != "sota" or sota is not False]
    if sota and "sota" not in lanes and tier != "lean":
        lanes.append("sota")
    skipped, calls = [], []
    lost = []
    if serial:
        lanes = [x for x in ("defects", "standards") if x in t["lanes"]]
        skipped = [{"what": "spec", "why": "serial: the main thread never opens inputs/spec.md"},
                   {"what": "sota", "why": "serial: no isolated web lane"}]
        lost = list(SERIAL_LOST)
    else:
        if not spec_none and "spec" not in lanes:  # the report must not show a clean Spec axis that never ran
            skipped.append({"what": "spec", "why": "tier " + tier})
        model_label = lambda m: m or "the host's default model"
        # shortcut: only two distinct plain aliases prove different tiers; inherit or a full ID is unknown, upgrade
        # when a model registry ships.
        if "defects" in lanes:  # the lean tier runs no finder
            if model_label(fm).lower() == model_label(vm).lower():
                lost.append("verifier not on a different tier: finders and verifier both run on " + model_label(fm))
            elif not {model_label(fm).lower(), model_label(vm).lower()} <= set(ALIASES):
                lost.append("verifier tier not checked: finders run on %s, the verifier on %s; only distinct "
                            "aliases are compared" % (model_label(fm), model_label(vm)))
        if model_label(lane_me["standards"][0]).lower() == model_label(vm).lower():
            lost.append("verifier not on a different tier: the Standards lane and the verifier both run on " + model_label(vm))
        lost += hosts.HOSTS[host].lost if off else _env_lost()
        if off and sota is False and "sota" in t["lanes"]:
            skipped.append({"what": "sota", "why": "--no-sota"})
    if tier == "lean":  # the report must say which axes never ran
        skipped += [{"what": w, "why": "tier lean"} for w in ("defects", "spec") + (("sota",) if sota else ())
                    if not any(x["what"] == w for x in skipped)]
    if not tj.get("pinned_tree"):  # a run from before the pin: its included files have no pinned content to read
        raise target.Refuse("no-pin", "target.json has no pinned_tree: the run predates the pin, so review again")
    blobs = ledger.regular_blobs(tj["pinned_tree"], tj["included"], tj["repo"])
    whole = tj["kind"] in ledger.WHOLE
    spool = tempfile.TemporaryFile() if whole else None
    pieces, lines, counts, no_text = _spool(tj, blobs, spool) if whole else ({}, _scan_lines(run, tj), {}, {})
    if not whole:
        why = {k["path"]: k["reason"] for k in led["tree"]["skipped"]}
        has = {r.name for r in coverage.scope(run, "defects")}
        no_text = {p: why.get(p, "no changed line") for p in tj["included"] if p not in has}
    inventory = _inventory(lines) if "sota" in lanes else []
    ranked = _match_packs(tj["included"], lines, ai or tier == "deep")
    packs, dropped = ranked[:caps["max_packs"]], ranked[caps["max_packs"]:]
    skipped += [{"what": "pack " + n, "why": "pack cap"} for n, _ in dropped]
    nit_text = ((NIT_MODE + NIT_ONLY) if tier == "lean" else NIT_MODE) if nit else None
    parts = []
    if whole:  # sized as scope text, so a scope file never exceeds SHARD_BYTES
        stats = {p: (blobs[p][0] if p in blobs else 0, counts.get(p)) for p in tj["included"]}  # (bytes, lines or None) as pinned
        size = {p: sum(x[2] for x in pieces[p]) for p in pieces}
        split = sorted(p for p in pieces if len(pieces[p]) > 1)
        groups = _groups([p for p in size if p not in split], size) + [[p] for p in split for _ in pieces[p]]
    else:  # a diff: sized by its sections of change.diff, and at most as many files as a finder has turns
        parts = _diff_parts(run, tj["included"])
        size = dict.fromkeys(tj["included"], 0)
        for n, text in parts:
            if n is not None:
                size[n] += len(text.encode("utf-8"))
        groups = _groups(tj["included"], size, MAX_TURNS["finder"])
        if len(groups) > 1:
            counts = _counts(tj, blobs)
            stats = {p: (size[p], counts.get(p)) for p in tj["included"]}
    strict_text = STRICT_MODE if strict and not serial else None
    shutil.rmtree(os.path.join(run, "shards"), ignore_errors=True)
    with contextlib.suppress(FileNotFoundError):  # of an earlier plan of this run
        os.remove(os.path.join(run, "scope.txt"))
    scope = None if len(groups) > 1 else _diff_scope(run) if not whole else _put_scope(
        run, spool, [x for p in dict.fromkeys(tj["included"]) for x in pieces[p]])
    modes = Modes(nit_text, strict_text)
    _install_packs(run, packs, modes, scope)
    shards = []
    if len(groups) > 1:  # one group is the parent run itself
        os.makedirs(os.path.join(run, "shards"), mode=0o700)
        for i, (risk, files) in enumerate(_rank_shards(tj, groups, stats), 1):
            mine, ranges, put_scope = [x for p in files for x in pieces.get(p, ())], None, None
            if whole and files[0] in split:
                mine = [pieces[files[0]].pop(0)]  # the ranking keeps equal shards in order, so the pieces go out first to last
                ranges = {files[0]: mine[0][0]}
            if whole:
                put_scope = lambda d, mine=mine: _put_scope(d, spool, mine)  # noqa: E731
            shard = dict({"id": i, "files": files, "risk": round(risk, 3)}, **({"ranges": ranges} if ranges else {}))
            shard["run"] = _build_shard(run, tj, shard, ledger.stored_trust(led), packs, modes, tools, parts, put_scope)
            shards.append(shard)
    if whole:
        spool.close()
    for lane in lanes:
        if lane == "spec" and spec_none:
            skipped.append({"what": "spec", "why": "no spec"})
        elif lane == "sota" and not inventory:
            skipped.append({"what": "sota", "why": "no dependency or import names in the change"})
        elif lane == "sota":
            text = "SOTA lane. " + ("Navigation preference: %s\n" % hint if hint else "") + "Inventory: " + json.dumps(
                [{k: v for k, v in i.items() if k not in ("path", "line")} for i in inventory], sort_keys=True, separators=(",", ":"))
            calls.append({"lane": lane, "axis": report.LANE_AXIS[lane], "agent": hosts.agent(host_keys, lane), "model": fm, "effort": fe,
                          "input": None, "shard": None, "prompt": hosts.prompt(host_keys, lane, text)})
        else:
            for sh in (shards if lane in ("defects", "standards") else None) or [None]:
                path = os.path.join(sh["run"] if sh else run, "inputs", lane + ".md")
                _put_nav(path, hint)
                lm, le = lane_me.get(lane, (fm, fe))
                text = "%s lane%s. Input: %s" % (lane.capitalize(), ", shard %d" % sh["id"] if sh else "", path)
                calls.append({"lane": lane, "axis": report.LANE_AXIS[lane], "agent": "main-thread" if serial else hosts.agent(host_keys, LANE_AGENT[lane]),
                              "model": None if serial else lm, "effort": None if serial else le, "input": path,
                              "shard": sh["id"] if sh else None,
                              "prompt": text if serial else hosts.prompt(host_keys, LANE_AGENT[lane], text)})
    ver = {"model": vm, "effort": ve}
    doc = {"version": 1, "agent_prefix": host_keys.get("agent_prefix", "review-code"), "tier": tier, "mode": "serial" if serial else "parallel", "calls": calls,
           "verifier": dict(ver, agent=hosts.agent(host_keys, "verifier")),
           "spec_verifier": dict(ver, agent=hosts.agent(host_keys, "spec-verifier")),
           "caps": dict(caps, wave_size=wave),
           "max_turns": {} if off else dict(MAX_TURNS),
           "packs": [{"name": n, "path": os.path.join("inputs", "packs", n + ".md"), "files": f} for n, f in packs],
           "shards": shards, "skipped": skipped, "lost_guarantees": lost, "tools": sorted(tools),
           "lost_capabilities": [lost_line(t) for t in _selectable() if t not in tools],
           "sota_inventory": inventory, "preview": [], "confirm": tier == "deep" or tj["kind"] in ledger.WHOLE or bool(shards), "ai": ai,
           "effective_overrides": {k: v for k, v in sorted(cfg.items())  # the declared default is no override
                                   if k != "default_tier" or not (flag_tier or v == DEFAULT_TIER)}}
    if off:  # absent for Claude Code, so its plan.json stays byte-identical
        doc["host"] = host
    if nit:  # absent otherwise, so existing plan.json files stay byte-identical
        doc["nit"] = True
    if strict:  # gh#82: report.py lifts a verifier-re-derived inferred concern into a finding; serial mode ignores it there
        doc["strict"] = True
    if sweep:  # absent otherwise, so existing plan.json files stay byte-identical; report.py sweeps only when true
        doc["sweep"] = True
    if no_text:
        doc["no_text"] = [{"path": p, "reason": no_text[p]} for p in sorted(no_text)]
    if serial:
        doc["verifier"] = doc["spec_verifier"] = {"agent": "main-thread", "model": None, "effort": None}
    doc["preview"] = _preview(doc, {p: size for p, (size, _) in blobs.items()}, whole)
    target.write_private(os.path.join(run, "plan.json"), json.dumps(doc, sort_keys=True, indent=2))
    ledger.tools_set(run, tools)
    return {"status": "ok", "tier": tier, "mode": doc["mode"],
            "calls": [{k: c[k] for k in ("lane", "agent", "prompt", "model", "effort", "shard", "input") if k != "input" or serial}
                      for c in calls],  # SKILL steps 7 and 8 read these instead of plan.json
            "wave_size": wave, "verifier": doc["verifier"], "spec_verifier": doc["spec_verifier"], "skipped": skipped,
            "lost_guarantees": lost, "lost_capabilities": doc["lost_capabilities"], "confirm": doc["confirm"],
            "preview": doc["preview"]}


FLAGS = "[--sota|--no-sota] [--serial] [--ai] [--nit] [--strict] [--sweep] [--host %s]" % "|".join(hosts.HOSTS)  # the one flag list: _usage and the module docstring
if __doc__:  # python -OO strips docstrings
    __doc__ = __doc__.replace("{FLAGS}", FLAGS)


def _usage():
    return target.Refuse("usage", "usage: plan.py plan --run DIR [--tier lean|quick|standard|deep] "
                                  "%s [--tool %s ...]" % (FLAGS, "|".join(_selectable())))


def _parse(argv):
    if argv[:2] != ["plan", "--run"] or len(argv) < 3:
        raise _usage()
    opts, i = {}, 3
    while i < len(argv):
        a = argv[i]
        if a == "--tier" and "tier" not in opts and i + 1 < len(argv) and argv[i + 1] in TIERS:
            opts["tier"] = argv[i + 1]
            i += 2
        elif a == "--host" and "host" not in opts and i + 1 < len(argv) and argv[i + 1] in hosts.HOSTS:
            opts["host"] = argv[i + 1]
            i += 2
        elif a == "--tool" and i + 1 < len(argv) and argv[i + 1] in _selectable() and argv[i + 1] not in opts.get("tools", ()):
            opts.setdefault("tools", []).append(argv[i + 1])
            i += 2
        elif a in BOOL_FLAGS and BOOL_FLAGS[a][0] not in opts:
            opts[BOOL_FLAGS[a][0]] = BOOL_FLAGS[a][1]
            i += 1
        else:
            raise _usage()
    return argv[2], opts


def main(argv):
    try:
        run, opts = _parse(argv)
        host = opts.get("host", "claude")
        cfg = _read_config(host)
        tier = opts.get("tier") or cfg.get("default_tier", DEFAULT_TIER)
        out, rc = plan(run, tier, cfg, "tier" in opts, opts.get("sota"), opts.get("serial", False),
                       opts.get("ai", False), opts.get("nit", False), opts.get("tools", ()), opts.get("strict", False), opts.get("sweep", False), host), 0
    except target.Refuse as r:
        out, rc = {"status": "refuse", "reason": r.reason, "detail": r.detail}, 1
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as e:  # one JSON line, never a traceback
        out, rc = {"status": "refuse", "reason": "internal-error", "detail": type(e).__name__}, 1
    target.emit(out, STDOUT_KEYS)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
