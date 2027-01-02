"""Turn finder and verifier JSON lines into one review document (SCHEMA_VERSION).

Wire form: every line is a JSON array of [key, value] pairs, nested objects likewise, so no line holds a brace (Claude
Code's Bash guard denies a brace then a quote in a here-document). A line with a repeated key, a non-pair element, a
non-string key or a raw JSON object at any depth (the retired object form) is invalid. A line that is not JSON because a
string holds raw double quotes, or a backslash that starts no JSON escape (a regular expression, a Windows path), is read
again by _repair; the ingest and verdicts stdout count such lines as `repaired`. A line that parses but is no pair array is
never repaired.
A line that lost its outer or only its opening bracket is read as if it had it; an inspected or summary line short of its final
closers is closed and counts as `repaired`.

Gate: every rejected line is kept as `<reason> <line>` (a spec-axis line: `<reason> index <i>`, <i> its place among the reply's wire lines, marked ones last, as in `dispositions[].index`) in <run>/rejected/<lane or batch>.txt (batch-K, serial), replaced by a
re-ingest of the same lane or batch. A lane line's reason is `invalid-json[:bad-escape]`, `retired-object-form`, or
`failed-validation:<check>` (see REASONS; the two copy checks end in `:N:field=a-b`, a word count and positions). `status` shows rejected, rejected_total and no_verdict; `render` shows a Warning
section and does not go above Needs discussion while either is nonzero.

Ingest and verdicts stdout carry `dispositions`, one row {index, id|null, disposition, reason} per wire line of that call
(prose is skipped): accepted, rejected or downgraded, with a key of REASONS (the closed reason -> retry hint table; the two copy keys end in `:N:field=a-b`) or
null. Cumulative figures stay cumulative: `dropped` sums every stored lane (`lane_dropped` is the ingested lane's own
count) and verdicts.json holds every stored batch. Ingest stdout also carries `inspected_unmatched`, the count of this call's `inspected`
entries that name no pinned or changed file once a trailing ` (note)`, the checkout root or `tree/` is read off (run files and files outside the tree stay out of the areas). In `verdicts` stdout, confirmed, refuted, unverifiable and
base_ids (the merge-base claims that `repro.py --base` can settle; `status` has them too) are
cumulative over the stored batches (`cumulative` names them); `batch_ids` names the ids this call covers (every queued id for
a serial reply); `no_verdict` lists queued ids with no stored verdict. `rejected` [{batch, index, check}] lists this call's
rejected lines, never the wire line.

Stdlib only, Python 3.9 grammar. The LLM supplies claims and verdicts; this script derives id, evidence class, score,
origin, severity cap and order. Subcommands (stdin is JSON lines; stdout is one JSON status line, except `render`, which
writes the report to a file and prints it, bounded):

    report.py ingest   --run DIR [--lane defects|standards|spec|sota] [--shard N] [--part N] [--agent ID [--stdin] | --no-reply]
                                   candidate lines + one ["inspected", [path, ...]] pair line (SOTA: item numbers); Defects lane only: one ["summary", text] pair (text up to SUMMARY_MAX characters), alone on its line or glued as the first pair of the first finding line; the first wins, and a later, over-long or blank separate one gets disposition rejected `bad-summary` (no rejected row, not counted in dropped); one `</message>` ending the whole reply is dropped;
                                   one reply per call: the key is <lane>, or <lane>@N for shard N (a plan.json shard id), and +K after
                                   it for part K, a continuation that `status` lists. A later reply of the same call adds to
                                   the earlier ones. --stdin with --agent takes the reply from stdin and
                                   only the transcript from the agent. --no-reply: the call ended without a usable reply.
                                   Conventions of a shard are checked in <run>/shards/N/conventions. Every
                                   cite of ingest and verdicts is checked in the pinned tree (target.json pinned_tree)
    report.py verdicts --run DIR [--batch K] [--agent ID]   id, verdict, evidence (a list of path, line, quote), reason pair-array lines.
                                   --batch K (a verify_calls batch of candidates.json) stores the reply in replies/verify/K.txt,
                                   applies only ids of that batch (others count as foreign) and needs a cite to refute;
                                   verdicts.json is rebuilt from all stored batches. Without it one reply replaces them all.
    --agent ID (ingest and verdicts; the agentId of the Agent launch result) reads the reply from the capture hook
                                   (capture.py) instead of stdin: handback capture before stop capture. Refusals: no-capture (its JSON also lists the directories read, `searched`),
                                   capture-incomplete (only a stop capture, and it lacks that line), agent-mismatch (the stored
                                   agent type is not the plan's for the lane or batch, or a verdicts reply names none of the
                                   batch's ids), agent-reused (the id served another call of this run), empty-capture (no
                                   inspected line for ingest, no wire line for verdicts). A successful call consumes the capture; verdicts needs --batch.
    report.py render   --run DIR [--format text|json|sarif]
                                   writes <run>/report.txt, .json or .sarif and prints it when within target.MAX_PREVIEW
                                   characters (text adds `full report: <path>`); longer text prints the unindented lines, then the nit places that fit, cut
                                   there; longer json or sarif prints one line {status, report, verdict, findings, not_run}
    report.py status   --run DIR   read-only: ids, spec_ids, lane_state, lane_calls and verify_calls (the
                                   calls to start now: start them all, ingest each reply, read status again; verify_calls stays empty while a lane call
                                   is open), wave_size, blocked (coverage-open|lane-retry-open|null), stalled {lane: {rows, spans, spans_omitted}} (the last wave of the lane
                                   covered nothing at the smallest size, or a scope without rows got no usable reply; the next
                                   call stays in lane_calls), confirmed, base_ids,
                                   rejected {lane or batch: count}, rejected_total, no_verdict (ids of a stored batch without a verdict), hidden_text and hidden_routine as in the ledger's
                                   context (every kept span, other rows up to 40 in all; hidden_more {key: count left out} and ledger, the file that holds all),
                                   dropped_findings (the refuted findings known so far, as in the report, escaped)
    report.py discard  --run DIR   removes candidates.json, counters.json, verdicts.json, agents.json, handoff/, replies/, repro/, rejected/, parts/ and report.{txt,json,sarif} (a re-plan starts clean;
                                   the captures are kept until --agent consumes them or they age out)

Document (json output; no run path, no timestamps, so it is byte-reproducible):
  schema_version, target{kind, head_sha, merge_base, label, not_a_change}, trust (own|external), verdict,
  findings[] (class reproduced|traced), unverifiable[] (class inferred|speculative), dropped{refuted,
  do_not_flag, invalid}, dropped_findings[{id, path, line, title, severity, reason[, merged_from]}] (the refuted findings and the minor ones on
  unchanged lines; no verdict, SARIF or fix reads them; post.py lists none and uses the IDs, so that an earlier finding is `unknown`, not `fixed`), inspected{files, ledger_counts, areas}, and, only when non-empty, hidden_content[{file, line|null,
  kind, length or codepoints, name, end_line, in_diff, kept, signal (text spans only)}] (notes, not findings; never
  capped), and hidden_routine[{file, count, kinds, lines, diff_lines}]: the removed spans
  that carry no signal, counted per file with their [first, last] lines, so hidden_content plus the counts always sum to the ledger's
  records; `kept`: the end of the span is not certain, so its text stays readable; `in_diff` and `diff_lines`: lines of change.diff
  (a removed line); `file` names no file but a PR, issue, ticket or commit text when `source` is `text`; `added` (only when above 0) is how many of those
  the change adds. A span's `signal` is `assistant`, `encoded`, `url`, `markup` or `long`; its `provenance` (`added`: it lies on a
  line the change adds; `touched`: it lies in a file the change touches that has no diff) is separate and never lists it. history_cut (the ledger's capped.history, only when non-empty): what the history caps left out, {hunks, logs, files_omitted, unread: counts, bytes, log_failed: true}. Additive keys keep the schema_version.
  Item keys (a finding also carries impact, the verifier's reason): id, path, line, end_line, severity (blocking|required|suggestion|nit|noted), category, title, trigger,
  quote, evidence[{path, line, quote}], evidence_class, score, verified, origin (introduced|pre-existing|
  existing), fix, reason, axis (defects|standards|spec), source_lane (the --lane of the ingest, never model output). A file name that holds a hidden character stays raw in findings[].path and evidence[].path (a machine key); the text report and hidden_content show it escaped.
Document also: not_run[] (closed words: a lane name with optional @shard, `repro`, `serial`; from plan skipped[] entries, lanes not complete, serial mode, and repro when trust is not own or a finding has no repro outcome while the ledger lists tests or config).
A Standards `convention` item also carries rule and rule_source. A `nit` item (only under --nit; plan.json nit) also carries basis (rule|norm for Standards, evidence for Defects and Spec: its category); a norm item carries norm_for, norm_against, norm_glob and norm{for, against, total}, counted by the skill over the pinned tree. The document carries nit (the nit count) only under --nit. Only under plan.json sweep (true), a finding whose first quoted line (8 characters or more) also occurs in the pinned tree outside the diff carries same_class [{path, line, text}] (5 at most, sorted) and same_class_omitted (the rest), found by git grep -F at report time; no verdict reads them. Under --strict (plan.json strict, not serial) it also carries strict (true) and inferred (the count of class-inferred findings). skipped[] lists what plan.json left out.
Coverage: the rows a lane must read are those of coverage.scope. A row is read when the transcript of --agent shows that a tool
returned it. Without a transcript, a row is claimed when `inspected` names its file, in the Defects and Standards lanes; a Spec
reply claims its whole part. Each text block of inputs/spec.md (coverage.blocks) also needs an answer: a finding or declined entry with a spec_line in
it, or a range in the ["answered", [["met", [[31, 34], 40]], ["no_requirement", [[1, 12]]]]] line. That proves an answer, not that it is right. While a
row is open, the lane is incomplete: _ingest cuts the open rows into parts/<key>.txt, smaller each time a whole wave covers nothing new, and _gate refuses
every verdict and report (coverage-incomplete, with the open lane_calls).
Document also: coverage{claimed[lanes whose rows are not all proven], files: n} (a claimed lane keeps the verdict at Needs discussion or above),
not_reviewed[{path, reason}] (files without text, and the ones left out at intake; only when non-empty), summary[{lane, text}] (model-written change summary, sorted by shard, untrusted), lean_lines (sum of end_line - line + 1 over verified lean findings, an estimate), lanes{lane: complete|incomplete}, merged (candidates
folded into a same-axis neighbour or one with the same id; a lane line is `duplicate` only when its id, title, trigger, line and spec_line repeat an accepted one), lost{lane: n} and recovered{lane: n}, each only when non-empty (a recovered line is a lost line whose finding a later ingest of the lane carried; of two findings on one quote, a retry with one recovers one), skipped[]. Items carry also_found_by[] and merged_from[{id, line, end_line, trigger}] (the candidates merged into it, trigger cut to MERGED_TRIGGER chars; status stdout carries merged_from{id: [...]} with the triggers escaped, the handoff lists them, the text report prints a `merged:` row each). Ingest stdout: status, ids (queue order,
every non-SOTA candidate; spec_ids holds the Spec candidates for review-code:spec-verifier; SOTA candidates are in
neither), dropped, handoff, lanes, merged, repaired, rejected
[{lane, index (1-based row of that lane's rejected file), check}], never the wire line.

Spec lane: a line cites inputs/spec.md by `spec_line` only, kept when that line lies strictly inside an
UNTRUSTED block. A spec-lane title, trigger, fix or declined why, or a spec verdict reason, that holds SPEC_RUN
consecutive words of spec text counts invalid (verdicts: the line is dropped), unless the cited lines (never a decision
record or spec file, except for a verdict cite's own quote) hold the same run, a code quote; the check is `copied-from-spec:N:field=a-b,c-d;field=a-b`, N the count of words in such runs (lane line: the worst field's; verdict: summed
over its strings), then every failing field (title, trigger, fix, why@K for the K-th declined entry, reason, evidence, else other) with the
1-based positions of those words as _words splits the field's own text (strings sharing a field are merged),
never the text, so no output carries such a run; a paraphrase passes, and the main thread relays the raw replies (untrusted-input.md Known limits). A `["declined", [[["spec_line", n], ["why", text]], ...]]` trailer (spec lane
only) is validated the same way. Document keys: declined[{spec_line, why}]; items carry spec_line, shard (shard runs)
and sources (SOTA). A SOTA line names a plan.json sota_inventory `item` number (its path and line come from there;
any path or line in the line is overwritten), quote = the item name, with 1 to 5 https `sources`, and its inspected
line lists item numbers; it gets no verifier call, class inferred, reason web-sourced, and never counts toward the verdict. With
plan.json mode serial a confirmed verdict is only inferred (self-scored). Document keys mode (parallel|serial), tier,
lost_guarantees[], shards{reviewed[ids], files{id: n}}, basis{pinned_head (null in place), pinned_tree, difference (the
checkout difference size), lost_capabilities[] (plan.json; a code-navigation tool the plan step was not given)}. render adds
integrity{working_tree[] (warnings), index (bool, a warning), knowledge[] (informational), cause, version_note only when the
snapshot is from another version (index then not compared, false), and only above 5,000
untracked files untracked{count, changed}, above 5,000 changed tracked files tracked{count, changed} (changed is a warning, not
itemised)}, or null without a snapshot. A handoff for a file listed by a plan.json pack
(path inside <run>/inputs/packs) carries that pack's `## Do not flag` section in a fenced do-not-flag: block.
"""
import sys

if sys.version_info < (3, 9):
    print('{"reason": "python-too-old", "status": "refuse"}')
    sys.exit(1)

import bisect
import collections
import contextlib
import hashlib
import itertools
import json
import os
import re
import secrets
import shutil
try:
    import fcntl
except ImportError:  # shortcut: no fcntl (Windows) means no run lock, so two concurrent ingests can lose a lane; add msvcrt.locking if Windows is ever supported
    fcntl = None
from typing import NamedTuple
from urllib.parse import quote, urlsplit

import capture
import coverage
import hosts
import ledger
import nit
import sanitize
import target

MAX_ROWS = 40  # rows of one list in status or the text report
MAX_AREAS = 20  # areas inspected shown in a PR/MR body and in SARIF; the text report lists all
SCHEMA_VERSION = 3  # 2: shards.skipped removed (gh#71); 3: hidden_content_omitted removed (gh#118); an added key keeps the version
VERIFY_BATCH = 5  # handoffs per verifier call; shortcut: fixed, raise it if verifier replies stay reliable past 5
CANDIDATE_REQUIRED = ("path", "line", "severity", "category", "title", "trigger", "quote")
CANDIDATE_OPTIONAL = ("end_line", "fix")
AXES = ("defects", "standards", "spec")
LANE_AXIS = {"defects": "defects", "standards": "standards", "sota": "standards", "spec": "spec"}
VERDICT_KEYS = ("id", "verdict", "evidence", "reason")
CITE_KEYS = ("path", "line", "quote")
SEVERITIES = ("blocking", "required", "suggestion", "nit", "noted")  # rank order; nit only under --nit (plan.json nit)
CATEGORIES = ("security", "data-loss", "race", "accessibility", "doc-mismatch", "constructor-divergence",
              "bug", "test", "performance", "other")
BLOCKING = CATEGORIES[:6]
LANE_CATEGORIES = {"defects": CATEGORIES, "standards": ("convention", "comment", "smell", "lean", "altitude", "norm"),
                   "sota": ("sota",), "spec": ("spec-missing", "spec-partial", "spec-wrong", "scope-creep")}
CEILING = {"convention": "required", "comment": "required", "smell": "suggestion", "lean": "suggestion", "altitude": "suggestion",
           "sota": "suggestion", "spec-missing": "required", "spec-partial": "required", "spec-wrong": "required",
           "scope-creep": "required", "norm": "nit"}  # strongest severity a non-Defects category may reach
LANE_OPTIONAL = {"defects": (), "standards": ("rule", "rule_source", "norm_for", "norm_against", "norm_glob"), "sota": ("sources",), "spec": ("spec_line",)}
VERDICTS = ("confirmed", "refuted", "unverifiable")
# --strict (gh#82): the one evidence class (below traced) a verdict may lift into findings, and the reason prefix by which the
# verifier says it re-derived the trigger from source. fix.py and post.py read STRICT_CLASS; nothing else names the floor.
STRICT_CLASS, STRICT_PREFIX = "inferred", "re-derived:"
BASE_PREFIX = "passes on the merge base"  # finder.md prescribes it
SCORE = {"reproduced": 100, "traced": 75, "inferred": 50, "speculative": 25}
ID_RE = r"F-[0-9a-f]{10}"
ID_FULL = re.compile(ID_RE)
WHOLE = ledger.WHOLE  # targets that are not a change: every finding is `existing`
# The only field names a copy reason may hold (a key an agent sends can itself be spec text), and the whole suffix after
# `copied-from-spec`: _disp and _MARKED accept nothing looser, since an agent can send a reason in a `redacted` line.
_FIELDS = ("title", "trigger", "fix", "why", "reason", "evidence", "other")
_AT = r"(?:why@[0-9]+|%s)=[0-9]+-[0-9]+(?:,[0-9]+-[0-9]+)*" % "|".join(_FIELDS)
_COPY_TAIL = r":[0-9]+(?::%s(?:;%s)*)?" % (_AT, _AT)

# The one closed table of reasons: reason -> retry hint. It feeds the rejected files, the disposition rows of `ingest` and
# `verdicts`, and the capture reader's refusals. _disp and _refuse look a reason up here, so an emitted reason
# missing from the table is a KeyError (a test drives it).
REASONS = {
    "invalid-json": "resend the line as one JSON pair array, every string escaped",
    "invalid-json:bad-escape": "write each backslash in a string as a double backslash: a single one starts no JSON escape",
    "retired-object-form": "resend as pair arrays [[\"key\", value], ...], never as a { } object",
    "missing-field": "resend the line with every required field",
    "bad-type": "resend the line with each field of its documented type and an allowed value",
    "spec-line-invalid": "cite a spec_line that lies inside an UNTRUSTED block of the spec",
    "sota-invalid": "cite a checklist item, its name as the quote and 1 to 5 https sources",
    "declined-invalid:bad-entry": "send each declined entry as spec_line (inside an UNTRUSTED block) and a why",
    "answered-invalid": "send `met` and `no_requirement` as lists of line numbers or [first, last] pairs of inputs/spec.md, none past its last line",
    "declined-invalid:too-long": "keep a declined why to 300 characters",
    # a copy reason ends in `:N:field=a-b` (_copy_reason): the count and positions of its words in a run of SPEC_RUN copied
    # from the spec, never the text; a run the cited lines also hold is the quote of a code finding and is not counted (GitHub #62)
    "declined-invalid:copied-from-spec": "reword the declined why: N of its words, at the positions given, sit in a run copied from the spec",
    "copied-from-spec": "reword the text: N of its words, at the positions given per field, sit in a run copied from the spec and not in the cited lines",
    "path-not-in-tree": "cite a file that is in the reviewed content (the pinned tree)",
    "path-too-long": "cite a path of fewer than 4096 bytes: the skill looks up no longer one in the pinned tree",
    "quote-from-checkout": "quote the reviewed content (the pinned tree; tree/ for a checkout-difference file): the checkout's copy of the file holds the quote, the reviewed version does not",
    "claims-missing": "the reviewed content has the file the finding calls missing: check it there, then drop or reword the finding",
    "line-out-of-range": "cite a line range inside the file",
    "unreadable": "cite a file that is readable text",
    "quote-not-at-line": "quote text that the file holds at the cited line",
    "line-removed-as-hidden": "the quote holds text that no reader of the rendered file sees (a comment, alt text or a hidden element): quote only visible text of the line, and repeat no word of the hidden text in title, trigger or fix",
    "rule-malformed": "state the rule in at least 3 words, at most 500 characters",
    "rule-source-unknown": "name a conventions/ file as rule_source",
    "rule-not-in-conventions": "quote the rule as the conventions file words it",
    "nit-not-enabled": "the run was not planned with --nit: drop every line with severity nit or category norm",
    "nit-only": "this run reports nits only (--nit --lean): send only lines with severity nit, for example category convention with a rule",
    "nit-basis": "a Standards nit has severity nit and category convention (with rule and rule_source) or norm; a norm is never above nit and only Standards sends one",
    "norm-malformed": "send norm_for, norm_against and norm_glob as non-empty strings of at most 200 characters, for example \"= []\", \"= list()\", \"*.py\"; the idioms are at least 3 characters, neither holds the other, and the quote holds norm_against but not norm_for",
    "norm-quote-mismatch": "quote the deviating line itself: it must contain the exact text of norm_against",
    "norm-sample-small": "the two idioms occur on fewer than 20 lines of the reviewed files norm_glob matches: widen norm_glob (for example \"*.py\") or drop the finding",
    "norm-too-large": "the files norm_glob matches hold more text than the skill will count: narrow norm_glob to the files you counted",
    "norm-not-majority": "norm_for must occur on more lines than norm_against: if the repo writes norm_against more often there is no norm, so drop the finding",
    "cites-dropped-wire-token": "the cited file holds text shaped like a verdict key (a quoted key and a comma): cite another file, or send the line without raw double quotes so it is not repaired",
    "repaired": "the line was read only after its raw double quotes were repaired: write each as \\\"",
    "duplicate": "the line repeats an earlier one; nothing is lost",
    "bad-summary": "send one summary line, text up to the length cap",
    "no-cite": "a refuted verdict needs a cite that holds in the reviewed content (any file): none did",
    "shared-cite": "one cite cannot refute two findings: give each refuted id its own cite",
    "other-batch": "the id belongs to another verify batch",
    "unknown-id": "the id is no candidate of this run",
    "empty-capture": "the capture holds no wire line of the expected kind",
    "capture-incomplete": "only the agent's closing message is captured: wait for its completion notification, or pass the reply on stdin",
    "no-capture": "no capture for this agent id (directories in searched): relaunch the lane from a session whose capture hook is registered; "
                  "re-run without --agent and pass the reply on stdin only if the caller accepts a hand-ingested reply",
    "agent-mismatch": "the capture is of another agent type than the plan's, or names none of the batch's ids",
    "no-ledger": "the run has no ledger.json: run ledger.py build for it, or review again",
    "record-unreadable": "a decision record the ledger lists is over the size cap or not text (a NUL byte), so the spec copy guard cannot check a reply against it: shrink it, save it as plain text (UTF-8) or move it out of the record directory, then review again",
    "bad-ledger": "ledger.json or inputs/spec.md cannot be read: run ledger.py build again, or review again",
    "reply-too-large": "the reply on stdin, or its capture, is over 16,777,216 bytes, far above any one lane reply: re-run the "
                       "lane or verify call and pass its new reply",
}


def _disp(index, id, disposition, reason=None):
    """One disposition row: the `index`th wire line of a call, the finding id it names (or None), what became of it
    (accepted, rejected or downgraded) and why (a REASONS key, a copy key with its _COPY_TAIL, or None for a plain accept)."""
    if reason is not None and re.sub(r"(?<=copied-from-spec)%s\Z" % _COPY_TAIL, "", reason) not in REASONS:
        raise KeyError("reason missing from REASONS: %r" % (reason,))
    return {"index": index, "id": id, "disposition": disposition, "reason": reason}


def _copy_reason(n, hits):
    """`copied-from-spec:N:field=a-b,c-d;...`: `hits` maps a field name (_FIELDS or why@K, never a key as sent) to the
    0-based positions of its copied words, printed 1-based; a field without any is left out."""
    at = []
    for field, got in hits.items():
        runs = []
        for i in sorted(got):
            if runs and runs[-1][1] == i:
                runs[-1][1] = i + 1
            else:
                runs.append([i + 1, i + 1])
        if runs:
            at.append("%s=%s" % (field, ",".join("%d-%d" % tuple(r) for r in runs)))
    return "copied-from-spec:%d:%s" % (n, ";".join(at))


def _did(x):
    """x when it has the shape of a finding id, else None: a row never echoes model text."""
    return x if isinstance(x, str) and ID_FULL.fullmatch(x) else None


def _syntax(ln):
    """The reason of a wire line that is no pair array at all: the retired object form, a lone backslash that starts no
    JSON escape (the repair doubles it where it can; this names it where it cannot), or plain invalid JSON."""
    if ln.lstrip().startswith("{"):
        return "retired-object-form"
    return "invalid-json:bad-escape" if any(not m.group(1) for m in _ESC.finditer(ln) if m.group().startswith("\\")) else "invalid-json"


def _refuse(reason, detail=None):
    return target.Refuse(reason, REASONS[reason] if detail is None else detail)


def _ws(s):
    return " ".join(s.split())


def _summary(sm):
    """The change summary text (whitespace collapsed), or "" when `sm` is no string, is blank or is over SUMMARY_MAX."""
    return _ws(sm) if isinstance(sm, str) and len(sm) <= SUMMARY_MAX else ""


def _int(x):
    return type(x) is int  # bool is not an int here


def _real(tree, path):
    """Real path of tree/path when it stays inside tree/ and is a regular file, else None."""
    if not isinstance(path, str) or not path or "\0" in path or os.path.isabs(path):
        return None
    real = os.path.realpath(os.path.join(tree, os.path.normpath(path)))
    return real if real.startswith(tree + os.sep) and os.path.isfile(real) else None


def _norm(path):
    """path normalised, or None when it can name no file inside a tree (no string, empty, absolute, NUL, leaves the root)."""
    if not isinstance(path, str) or not path or "\0" in path or os.path.isabs(path):
        return None
    p = os.path.normpath(path)
    return None if p in (".", "..") or p.startswith(".." + os.sep) else p


def _names(entry, roots):
    """Names an `inspected` entry may spell, best first: as written, then with a trailing ' (note)' cut off (the longest
    cut first, at most 3), each also without a leading checkout root of `roots` or `tree/`. A name counts only when it
    is a pinned file (review-code-wcmq.9), so a cut or a strip never claims a file the lane did not name."""
    if not isinstance(entry, str):
        return []
    out = []
    cuts = [m.start() for m in re.finditer(r" \(", entry)][-3:][::-1] if entry.endswith(")") else []  # offsets first: a prefix per match is quadratic
    for s in [entry] + [entry[:i] for i in cuts]:
        out.append(s)
        out += [s[len(r) + 1:] for r in roots if s.startswith(r + os.sep)]
        if s.startswith("tree/"):
            out.append(s[5:])
    return out


class _Pinned:
    """The pinned tree's regular files that one ingest, verdicts or post call names (gh#50): `files` from one `ls-tree`
    of exactly those paths, `rows` {path: lines, or None when unreadable} of the `cited` ones from one `cat-file --batch`,
    each cited blob read once by id. Rows hold the text ledger._scan makes (escaped, prose stripped), so a cite matches
    what the lanes were shown and post.py never renders a raw invisible character. A file with removed text is also held as
    written (`under`): lanes read it so in place, and a correct quote may touch a removed span (gh#118). The `records` (the copy guard's decision
    records, in order) are not held: their blobs, one per listed path, follow the cited ones in the same cat-file, left
    unread until records() takes them one at a time (review-code-n4lk.2)."""

    def __init__(self, run, paths, cited=(), records=()):
        tj = target.load_json(run, "target.json")
        self.top, self.root, self.files, self.rows = tj["repo"], target.root_of(tj), set(), {}
        self.tree, self._every = tj.get("pinned_tree"), None
        self._sized, self._recs, self._pending = {}, [], None
        self._raw, self._under = {}, {}  # path -> its text as written; path -> what under() made of it
        if not self.tree:  # a run from before the pin (14-day retention) has nothing to judge a cite against
            raise target.Refuse("no-pin", "target.json has no pinned_tree: the run predates the pin, so review again")
        want = sorted({p for p in map(_norm, paths) if p})
        if not want:
            return
        self._sized = sized = ledger.regular_blobs(self.tree, want, self.top)
        self.files = set(sized)
        need = {}
        for p in {_norm(c) for c in cited} & self.files:
            need.setdefault(sized[p][1], []).append(p)
            self.rows[p] = None
        uniq = sorted(oid for oid, ps in need.items() if sized[ps[0]][0] <= target.MAX_FILE)  # an oversize blob is never streamed
        self._recs = [p for p in map(_norm, records) if p in self.files]
        stream = target.cat_batch([o.encode() for o in uniq] + self._lines(self._recs), self.top, True, target.MAX_FILE)
        for f, data in itertools.islice(stream, len(uniq)):
            t = self._read(f, data)
            for p in need.get(f[0].decode(), ()) if t is not None else ():
                shown, _, spans = ledger._scan(p, t)
                self.rows[p] = _lines(shown)
                if any(not h.get("kept") for h in spans):
                    self._raw[p] = t
        if self._recs:
            self._pending = stream
        else:
            for _ in stream:  # ends the run, so a failing git refuses here
                pass

    def _lines(self, recs):
        return [self._sized[p][1].encode() for p in recs if self._sized[p][0] <= target.MAX_FILE]

    @staticmethod
    def _read(f, data):
        return ledger._text(data) if data is not None and len(f) == 3 and f[1] == b"blob" else None

    def records(self, adr):
        """The text ledger._scan makes of each record of `adr` the pinned tree holds, in that order, one at a time, or None
        for one over MAX_FILE or not text. The first call for the records given at construction reads the rest of the pin's
        cat-file; any other runs one of its own. It reads to the end, so a failing git run refuses there."""
        recs = [p for p in map(_norm, adr) if p in self.files]
        stream, self._pending = self._pending, None
        if stream is None or recs != self._recs:
            for _ in stream or ():
                pass
            stream = target.cat_batch(self._lines(recs), self.top, True, target.MAX_FILE)
        for p in recs:
            f, data = next(stream, ([], None)) if self._sized[p][0] <= target.MAX_FILE else ([], None)
            t = self._read(f, data)
            yield None if t is None else ledger._scan(p, t)[0]
        for _ in stream:
            pass


    def under(self, p):
        """(rows as written, {row: [(start, end, span number)]} of the removed columns, [the words of each removed span that the
        shown file does not hold]) of a cited file, or None when nothing was removed from it."""
        if p not in self._raw:
            return self._under.get(p)
        got = self._raw.pop(p)
        rows, hid, words, row, base = got.split("\n"), {}, [], 0, 0  # base: the offset of `row`
        seen = _said(" ".join(self.rows[p]))
        for h in sanitize.spans(got):
            if h.kept:
                continue
            while base + len(rows[row]) < h.start:
                base, row = base + len(rows[row]) + 1, row + 1
            while True:
                hid.setdefault(row, []).append((max(h.start - base, 0), min(h.end - base, len(rows[row])), len(words)))
                if base + len(rows[row]) >= h.end:
                    break
                base, row = base + len(rows[row]) + 1, row + 1
            words.append(_said(got[h.start:h.end]) - seen)
        self._under[p] = rows, hid, words
        return self._under[p]

    def every(self):
        """[(path, size, blob id)] of every regular file of the pinned tree: one `ls-tree -r -l`, run once per call and only
        for a norm candidate, whose sample is the reviewed content (gh#52), not tree/."""
        if self._every is None:
            self._every = ledger.regular_records(
                target.git_bytes(["ls-tree", "-r", "-z", "-l", "--full-tree", self.tree], self.top))
        return self._every

    def blobs(self, oids):
        """{blob id: bytes, or None over MAX_FILE} from one `cat-file --batch`."""
        return ledger._blobs(self.top, oids)


def _lines(text):
    rows = text.split("\n")
    if rows[-1] == "":
        rows.pop()
    return rows


def _esc(quote):
    """A lane's quote as the pinned rows hold it (ledger._scan escapes every invisible character): lanes read unchanged files
    raw from the checkout (gh#52). Done once where a quote enters, so ids, dedupe and the posted text see one form."""
    return sanitize.escape_for_code(quote)[0] if isinstance(quote, str) else quote


def _cite(pin, path, line, end, quote):
    """(the cited lines, None) when path, range and quote all hold in the pinned tree, else (None, the failing check)."""
    p = _norm(path)
    if p not in pin.files:
        if p and ledger.too_long(p):
            return None, "path-too-long"
        return None, "path-not-in-tree"
    if not (_int(line) and _int(end) and 1 <= line <= end):
        return None, "line-out-of-range"
    rows = pin.rows.get(p)
    if rows is None:
        return None, "unreadable"
    if end > len(rows):
        return None, "line-out-of-range"
    got = rows[line - 1:end]
    ok = isinstance(quote, str) and _ws(quote) and _ws(quote) in _ws(" ".join(got))
    return (got, None) if ok else (None, "quote-not-at-line")


def _said(text):
    """The words of 3 characters or more in `text`; shorter ones prove no copy."""
    return set(re.findall(r"\w{3,}", text.casefold()))


_VISIBLE = re.compile("[^\0 ]")  # in the dimmed text of _as_written


def _as_written(under, lo, hi):
    """(the rows lo to hi of a file as written, escaped as a quote is, and the same with each removed character as NUL), one
    string per row. No text holds a NUL, and blanks stay, so both fold to strings of one length."""
    rows, hid, _ = under
    raw, dark = [], []
    for n in range(lo, hi):
        at, a, b = 0, [], []
        for start, end, _ in hid.get(n, ()):  # no escape run crosses the edge of a span, so the parts escape alone
            open_, gone = _esc(rows[n][at:start]), _esc(rows[n][start:end])
            a += [open_, gone]
            b += [open_, re.sub(r"\S", "\0", gone)]
            at = end
        raw.append("".join(a) + _esc(rows[n][at:]))
        dark.append("".join(b) + _esc(rows[n][at:]))
    return raw, dark


def _holds_hidden(pin, o):
    """True when o (a candidate or a cite) quotes text that its file holds only as written: the quote touches removed text, so
    no kept line may repeat it."""
    p = _norm(o.get("path"))
    q, under = _ws(_esc(o["quote"])) if isinstance(o.get("quote"), str) else "", pin.under(p)
    return bool(q and under and q not in _ws(" ".join(pin.rows[p])) and q in _ws(" ".join(_as_written(under, 0, len(under[0]))[0])))


def _unhide(pin, path, line, end, quote, said):
    """For a quote that the shown rows lack: (the shown rows it lies on, None) when the cited rows as written hold it and part of
    it is visible; (None, "line-removed-as-hidden") when none is, when `said` (the finding's other texts) repeats a word of a
    removed span on those rows, or when only other rows hold it; None when the file as written lacks it too."""
    p, q = _norm(path), _ws(quote) if isinstance(quote, str) else ""
    under = pin.under(p)
    if not q or not under:
        return None
    if _int(line) and _int(end) and 1 <= line <= end <= len(pin.rows[p]):
        raw, dark = _as_written(under, line - 1, end)
        text, dim = _ws(" ".join(raw)), _ws(" ".join(dark))
        at = text.find(q)
        if at >= 0:
            seen = _VISIBLE.search(dim, at)
            while at >= 0 and seen and seen.start() >= at + len(q):  # all of this place is hidden: on to one that is not
                at = text.find(q, seen.start() - len(q) + 1)
                seen = _VISIBLE.search(dim, max(at, 0))
            words = set().union(*(under[2][k] for n in range(line - 1, end) for _, _, k in under[1].get(n, ())))
            if at < 0 or not seen or words & _said(said):
                return None, "line-removed-as-hidden"
            starts = list(itertools.accumulate([0] + [len(_ws(x)) + 1 if x.strip() else 0 for x in raw[:-1]]))
            lo, hi = (bisect.bisect_right(starts, x) for x in (at, at + len(q) - 1))  # the rows of its first and last character
            return "\n".join(pin.rows[p][line - 2 + lo:line - 1 + hi]), None
    return (None, "line-removed-as-hidden") if _holds_hidden(pin, {"path": path, "quote": quote}) else None


def _from_checkout(pin, path, quote):
    """True when the checkout's file holds `quote` and the pinned file does not: the quote is not of the reviewed content.
    A plain file read under the checkout root, no git process."""
    p, q = _norm(path), isinstance(quote, str) and _ws(quote)
    if not p or not q or ".git" in p.split("/") or q in _ws(" ".join(pin.rows.get(p) or ())):
        return False
    status, data = target.read_working(p, target.MAX_FILE, pin.root)
    t = ledger._text(data) if status == "ok" else None
    return t is not None and q in _ws(ledger._scan(p, t)[0])  # read as the rows are, so hidden prose is no checkout quote


def _relocate(pin, path, line, end, quote):
    """(line, end) of the one place nearest the cited range where the file holds `quote` across as many lines as were
    cited, else None: a tie, or no such place, keeps the refusal. The quote check itself stays as strict as _cite's."""
    rows = pin.rows.get(_norm(path))
    q = _ws(quote)
    if rows is None or not q or not (_int(line) and _int(end) and 1 <= line <= end):
        return None
    if q not in _ws(" ".join(rows)):  # an absent quote cannot move: skip the window scan, which runs under the run lock
        return None
    n = min(end - line + 1, len(rows))  # a cite past the end of the file is moved too
    hits = sorted((abs(s - (line - 1)), s) for s in range(len(rows) - n + 1) if q in _ws(" ".join(rows[s:s + n])))
    if not hits or hits[1:2] and hits[1][0] == hits[0][0]:
        return None
    lo, hi = hits[0][1], hits[0][1] + n  # the window holds the quote; trim it to the rows that do
    while hi - lo > 1 and q in _ws(" ".join(rows[lo + 1:hi])):
        lo += 1
    while hi - lo > 1 and q in _ws(" ".join(rows[lo:hi - 1])):
        hi -= 1
    return lo + 1, hi


def _quote_rows(rows, quote):
    """`rows` trimmed from both ends to the lines the quote itself needs: the width a verifier cite has (gj6i)."""
    q, lo, hi = _ws(quote), 0, len(rows)
    while hi - lo > 1 and q in _ws(" ".join(rows[lo + 1:hi])):
        lo += 1
    while hi - lo > 1 and q in _ws(" ".join(rows[lo:hi - 1])):
        hi -= 1
    return rows[lo:hi]


def _cited(pin, path, line, end, quote):
    """The cited lines when path, range and quote all hold in the pinned tree, else None."""
    return _cite(pin, path, line, end, quote)[0]


_NAME = r"[`'\"]?([\w][\w./+-]*)[`'\"]?"
# shortcut: a fixed English word list; a claim worded otherwise is not caught and is verified as before; no symbol word (undefined, not defined, name, function ...): a symbol that shares a pinned file's name is no missing file
_GONE = r"(?:is |are |was )?(?:missing|absent|not found|nonexistent|non-existent|does not exist|doesn't exist)"
_END = r"\s*(?:$|[.,;:)!](?!\w))"
_ART = r"(?:(?:the|this|its|our)\s+)?(?:(?:source|working|current|main)\s+)?"
# the places that mean "this tree has no such file"; any other place ("from the manifest", "in the sdist") names what lacks the entry,
# and the claim goes to the verifier. The last four count for a name with a "/" only (_SYMBOL_TAIL)
_PLACE = (r"\s+(?:here|there|(?:from|in|at|on)\s+" + _ART + r"(?:repo|repository|tree|checkout|project|codebase|branch|commit|disk|HEAD|"
          r"imports?|scope|namespace|module)(?:\s+root)?)(?:\s*(?:$|[.,;:)!?](?!\w)|-+(?!\w)|[\u2013\u2014])|\s+(?:\(|(?:and|so|but)\b))")
_MISSING = re.compile(r"%s\s+%s(?=%s|%s)|(?:missing|absent|undefined|nonexistent|non-existent|no such)\s+(?:file|module|path)\s+%s"
                      r"(?=%s|%s|\s+(?!\s|(?:from|in|at|on)\b))" % (_NAME, _GONE, _END, _PLACE, _NAME, _END, _PLACE), re.I)


# a name "missing from the imports/scope/namespace/module" is a symbol claim unless it holds a "/";
# shortcut: a slashless file name with this tail ("config.yaml is missing from the module") also stays a finding, left to the verifier
_SYMBOL_TAIL = re.compile(r"\s*(?:from|in)\s+" + _ART + r"(?:imports?|scope|namespace|module)\b", re.I)
# a name after a preposition ("error handling in x.py is missing", "test for x.py") is where the missing thing lives, not the
# subject; shortcut: a file claim worded so ("the file at x.py is missing") stays a finding, left to the verifier
_OBJECT = re.compile(r"\b(?:in|of|for|to|from|within|inside|into|on|at|by|with|under)\s+(?:the\s+|this\s+|its\s+|an?\s+)?$", re.I)


def _claimed(o):
    """Names a finding's title or trigger calls missing ("x.py is missing", "missing file x.py")."""
    names = set()
    for k in ("title", "trigger"):
        for m in _MISSING.finditer(o[k]) if isinstance(o.get(k), str) else ():
            a, b = m.groups()
            if not (a and (("/" not in a and _SYMBOL_TAIL.match(o[k], m.end())) or _OBJECT.search(o[k], 0, m.start()))):
                names.add((a or b).rstrip("."))
    return names


def _wire(v):
    """A lane line is a JSON array of [key, value] pairs (the Bash guard denies a brace then a quote in a here-document).
    Every list whose items are all 2-item lists with a string first becomes a dict, recursively; other lists stay lists.
    ValueError on a repeated key."""
    if not isinstance(v, list):
        return v
    if v and all(isinstance(p, list) and len(p) == 2 and isinstance(p[0], str) for p in v):
        d = {p[0]: _wire(p[1]) for p in v}
        if len(d) != len(v):
            raise ValueError("repeated key")
        return d
    return [_wire(x) for x in v]


def _no_object(pairs):
    raise ValueError("raw JSON object")  # the wire form has none at any depth, so a repeated key cannot hide in one


def _loads(s):
    return json.loads(s, object_pairs_hook=_no_object)


REPAIR_MAX_LEN = 8000  # characters of a line the quote repair will work on
REPAIR_STEPS = 250  # string ends and values it will try on one line (the 15 real lines need at most 47)
INGEST_STEPS = 20000  # ... and on all lines of one ingest call or one stored verdicts batch
SUMMARY_MAX = 600  # characters of a change summary: one to three sentences
# bytes of one reply, on stdin or as its capture file: the copy guard holds about 30 bytes per reply byte (268 MB at 10 MB),
# and a lane reply is one model message: at 128k output tokens of about 4 bytes, 0.5 MB, so 32 times that (review-code-n4lk.3)
REPLY_MAX = 16 * 1024 * 1024
LITERAL = ("title", "trigger", "quote", "fix", "reason", "summary")  # the only keys whose string may hold a raw quote (e7e)
KEYS = frozenset(CANDIDATE_REQUIRED + CANDIDATE_OPTIONAL + VERDICT_KEYS + CITE_KEYS + tuple(k for v in LANE_OPTIONAL.values() for k in v) + (
    "item", "inspected", "answered", "declined", "why", "summary"))
_TOKEN = re.compile(r'\[\s*"(%s)"\s*,' % "|".join(sorted(KEYS)))
_VTOKEN = re.compile(r'\[\s*"(%s)"\s*,' % "|".join(sorted(VERDICT_KEYS + CITE_KEYS)))  # keys a verdict line carries
_ESC = re.compile(r'(\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))|\\|"')  # a valid escape (kept), else a lone backslash or quote
_CONTROL = {8: "\\b", 9: "\\t", 10: "\\n", 12: "\\f", 13: "\\r"}  # the control characters a lone \b \t \n \f \r in a quote decodes to
_NUM = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_LIT = {"true": True, "false": False, "null": None}


def _unrepairable(s):
    return json.JSONDecodeError("cannot repair", s, 0)


def _skip(s, i):
    while s[i:i + 1] in (" ", "\t"):
        i += 1
    return i


def _charge(s, budget):
    budget[0] -= 1
    if budget[0] < 0:
        raise _unrepairable(s)


def _alts(s, i, budget, key=None):
    """Every reading of a JSON value at s[i:] as (value, end), shortest string first. `key` is the string before this
    value in a [key, value] pair: a value of a LITERAL key may end at any quote whose next non-space character is `,` or
    `]` (first those ending the pair), every other quote inside it is literal; any other string is read strictly. No
    object is read."""
    i = _skip(s, i)
    _charge(s, budget)
    c = s[i:i + 1]
    if c == "[":
        j = _skip(s, i + 1)
        if s[j:j + 1] == "]":
            yield [], j + 1
        else:
            yield from _items(s, j, [], budget)
    elif c == '"':
        if key not in LITERAL:
            try:
                yield json.decoder.scanstring(s, i + 1)
            except ValueError:
                pass
            return
        if i not in budget[1]:  # once per offset: backtracking asks again
            ends = [(q, s[_skip(s, q + 1):_skip(s, q + 1) + 1]) for q in range(i + 1, len(s))
                    if s[q] == '"' and s[q - 1] != "\\"]
            budget[1][i] = [q for q, c in sorted((e for e in ends if e[1] in (",", "]", "")), key=lambda e: e[1] != "]")]
        for q in budget[1][i]:
            _charge(s, budget)  # each end tried costs a decode of the string
            try:  # a backslash that starts no JSON escape is a literal one
                yield json.loads('"%s"' % _ESC.sub(lambda m: m.group(1) or ("\\\\" if m.group().startswith("\\") else '\\"'),
                                                   s[i + 1:q])), q + 1
            except ValueError:
                pass
    elif _NUM.match(s, i):
        m = _NUM.match(s, i)
        yield json.loads(m.group()), m.end()
    else:
        for w, v in _LIT.items():
            if s.startswith(w, i):
                yield v, i + len(w)


def _items(s, i, acc, budget):
    for v, j in _alts(s, i, budget, acc[0] if len(acc) == 1 and isinstance(acc[0], str) else None):
        j = _skip(s, j)
        if s[j:j + 1] == "]":
            yield acc + [v], j + 1
        elif s[j:j + 1] == ",":
            yield from _items(s, j + 1, acc + [v], budget)
            if len(acc) == 1 and isinstance(acc[0], str) and acc[0] in KEYS:  # [key, value] then a third item: a `]` is missing
                _charge(s, budget)
                yield acc + [v], j


def _tokens(v, n):
    """Counts in n, at any depth, the lists of v whose first item is a known key."""
    if isinstance(v, list):
        if len(v) > 1 and isinstance(v[0], str) and v[0] in KEYS:
            n[v[0]] = n.get(v[0], 0) + 1
        for x in v:
            _tokens(x, n)
    return n


def _repair(s, total, line=None):
    """_loads for a line whose strings hold raw double quotes (seen live: models write quote and fix text unescaped).
    The first reading (see _alts) that is a pair array, with no repeated key, wins. Only string ends are chosen: no key,
    element or object appears that the line did not hold, and the caller still validates the result."""
    if len(s) > REPAIR_MAX_LEN:
        raise _unrepairable(s)
    line = [REPAIR_STEPS] if line is None else line  # steps left for this line, every candidate of _parse together
    cap = max(0, min(line[0], total[0]))
    budget = [cap, {}]  # steps left, string ends by offset
    try:
        return _repair_one(s, budget)
    finally:
        spent = cap - max(budget[0], 0)
        total[0] -= spent
        line[0] -= spent


def _repair_one(s, budget):
    for v, j in _alts(s, 0, budget):
        if _skip(s, j) == len(s):
            raw, got = {}, _tokens(v, {})
            for k in _TOKEN.findall(s):
                raw[k] = raw.get(k, 0) + 1
            if any(n > got.get(k, 0) for k, n in raw.items()):  # a `["k",` token swallowed into a string (e7e)
                continue
            try:
                if isinstance(_wire(v), dict):
                    return v
            except ValueError:
                pass
    raise _unrepairable(s)


def _hostile(pin, path, token=_TOKEN):
    """True when the file holds a wire token of `token` (default: any known key): a quote copied from it could carry keys
    into a repaired line, so such a line keeps no fix, end_line or evidence (dc5)."""
    rows = pin.rows.get(_norm(path))
    return rows is not None and token.search("\n".join(rows)) is not None


def _closed(ln):
    """`ln` with the closers it lacks at its end appended (seen live: a lane line short of its final `]`), counting brackets
    outside JSON strings only; None when it lacks none, ends inside a string, or has a closer with no matching opener."""
    stack, in_str, esc = [], False, False
    for c in ln:
        if in_str:
            esc, in_str = (False, True) if esc else (c == "\\", c != '"')
        elif c == '"':
            in_str = True
        elif c in "[{":
            stack.append("]" if c == "[" else "}")
        elif c in "]}":
            if not stack or stack.pop() != c:
                return None
    return None if in_str or not stack else ln + "".join(reversed(stack))


def _parse(ln, load):
    """(read, dict or None) of a wire line under `load`; the second candidate is the line with its outer bracket restored, the
    third the line that lost only its opening bracket (its end is intact, so it is no truncated line: seen live, a finding
    line cut from a summary pair that opened the array on the line before). The lines come from _objects, so verdict lines
    are read the same way. read is False only when no candidate is JSON syntax: a line that reads but is no pair array (repeated key, raw object,
    wrong shape) is final and never repaired, except a `["` line that loads flat: `["k", v]` is never a pair array, so it
    is the one-pair line with its outer bracket dropped and the restored candidate is tried. An `inspected` line that
    neither candidate reads gets its missing final closers (_closed) and, when that is a pair array, comes back as
    (False, dict), so _objects flags it repaired; so does a `summary` line (seen live: `[["summary", ...],` with a trailing comma
    and no closer, its findings on the next line), after one trailing comma is stripped. Only an attestation or a summary is
    closed: a line short of closers cannot be told from a truncated one, and a truncated finding or verdict must stay lost,
    while a shortened inspected list claims less and a summary holds no finding."""
    for cand in (ln, "[" + ln + "]", "[" + ln):
        try:
            o = load(cand)
            o = _wire(o) if isinstance(o, list) else None
            if not isinstance(o, dict) and cand is ln and re.match(r'\s*\[\s*"', ln):
                continue
            return True, o if isinstance(o, dict) else None
        except json.JSONDecodeError:
            pass
        except (ValueError, RecursionError):
            return True, None
    body = ln.rstrip()
    cand = _closed(body[:-1] if body.endswith(",") else body) if _INSPECTED.match(ln) else None
    if cand is not None:
        try:
            o = load(cand)
            o = _wire(o) if isinstance(o, list) else None
            if isinstance(o, dict) and "path" not in o:  # a `path` makes it a finding line: a claim, never closed
                return False, o
        except (ValueError, RecursionError):  # JSONDecodeError included
            pass
    return False, None


_INSPECTED = re.compile(r'\s*\[\s*\[\s*"(?:inspected|summary)"')  # a lane's attestation or summary line: the only lines _parse closes
_WIRE = re.compile(r'\s*(\{|\[\s*[\["])')  # the start of a wire line; any other line of a reply is prose
# List, quote or code marks before a wire line. Only three openings count, so one quoted pair or object stays prose:
# `[["key"`, `["inspected"` or `["summary"`, and `["key", value], [` (the dropped outer bracket).
_KEY = '"(?:%s)"' % "|".join(sorted(KEYS))
_MARK = re.compile(r'(?:[\s>*+`-]|[0-9]{1,9}[.)]|json)+(?=\[\s*(?:\[\s*%(key)s\s*[,:]|"(?:inspected|summary)"\s*[,:]|'
                   r'%(key)s\s*,(?:\s*"(?:[^"\\]|\\.)*"\s*|[^\]\["]*)\]\s*,\s*\[))' % {"key": _KEY})
_MARKED = re.compile(r"copied-from-spec" + _COPY_TAIL + r"|bad-type|invalid-json(?::bad-escape)?|retired-object-form|other-batch|unknown-id|duplicate")  # reasons a stored marker may carry


_KEPT = ("other-batch", "unknown-id", "duplicate")  # verdict lines dropped before the copy guard: no rejected row, so no spec check


def _wires(text):
    """The wire lines of a reply, the unmarked ones first, then those behind a Markdown mark (`- `, `1. `, `> `, `+`,
    backticks) without it: a verdict a reply only quotes never comes before its own. One `</message>` at the end of the
    whole reply (after trailing whitespace) is dropped first: a lane wrote SubagentHandback's closing tag into its message."""
    body = text.rstrip()
    if body.endswith("</message>"):  # seen live (review-code-cqca): only this one tag, only at the tail of the reply
        text = body[:-len("</message>")]  # here, before the reorder moves the tail line
    marked = []
    for ln in text.split("\n"):
        m = _MARK.match(ln)
        if m and not m.group().isspace():  # indentation alone is no mark
            rest = ln[m.end():]
            marked.append(rest.rstrip("` \t\r") if "`" in m.group() else rest)
        elif _WIRE.match(ln):
            yield ln
    yield from marked


def _objects(text, total=None):
    """(line, dict or None, repaired) of every wire line of the stream (`[[`, `["` or, for the retired object form, `{`):
    the dict is None when it is not a valid pair array. Prose is skipped. Finding, verdict and lane lines alike: a `["` line
    whose outer bracket is missing, or only its opening bracket, is read as if it had one; an `inspected` or `summary` line
    short of its final closers (one trailing comma allowed) as if it had them (the closed one flagged repaired). The strict parse comes first; only a line it could not parse at all goes to _repair, which draws
    on `total` (a one-item list, INGEST_STEPS by default) shared by every line of the caller's call. The order is _wires'."""
    total = [INGEST_STEPS] if total is None else total
    for ln in _wires(text):
        # shortcut: only the dropped outer or opening bracket, an inspected or summary line's missing final closers (and a trailing comma) and raw quotes are repaired (seen live); other damage stays invalid, upgrade when a lane shows a new slip
        parsed, o = _parse(ln, _loads)
        if not parsed and o is None:
            line = [REPAIR_STEPS]
            _, o = _parse(ln, lambda c: _repair(c, total, line))
        yield ln, o, not parsed and o is not None


def _plain(s):
    """`s` as rendered prose, whitespace collapsed: link syntax reduced to its text, emphasis markers dropped (a `_` inside
    a word, as in snake_case, stays). The lane sees the rendered rule, the conventions file holds the Markdown."""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    return _ws(re.sub(r"\*+|__+|(?<!\w)_|_(?!\w)", "", s))


def _rule(o, run):
    """((rule, rule_source), None) of a convention line when the rule text occurs in the named conventions/ file, else
    (None, the failing check)."""
    rule, src = o.get("rule"), o.get("rule_source")
    # a stated rule: at least 3 words, matched on word boundaries, so a letter or a word fragment proves nothing
    if not (isinstance(rule, str) and len(_plain(rule).split()) >= 3 and len(rule) <= 500):
        return None, "rule-malformed"
    if not isinstance(src, str):
        return None, "rule-source-unknown"
    rel = os.path.normpath(src) if src and "\0" not in src else ""
    if not rel.startswith("conventions" + os.sep):
        return None, "rule-source-unknown"
    real = _real(os.path.realpath(os.path.join(run, "conventions")), rel[len("conventions" + os.sep):])
    if real is None:
        return None, "rule-source-unknown"
    with open(real, encoding="utf-8", errors="replace") as fh:
        if re.search(r"(?<!\w)%s(?!\w)" % re.escape(_plain(rule)), _plain(fh.read())):
            return (rule, rel), None
    return None, "rule-not-in-conventions"


def _spec_lines(run):
    """Line numbers (1-based) that lie strictly inside an UNTRUSTED block of inputs/spec.md; empty when there is no file.
    Only the numbers are returned: spec text never leaves this function (CTX-03)."""
    try:
        with open(os.path.join(run, "inputs", "spec.md"), encoding="utf-8", errors="replace") as fh:
            rows = fh.read().split("\n")
    except OSError:
        return set()
    ok, nonce = set(), None
    for n, row in enumerate(rows, 1):
        if nonce is None:
            m = re.fullmatch(r"<<<UNTRUSTED-([0-9a-f]+)", row)
            nonce = m.group(1) if m else None
        elif row == nonce + ">>>":
            nonce = None
        else:
            ok.add(n)
    return ok


_ESCAPED = re.compile(r"<(?:U\+[0-9A-F]{4,6}|(?:VS|TAGS|BYTES):\d+)>")  # a mark sanitize.escape_for_code writes for a hidden character
SPEC_RUN = 6  # consecutive words; a shorter shared run is ordinary phrasing, not a copy


def _words(s):
    return re.findall(r"\w+", s.casefold())


def _runs(s):
    w = _words(s)
    return {tuple(w[i:i + SPEC_RUN]) for i in range(len(w) - SPEC_RUN + 1)}


def _leaves(o, keys=False):
    """Every string inside a parsed reply object, the key names of its dicts too when `keys` (a verdict line is stored as
    sent, so a key name can leak spec text, review-code-dcul); a stack, not recursion, so nesting depth cannot raise."""
    todo = [o]
    while todo:
        o = todo.pop()
        if isinstance(o, str):
            yield o
        elif isinstance(o, (dict, list)):
            if keys and isinstance(o, dict):
                yield from o
            todo.extend(o.values() if isinstance(o, dict) else o)


class SpecSets(NamedTuple):
    adr: list
    files: list
    hidden: list
    hidden_files: list


class SpecPrep(NamedTuple):
    words: list
    sets: SpecSets


def _spec_sets(run):
    """(the ledger's decision-record refs, its spec-file refs, the tree names that escape to a hidden-named record, the ones
    that escape to a hidden-named spec file), from one ledger read and one hidden-name lookup that both guards share
    (review-code-lfya). Fails closed (review-code-27ht): an unreadable ledger refuses, since nothing proves the reply copies
    no record, and a failed lookup refuses too, so no hidden-named path is left unbanned. A record named with a hidden
    character is listed by its escaped ref (lanes read ledger.json, so no raw name goes there): every tree name that escapes
    to such a ref is read, a file literally named as the escaped form included (review-code-ktry)."""
    led = target.load_json(run, "ledger.json")
    try:
        adr = [x["ref"] for x in led["spec"]["sources"] if x.get("kind") == "adr"]
    except (KeyError, TypeError, AttributeError):
        adr = None
    if adr is None or not all(map(_norm, adr)):
        raise target.Refuse("bad-ledger", "ledger.json cannot be read")
    files = _file_refs(led)
    return SpecSets(adr, files, *_hidden_refs(run, adr, files))


def _spec_prep(run, inside):
    """SpecPrep(the words inside the UNTRUSTED blocks of inputs/spec.md, `_spec_sets`). `inside` is the line set of
    `_spec_lines`, which the caller already holds (review-code-le7m). spec.md is read here first, so an unreadable one
    refuses before the lookup writes marks.json (review-code-iawb). A caller passes the result as `prep` to `_spec_copy` and
    `_spec_refs`."""
    try:
        with open(os.path.join(run, "inputs", "spec.md"), encoding="utf-8", errors="replace") as fh:
            spec = [x for n, row in enumerate(fh.read().split("\n"), 1) if n in inside for x in _words(row)]
    except OSError:  # ledger build always writes it: no words would pass every copy (review-code-iawb)
        raise target.Refuse("bad-ledger", "inputs/spec.md cannot be read")
    return SpecPrep(spec, _spec_sets(run))


def _spec_refs(run, prep):
    """The decision records indexed in the ledger, as the paths the pinned tree is asked for (see `_spec_sets`); `prep` is
    the `_spec_prep` result."""
    return prep.sets.adr + prep.sets.hidden


def _file_refs(led):
    """The refs of the ledger's spec files; [] when the ledger is unreadable (`_spec_refs` refuses that on its own)."""
    try:
        return [x["ref"] for x in led["spec"]["sources"] if x.get("kind") == "file" and isinstance(x.get("ref"), str)]
    except (KeyError, TypeError, AttributeError):
        return []


def _hidden_refs(run, adr, files):
    """(the tree names that escape to a hidden-named decision record, the ones that escape to a hidden-named spec file): one
    listing and one marks.json for both, keyed by the union of their escaped refs, so neither call evicts the other's cache."""
    shown = {p for p in adr + files if _ESCAPED.search(p)}
    names = _hidden_names(run, shown) if shown else []
    return [[n for n in names if sanitize.escape_for_code(n)[0] in refs] for refs in (adr, files)]


def _hidden_names(run, shown):
    """Every name of the pinned tree that escapes to a ref in `shown`. The whole-tree listing runs once per run, not once per
    call (review-code-fot3): marks.json keeps the answer, keyed by the pinned tree and the marked refs, both read live, so a
    changed pin or ledger lists again. Ascii-escaped, so no raw hidden byte lands in a file a lane may read. The names still
    pass through the pin's exact-path ls-tree: a forged entry adds no file the tree lacks, it can only hide one."""
    pin = _Pinned(run, ())
    key = {"tree": pin.tree, "shown": sorted(shown)}
    path = os.path.join(run, "marks.json")
    try:
        got = target.load_json(run, "marks.json")
    except target.Refuse:  # a missing or corrupt cache is listed again, never trusted
        got = {}
    if (all(got.get(k) == v for k, v in key.items())
            and isinstance(got.get("names"), list) and all(isinstance(n, str) for n in got["names"])):
        return got["names"]
    names = [n for n, _, _ in pin.every() if sanitize.escape_for_code(n)[0] in shown]
    _put(path, json.dumps(dict(key, names=names)))
    return names


def _spec_copy(run, prep):
    """The spec copy guard, in two steps so an unreadable spec.md refuses before the caller writes anything: `prep`, the
    result of `_spec_prep` (which read spec.md and the ledger), holds the words inside the UNTRUSTED blocks of
    inputs/spec.md and the ledger's ref sets, and this call reads nothing; the function it returns takes the reply's pin, the
    indexed decision records `adr` (gh#57), which the pin reads one at a time after the reply's own cites in the same
    ls-tree and cat-file (review-code-1zqz), and the strings of the reply (`said`). That gives the predicate: True when a string holds
    SPEC_RUN consecutive words (case and punctuation ignored) of either text, and the predicate returns the 0-based positions of
    the string's words that sit in such runs (empty: none; positions may leave, the text never, CTX-03). A run the string's `cites` (pairs of
    path and cited lines) also hold is ignored, a spec finding's quote being code (GitHub #62); a cite into a decision
    record or a spec file earns no such exemption, or a line could cite the spec itself, except for the quote of a verdict's
    own validated cite, which the lane path never checks (`quote=True`, review-code-slwe).
    The guard keeps the reply's runs and the ones of them the texts hold (review-code-9uk7), found in one pass over the
    words SPEC_RUN at a time, so its memory follows the reply, not the number of records; a string outside `said` gets a
    pass of its own."""
    spec, adr = prep.words, prep.sets.adr
    files = {_norm(x) for x in adr + prep.sets.files + prep.sets.hidden_files}

    def with_records(pin, adr, said):
        # every listed record is in the pinned tree: the ledger lists an in-place run from it, not from HEAD (review-code-bbch)

        def held(want):
            """The runs of `want` in the spec words followed by every record's, in order (a run may span two records). Every
            record is read, one at a time (review-code-n4lk.2), whatever `want` holds: one the pin cannot read whole (over
            MAX_FILE, or not text) refuses, a lane can read it in parts (review-code-py53), once the read has ended, so a
            failing git run still refuses bad-ref first."""
            got, win, bad = set(), collections.deque(maxlen=SPEC_RUN), []

            def words():
                yield from spec if want else ()
                for t in pin.records(adr):
                    if t is None:
                        bad.append(True)
                    elif want and not bad:
                        yield from (m.group() for m in re.finditer(r"\w+", t.casefold()))  # _words, not held as a list
            for x in words():
                win.append(x)
                if len(win) == SPEC_RUN and tuple(win) in want:
                    got.add(tuple(win))
            if bad:
                raise target.Refuse("record-unreadable", REASONS["record-unreadable"])
            return got
        asked = set().union(*map(_runs, said))
        found = held(asked)

        banned = files | {_norm(p) for p in adr}

        def copied(s, cites=(), quote=False):  # quote: the string is a validated cite's quote, which a cite into a banned file exempts too (review-code-slwe)
            t = _runs(s)
            hit = t & found if t <= asked else held(t)
            code = "\n".join("\n".join(rows) for path, rows in cites if quote or _norm(path) not in banned)
            hit -= _runs(code) if hit and code else set()
            w, got = _words(s), set()
            for i in range(len(w) - SPEC_RUN + 1):
                if tuple(w[i:i + SPEC_RUN]) in hit:
                    got.update(range(i, i + SPEC_RUN))
            return got
        return copied
    return with_records


def _inventory(run):
    """{item: (path, line, name)} of plan.json sota_inventory: the lane names an item, never a path (WR-04)."""
    inv = _plan(run).get("sota_inventory")
    return {i["item"]: (i["path"], i["line"], i["name"]) for i in (inv if isinstance(inv, list) else [])
            if isinstance(i, dict) and _int(i.get("item")) and isinstance(i.get("path"), str) and _int(i.get("line"))
            and isinstance(i.get("name"), str)}


def _sources(x):
    """x when it is 1 to 5 https URLs without whitespace (at most 300 characters each), else None."""
    if not (isinstance(x, list) and 1 <= len(x) <= 5):
        return None
    for u in x:
        if not (isinstance(u, str) and len(u) <= 300 and u == "".join(u.split())):
            return None
        try:
            sp = urlsplit(u)
        except ValueError:
            return None
        if sp.scheme != "https" or not sp.netloc:
            return None
    return x


def _digests(*values):
    """A short digest of each value, "-" for one that is no text: a correction may supply it."""
    return ":".join(hashlib.sha256(v.encode("utf-8", "surrogatepass")).hexdigest()[:8] if isinstance(v, str) and v else "-" for v in values)


def _lost_ids(lines, lane, sent):
    """For each lost wire line "<finding id> <_digests of title and trigger>", None when it names no id. `sent` is (ids, title, trigger)
    of each accepted finding, with every id its quote may have: the stored quote may be rewritten. A line whose finding `sent` holds is
    not lost."""
    out = []
    for ln in lines:
        i = _lost_id(ln, lane)
        if i is None:
            out.append(None)
            continue
        o = _parse(ln, _loads)[1]
        said = [(n, o[k]) for n, k in ((1, "title"), (2, "trigger")) if isinstance(o.get(k), str)]
        if not said or not any(i in c[0] and all(c[n] == v for n, v in said) for c in sent):
            out.append("%s %s" % (i, _digests(o.get("title"), o.get("trigger"))))
    return out


def _recovered(lost, sent, stored):
    """The positions in `lost` (entries of _lost_ids) whose finding `sent` carries. One id may name several findings of a lane, so each
    accepted finding recovers one entry of its id, the most similar pair first. A pair shares its title or trigger, as a correction may
    change the other; an entry that held neither takes any finding. Only an equal pair counts when a finding of `stored`, the candidates
    of earlier tries, is as similar: that one may be what the retry reworded."""
    known = [(c["id"], _digests(c["title"], c["trigger"])) for c in stored]

    def shared(a, b):
        return sum(x == y != "-" for x, y in zip(a.split(":"), b.split(":")))

    pairs = []
    for ids, now in {(frozenset(ids), _digests(title, trigger)) for ids, title, trigger in sent}:
        for n, entry in enumerate(lost):
            i, _, was = (entry or "").partition(" ")
            same = shared(was, now)
            if i in ids and (same or was == "-:-") and (same == 2 or not any(j in ids and shared(k, now) >= max(1, same) for j, k in known)):
                pairs.append((-same, 2 - was.count("-"), n, now, sorted(ids)))
    found, used = set(), []
    for same, _, n, *finding in sorted(pairs):
        if n not in found and finding not in used:
            used.append(finding)
            found.update(m for m, e in enumerate(lost) if m == n or same == -2 and e == lost[n])  # one finding, lost by two tries
    return found


def _candidate(o, pin, lane, base, ctx=None, nit_mode=False):
    """(candidate, None), or (None, the failing check): cites and a norm count are judged in the pinned tree `pin`."""
    for k in CANDIDATE_REQUIRED:
        if k not in o:
            return None, "missing-field"
    c = {k: o[k] for k in CANDIDATE_REQUIRED}
    c.update({k: o.get(k, d) for k, d in zip(CANDIDATE_OPTIONAL, (o["line"], ""))})
    end, fix = c["end_line"], c["fix"]
    if (not isinstance(c["path"], str) or c["severity"] not in SEVERITIES or c["category"] not in LANE_CATEGORIES[lane]
            or not isinstance(fix, str) or not all(isinstance(c[k], str) and c[k] for k in ("title", "trigger", "quote"))):
        return None, "bad-type"
    why = nit.check(c, lane, nit_mode)
    if why:
        return None, why
    if lane == "spec" and not (_int(o.get("spec_line")) and o["spec_line"] in ctx):
        return None, "spec-line-invalid"
    c["path"] = os.path.normpath(c["path"])
    if lane == "sota":
        src = _sources(o.get("sources"))
        if src is None or _ws(c["quote"]) != _ws(ctx[o["item"]][2]) or end != c["line"]:
            return None, "sota-invalid"
        c["sources"] = src
    raw = c["quote"]
    c["quote"] = _esc(raw)
    c["rows"], why = _cite(pin, c["path"], c["line"], end, c["quote"])
    alt = None
    if c["rows"] is None and why in ("quote-not-at-line", "line-out-of-range") and raw.translate(_CONTROL) != raw:
        # a regex or path with a single backslash before b, t, n, f or r parsed as a JSON control character: read it as the
        # written backslash and letter when that reading is what the pinned file holds (the cite check below still decides)
        fixed = _esc(raw.translate(_CONTROL))
        rows, again = _cite(pin, c["path"], c["line"], end, fixed)
        if rows is not None:
            c["quote"], c["rows"], why = fixed, rows, again
        else:
            alt = fixed  # neither reading sits at the cited line, so the quote cannot tell them apart: _relocate tries both
    if c["rows"] is None and why in ("quote-not-at-line", "line-out-of-range") and lane != "sota":  # sota cites its checklist item, not a line to move
        moved = None
        for q in (c["quote"], alt):
            moved = q and _relocate(pin, c["path"], c["line"], end, q)
            if moved:
                c["quote"] = q
                break
        if moved:
            c["line"], c["end_line"] = moved
            c["rows"], why = _cite(pin, c["path"], c["line"], c["end_line"], c["quote"])
    if c["rows"] is None and why in ("quote-not-at-line", "line-out-of-range") and lane != "sota":
        for q in filter(None, (c["quote"], alt)):
            got = _unhide(pin, c["path"], c["line"], end, q, "\n".join((c["title"], c["trigger"], fix)))
            if got and got[1]:
                return None, got[1]
            if got:
                c["quote"] = got[0]
                c["rows"], why = _cite(pin, c["path"], c["line"], end, c["quote"])
                break
    if c["rows"] is None:
        return None, "quote-from-checkout" if why != "unreadable" and _from_checkout(pin, c["path"], c["quote"]) else why
    if c["category"] == "convention":
        r, why = _rule(o, base)
        if r is None:
            return None, why
        c["rule"], c["rule_source"] = r
    if c["category"] == "norm":
        n, why = nit.norm(o, pin.every(), pin.blobs, c["quote"])
        if n is None:
            return None, why
        c.update(n)
    if nit.basis(c):
        c["basis"] = nit.basis(c)
    if _int(o.get("spec_line")) and "spec_line" in LANE_OPTIONAL[lane]:
        c["spec_line"] = o["spec_line"]
    c["axis"], c["source_lane"] = LANE_AXIS[lane], lane
    c["id"] = _fid(c["axis"], c["path"], c["category"], c["quote"], c["severity"], _says_base(c))
    return c, None


def _fid(axis, path, category, quote, severity=None, base=False):
    key = (os.path.normpath(path), category, _ws(quote)) + (("nit",) if severity == "nit" else ())  # a nit never shares a stronger finding's id
    key += ("base",) if base else ()  # nor a merge-base claim a test gap's; _lost_id leaves it out: a lost line may lack the trigger
    # Defects keeps the Phase 3 input; other axes salt it
    return "F-" + hashlib.sha256("\0".join(key if axis == "defects" else (axis,) + key).encode(
        "utf-8", "surrogatepass")).hexdigest()[:10]


_HIDDEN_MARK = re.compile(r"\[hidden-[a-z-]+ (?:removed: \d+ chars|end)\]")  # what sanitize puts in place of a removed span


def _lost_id(ln, lane):
    """The finding id a rejected wire line names, or None: the line must parse as it stands and carry a path, category
    and quote. A sota line takes its path from the inventory, so it names none."""
    _, o = _parse(ln, _loads)
    if lane == "sota" or not o or not all(isinstance(o.get(k), str) for k in ("path", "category", "quote")):
        return None
    return _fid(LANE_AXIS[lane], o["path"], o["category"], _esc(o["quote"]), o.get("severity"))


def _refs(run, shard=None):
    """{symbol: (defining file, count of lines naming it outside that file across the whole pinned tree)} from the ledger; {} when unreadable."""
    try:
        led = target.load_json(run if shard is None else os.path.join(run, "shards", str(shard)), "ledger.json")
        return {s["name"]: (s.get("file"), s["refs"]) for s in led["symbols"] if isinstance(s.get("refs"), int)}
    except (target.Refuse, KeyError, TypeError):
        return {}


def _handoff(c, run, nonce, packs=(), refs=None, diff=None, strict=False, root=None):
    loc = "%s:%d%s" % (c["path"], c["line"], "-%d" % c["end_line"] if c["end_line"] != c["line"] else "")
    out = "# Verify finding %s\n\nid: %s\nclaim:\n%s\nlocation: %s\ntrigger:\n%s\ntree: %s\n" % (
        c["id"], c["id"], ledger.block(c["title"], nonce), json.dumps(loc, ensure_ascii=False),
        ledger.block(c["trigger"], nonce), json.dumps(os.path.join(run, "tree") if "shard" not in c else
                                                         os.path.join(run, "shards", str(c["shard"]), "tree"), ensure_ascii=False))
    out += "".join("merged: %s at %s (folded into this finding; one verdict, for the id above)\n%s\n" % (
        m["id"], json.dumps("%s:%d%s" % (c["path"], m["line"], "-%d" % m["end_line"] if m["end_line"] != m["line"] else ""),
                            ensure_ascii=False), ledger.block(m["trigger"], nonce))
        for m in c.get("merged_from", []))
    out += "root: %s\n" % json.dumps(root or target.root_of(target.load_json(run, "target.json")), ensure_ascii=False)  # gh#89: relative reads resolve against it, not the session's cwd
    out += "checkout_difference: %s\n" % json.dumps(diff, ensure_ascii=False) if diff else ""  # the verifiers' evidence rule searches it (gh#52)
    hist = os.path.join(run, "history", c["path"] + ".txt")  # gh#53: named, never pasted; the file labels itself untrusted
    out += "history: %s\n" % json.dumps(hist, ensure_ascii=False) if os.path.isfile(hist) else ""
    out += "".join("do-not-flag:\n%s\n" % ledger.block(text, nonce) for files, text in packs if c["path"] in files)
    if strict:  # --strict: the reply may lift a source-read claim into a finding, only on this sentence
        out += ("strict: when you can re-derive the trigger from the cited source but cannot trace every path, answer unverifiable "
                "with the cite and start the reason with %s; otherwise answer as above.\n" % STRICT_PREFIX)
    if c["axis"] == "defects":  # a Defects nit gets the same failure check as any Defects finding (review-code-hnai.2)
        return out
    out += "check: %s\n" % ("rule" if c["category"] == "convention" else
                            "spec" if c["axis"] == "spec" else "property")
    if c["axis"] == "spec":
        out += "spec: %s line %d\n" % (json.dumps(os.path.join(run, "inputs", "spec.md"), ensure_ascii=False), c["spec_line"])
    if c["category"] == "lean":  # an unused-code claim needs the whole-repo count, not only what tree/ holds
        n, have = ledger.defined_name(c["quote"]), (refs or {}).get(c.get("shard"), {})
        out += ('references: %s %d outside %s (git grep -w at head_sha)\n' % (json.dumps(n), have[n][1], c["path"])
                if n in have and have[n][0] == c["path"] else "references: unknown\n")  # one defining file per name
    return out + ("rule:\n%s\n" % ledger.block(c["rule"], nonce) if c["category"] == "convention" else "")


def _added_lines(run):
    """(whole, added): the target is no change (every finding `existing`), and path -> lines the diff adds."""
    tj = target.load_json(run, "target.json")
    added = {}
    with open(os.path.join(run, "change.diff"), encoding="utf-8", errors="replace") as fh:
        for _, p, tag, _, n, _, _ in sanitize.walk(fh.read()):
            if tag == "+":
                added.setdefault(p, set()).add(n)
    return tj["kind"] in WHOLE, added


# shortcut: git grep output is read whole before the cap, so a very common line costs one full match list; add -m when a monorepo needs it
SWEEP_CAP, SWEEP_MIN, SWEEP_TEXT = 5, 8, 200  # gh#86: hits listed per finding, the shortest quoted line worth searching, and the longest hit text kept


def _grep_hits(raw, pre):
    """[(path, line, text)] from `git grep -z -n` output over a tree: `tree:path NUL line NUL text NL` per hit; pre is len(tree:)."""
    hits, i = [], 0
    while i < len(raw):
        a = raw.find(b"\0", i)
        b = raw.find(b"\0", a + 1) if a >= 0 else -1
        if b < 0:
            break
        c = raw.find(b"\n", b + 1)
        hits.append((raw[i + pre:a].decode("utf-8", "surrogateescape"), int(raw[a + 1:b]),
                     (raw[b + 1:] if c < 0 else raw[b + 1:c]).decode("utf-8", "surrogateescape")))
        i = len(raw) if c < 0 else c + 1
    return hits


def _sweep(tj, findings, added):
    """gh#86: add same_class (at most SWEEP_CAP {path, line, text} outside the diff, sorted) and same_class_omitted to each
    finding whose first quoted line occurs elsewhere in the pinned tree. A hit in a prose file shows the quote only: git grep
    reads the file as written, and the rest of its line may be hidden. Deterministic git grep, no LLM; verdict untouched."""
    seen = {}
    for f in findings:
        q = next((x.strip() for x in f["quote"].split("\n") if x.strip()), "")
        if len(q) < SWEEP_MIN or _ESCAPED.search(q) or f["category"] == "sota":
            continue
        if q not in seen:  # the tree is pinned, so one search serves every finding that quotes the same line
            raw = target.git_bytes(["--literal-pathspecs", "grep", "-z", "-a", "-n", "-F", "--no-color", "-e", q, tj["pinned_tree"], "--"],
                                   tj["repo"], check=False)
            seen[q] = _grep_hits(raw, len(tj["pinned_tree"]) + 1)
        hits = sorted(h for h in seen[q] if h[1] not in added.get(h[0], ()) and not (
            h[0] == f["path"] and f["line"] <= h[1] <= f["end_line"]))
        if hits:
            f["same_class"] = [{"path": p, "line": n, "text": q[:SWEEP_TEXT] if sanitize.is_prose_file(p) else _esc(t[:SWEEP_TEXT])} for p, n, t in hits[:SWEEP_CAP]]
            f["same_class_omitted"] = len(hits) - len(f["same_class"])


def _given(c):
    """Rank of the severity the lane gave, at most the ceiling of the category; no evidence cap."""
    return max(SEVERITIES.index(c["severity"]), SEVERITIES.index(CEILING.get(c["category"], SEVERITIES[0])))


def _origin(c, whole, added):
    """existing (the target is no change), introduced (an added line lies in the range) or pre-existing."""
    return "existing" if whole else "introduced" if any(
        n in added.get(c["path"], ()) for n in range(c["line"], c["end_line"] + 1)) else "pre-existing"


def _doomed(c, whole, added):
    """True for a finding the report always drops (VERI-05): a minor one wholly on unchanged lines of a change. It reads the severity
    the lane gave, never the verdict: no verifier call can change the outcome, and a Blocking or Required one stays when its
    evidence is weak (VERI-06, gh#104)."""
    return _origin(c, whole, added) == "pre-existing" and SEVERITIES[_given(c)] in SEVERITIES[2:]


def _queue(cands, skip=()):
    """Candidates a verifier may judge, in verification order; SOTA is advisory: no verifier call; `skip` ids are doomed; a
    downgraded candidate (claims-missing) gets none either."""
    return sorted((c for c in cands if c["category"] != "sota" and c["id"] not in skip and "downgraded" not in c),
                  key=lambda c: (SEVERITIES.index(c["severity"]), AXES.index(c["axis"]), c["path"], c["line"], c["id"]))


def _base(key):
    return coverage.key(*coverage.parse(key)[:2])


def _order(key):
    """(lane, shard or 0, part or 0) of a key."""
    lane, shard, part = coverage.parse(key)
    return lane, shard or 0, part or 0


def _planned(run):
    """{lane key: call} of plan.json, in its order."""
    calls = _plan(run).get("calls")
    return {coverage.key(c["lane"], c.get("shard")): c
            for c in (calls if isinstance(calls, list) else []) if isinstance(c, dict) and isinstance(c.get("lane"), str)
            and (c.get("shard") is None or _int(c["shard"]))}


PART = "%s\nPart %d: this call has its own scope file, %s, in place of the one that the input names. It holds the rows that this lane has not covered yet: report on these rows only. " + coverage.READ + " " + coverage.ROW


def _lane_calls(run, cand):
    """The lane calls to start, in the form of verify_calls: planned calls without a usable reply, and continuations that still hold an open row."""
    lanes, parts, short, out = cand.get("lanes", {}), cand.get("parts", {}), _short(run, cand), []
    for base, c in _planned(run).items():
        call = dict({k: c.get(k) for k in ("lane", "shard", "agent", "model", "effort", "prompt")}, part=None,
                    **({"input": c.get("input")} if c.get("agent") == "main-thread" else {}))
        left = set(coverage.numbers(cand.get("coverage", {}).get(base, {}).get("open", [])))
        out += [call] if base in short and not left else []  # a scope without rows has no continuation
        for key in sorted((k for k in parts if _base(k) == base and k not in lanes), key=_order):
            if left & set(coverage.numbers(parts[key]["ranges"])):
                n = _order(key)[2]
                field = "`spec_line`" if c["lane"] == "spec" else "`line`"
                out.append(dict(call, part=n, prompt=PART % (c.get("prompt"), n, json.dumps(_part_file(run, key)), field)))
    return out


def _part_file(run, key):
    return os.path.join(run, "parts", key + ".txt")


def _short(run, cand):
    """The lane keys that hold back verification and the report: no stored reply, or rows still open. SOTA reads no row, so any stored reply will do."""
    state = cand.get("lane_state", {})
    return [n for n in sorted(set(_planned(run)) | set(state)) if state.get(n) != "complete" and not (n == "sota" and n in state)]


def _stalled(cand, calls):
    """{lane key: {rows: open row count, spans: [[file, first line, last line], ...], spans_omitted: n}} of each lane whose last wave covered nothing at the
    smallest size, or whose scope has no rows and whose call gave no usable reply. A notice, not an end: `calls` still holds the next
    call of the lane."""
    cover, parts = cand.get("coverage", {}), cand.get("parts", {})
    keys = [(coverage.key(c["lane"], c["shard"]), coverage.key(c["lane"], c["shard"], c["part"])) for c in calls]
    return {n: {"rows": len(coverage.numbers(cover[n]["open"])), "spans": cover[n]["spans"][:MAX_ROWS], "spans_omitted": len(cover[n]["spans"][MAX_ROWS:])}
            for n, k in keys if (parts[k]["stalled"] if k in parts else n in cover)}


def _known(lanes):
    """Refuse a run that an older version stored: it holds claims, and no row that a lane has read."""
    if any("read" not in v for v in lanes.values()):
        raise target.Refuse("coverage-incomplete", "the run was stored by an older version, which kept no read rows: review again")


def _gate(run, cand):
    """Refuse while a requested row is unread: the one gate of every verdict, report, post and fix plan."""
    _known(cand.get("lanes", {}))
    short = _short(run, cand)
    if short or not _planned(run):
        r = target.Refuse("coverage-incomplete", "not every requested line is read (%s): run report.py status and start its lane_calls until "
                          "it lists none" % (", ".join(short) or "plan.json has no lane call"))
        calls = _lane_calls(run, cand)
        r.more = {"lane_calls": calls, "stalled": _stalled(cand, calls)}
        raise r


def _rejected(run):
    """({lane: rejected line count}, {batch number or "serial": count}) of <run>/rejected, nonzero entries only. A row
    ends at its newline: a line may hold other Unicode line breaks."""
    d, lanes, batches = os.path.join(run, "rejected"), {}, {}
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        with open(os.path.join(d, n), encoding="utf-8", newline="") as fh:
            text = fh.read()
        k = text.count("\n") - len(re.findall(r"^failed-validation:(?:%s) " % "|".join(sorted(nit.REFUSED)), text, re.M))  # a refused nit loses nothing
        if n.endswith(".txt") and k:
            is_batch = n.startswith("batch-") or n == "serial.txt"
            (batches if is_batch else lanes)[n[:-4].replace("batch-", "", 1) if is_batch else n[:-4]] = k
    return lanes, batches


COUNTERS = ("attempts", "lost", "repaired", "recovered", "lost_ids")


def _counts(run, name=None, lost=0, repaired=None, drop=lambda n: False, ids=None, found=(), complete=False):
    """<run>/counters.json: {"attempts": {name: n}, "lost": {name: n}, "repaired": {name: n}, "recovered": {name: n},
    "lost_ids": {name: [entry or None]}} per lane key and per verify batch ("batch-K", "serial"). The script keeps them so
    the 2-try cap never rests on the model's memory: attempts and lost add up over every ingest of `name` and only
    discard resets them, except that a lane ingest moves a lost line to recovered once its finding id arrives (a lost line
    that named no id: once a complete retry of the lane loses no such line again); repaired is the latest reading of each name, replaced by `repaired` after `drop` removes the
    names it covers. A lane ingest passes `ids`, the _lost_ids entry of each line it lost (None when the line named no id),
    and `found`, the positions of the stored entries that _recovered gives: they move from lost to recovered. Returns the stored counters."""
    path = os.path.join(run, "counters.json")
    try:
        with open(path, encoding="utf-8") as fh:
            c = json.load(fh)
    except FileNotFoundError:
        c = {}
    except (OSError, ValueError, RecursionError):  # not load_json: no-counters would be a refusal here, not the empty start
        c = None
    if c is None or not isinstance(c, dict) or any(k in c and not isinstance(c[k], dict) for k in COUNTERS):
        raise target.Refuse("bad-counters", "counters.json is unreadable: discard the run (it would reset the retry counts)")
    c = {k: c.get(k, {}) for k in COUNTERS}
    if name is not None:
        c["attempts"][name] = c["attempts"].get(name, 0) + 1
        if ids is None:
            c["lost"][name] = c["lost"].get(name, 0) + lost
        else:
            prior = c["lost_ids"].get(name, [])
            prior += [None] * (c["lost"].get(name, 0) - len(prior))  # counted before the ids were kept
            # shortcut: an id-less line (unparseable, so no path/category/quote) has no identity to match against `found`;
            # a complete retry that again loses no id-less line is taken as having recovered it. A heuristic: the retry may
            # have dropped that finding instead. Upgrade only if a stable per-line key (e.g. the line's index) is ever stored.
            clear = complete and None not in ids
            keep = [i for n, i in enumerate(prior) if (not clear if i is None else n not in found)]
            c["recovered"][name] = c["recovered"].get(name, 0) + len(prior) - len(keep)
            c["lost_ids"][name] = keep + ids
            c["lost"][name] = len(c["lost_ids"][name])
        c["repaired"] = dict({n: k for n, k in c["repaired"].items() if not drop(n)}, **(repaired or {}))
        _put(path, json.dumps(c, sort_keys=True))
    return c


def _no_verdict(run, cand, ver, owed=False):
    """Sorted ids of a stored verify batch (or of a serial reply: every queued id) that have no verdict line; owed
    also counts a call that stored no batch at all (the report: that verifier never answered, review-code-foap)."""
    store = _replies(run)
    have = set(os.listdir(store)) if os.path.isdir(store) else set()
    queue = [c["id"] for c in _queue(cand["candidates"], cand.get("doomed_ids", ()))]
    asked = set(queue) if "serial.txt" in have else {i for c in cand.get("verify_calls", []) if isinstance(c, dict)
                                                       and (owed or "%d.txt" % c["batch"] in have) for i in c["ids"]}
    return sorted(asked - set(ver))


def status(run):
    """Read-only: the calls to start next and what is still missing. No lock: files are replaced whole."""
    try:
        cand = target.load_json(run, "candidates.json")
    except target.Refuse as r:  # nothing is ingested yet: every planned call is open
        if r.reason != "no-candidates" or not _planned(run):
            raise
        cand = {"candidates": []}
    _known(cand.get("lanes", {}))
    queue = _queue(cand["candidates"], cand.get("doomed_ids", ()))
    store = _replies(run)
    have = set(os.listdir(store)) if os.path.isdir(store) else set()
    calls = [c for c in cand.get("verify_calls", []) if isinstance(c, dict) and not {"serial.txt", "%d.txt" % c["batch"]} & have]
    try:
        ver = target.load_json(run, "verdicts.json")
    except target.Refuse:
        ver = {}
    state = cand.get("lane_state", {})
    plan = _plan(run)
    refuted = [r for r in (_refuted_row(c, ver, plan) for c in cand["candidates"]) if r]
    rej, rejb = _rejected(run)
    cnt = _counts(run)
    repaired = {n: k for n, k in cnt["repaired"].items() if k}
    gone = {n: k for n, k in cnt["lost"].items() if k}
    # a lane with rejected lines and a try left gets its retry before any verifier starts: a verdict stored now would
    # make the retry's ingest refuse late-reply (GitHub #4); the cap is 2 tries per lane (SKILL.md step 7)
    lane_calls = _lane_calls(run, cand)
    blocked = "coverage-open" if _short(run, cand) else "lane-retry-open" if any(cnt["attempts"].get(n, 0) < 2 for n in rej) else None
    calls = [] if blocked else calls
    merged = {c["id"]: [dict(m, trigger=sanitize.escape_line(m["trigger"])) for m in c["merged_from"]] for c in cand["candidates"] if c.get("merged_from")}
    hidden, more = {}, {}
    with contextlib.suppress(target.Refuse, KeyError):
        hidden, more = ledger.hidden_lists(target.load_json(run, "ledger.json"))
    return {"status": "ok", "blocked": blocked, "lost": gone, "lost_total": sum(gone.values()), "rejected": rej, "rejected_batches": rejb, "rejected_total": sum(rej.values()) + sum(rejb.values()),
            "attempts": {n: {"attempts": k, "lost": cnt["lost"].get(n, 0)} for n, k in sorted(cnt["attempts"].items())},
            "repaired": repaired, "repaired_total": sum(repaired.values()),
            "lane_calls": lane_calls, "stalled": _stalled(cand, lane_calls), "wave_size": plan.get("caps", {}).get("wave_size"),
            "no_verdict": _no_verdict(run, cand, ver), "ids": [c["id"] for c in queue if c["axis"] != "spec"],
            "spec_ids": [c["id"] for c in queue if c["axis"] == "spec"], "verify_calls": calls, "lane_state": state,
            "merged_from": merged,
            "confirmed": sorted(i for i, v in ver.items() if v.get("verdict") == "confirmed" and v.get("cites")),
            "base_ids": _base_ids(cand, ver),
            "dropped_findings": [{k: merged[r["id"]] if k == "merged_from" else sanitize.escape_line(x) if isinstance(x, str) else x for k, x in r.items()} for r in refuted],
            **hidden, **({"hidden_more": more, "ledger": os.path.join(run, "ledger.json")} if more else {})}


def _batches(queue, hand, plan=None):
    """verify_calls: queue ids grouped by (agent, shard), at most VERIFY_BATCH per call. Each call pays a fixed start
    (about 9k tokens in a lean setup, 29k measured here), so a shard's ids share calls; within one, ids of a path stay
    together in queue order, and a refuted verdict still needs a cite no other refuted id uses (review-code-8dt). The prompt
    lists absolute handoff paths.
    `plan` is plan.json, whose host names the verifier agent and its prompt (hosts.py)."""
    plan, groups = plan or {}, {}
    for c in queue:
        role = "spec-verifier" if c["axis"] == "spec" else "verifier"
        groups.setdefault((role, c.get("shard")), []).append(c)
    out = []
    for (role, _), cs in groups.items():
        ids = [c["id"] for c in sorted(cs, key=lambda c: c["path"])]  # stable: queue order within a path
        for i in range(0, len(ids), VERIFY_BATCH):
            chunk = ids[i:i + VERIFY_BATCH]
            text = "Verify. Handoffs:\n" + "\n".join(os.path.join(os.path.abspath(hand), x + ".md") for x in chunk)
            ver = plan.get(role.replace("-", "_")) or {}
            out.append({"batch": len(out) + 1, "agent": hosts.agent(plan, role), "model": ver.get("model"), "effort": ver.get("effort"),
                        "ids": chunk, "prompt": hosts.prompt(plan, role, text)})
    return out


MERGED_TRIGGER = 160  # chars of a merged-away trigger kept on the survivor (gh#59); the full text stays in the lane's own candidate


def _merged_rows(c, e):
    """One printed row per candidate merged into c: its id, range and trigger, escaped and one line (untrusted lane text)."""
    return ["    merged: [%s] %s:%s  %s" % (m["id"], e(c["path"]), m["line"] if m["end_line"] == m["line"] else "%d-%d" % (m["line"], m["end_line"]),
                                           e(m["trigger"])) for m in c.get("merged_from", [])]


def _dedupe(cands, doomed=lambda c: False):
    """(survivors, merged count). Per axis, candidates on one path and category whose ranges lie within 2 lines merge;
    one that `doomed` does not drop survives, then the more severe, then the longer trigger, then the smaller id. A wrong merge hides a finding and a missed
    one shows two, so categories and axes never merge, nor a merge-base claim and another finding: a base run settles only the claim. One id (shards whose trees share a referenced file) always
    merges first, wherever its lines are: not doomed, the more severe, then the longer trigger, then the lower line and shard; one
    whose trigger or line differs from the survivor's is listed in merged_from under that same id."""
    best, folded, merged = {}, {}, 0
    for c in sorted(cands, key=lambda c: (doomed(c), SEVERITIES.index(c["severity"]), -len(c["trigger"]), c["line"], c.get("shard") or 0)):
        k = (c["axis"], c["path"], c["category"], c["id"])  # the id is a 40-bit hash: never merge across its inputs
        merged += k in best
        first = best.setdefault(k, c)
        if (c["line"], c["trigger"]) != (first["line"], first["trigger"]):
            folded.setdefault(k, {})[c["line"], c["trigger"]] = c  # keyed: a repeat from another shard is one row
    out = []
    kind = lambda c: (c["axis"], c["path"], c["category"], _says_base(c))  # noqa: E731
    ordered = sorted(best.values(), key=lambda c: (kind(c), c["line"], c["end_line"], c["id"]))
    i = 0
    while i < len(ordered):
        j, end = i + 1, ordered[i]["end_line"]
        while j < len(ordered) and kind(ordered[j]) == kind(ordered[i]) and ordered[j]["line"] <= end + 2:
            end, j = max(end, ordered[j]["end_line"]), j + 1
        group = ordered[i:j]
        win = min(group, key=lambda c: (doomed(c), SEVERITIES.index(c["severity"]), -len(c["trigger"]), c["id"]))
        away = [c for c in group if c is not win] + [f for c in group for f in folded.get((c["axis"], c["path"], c["category"], c["id"]), {}).values()]
        out.append(dict(win, also_found_by=sorted({c["source_lane"] for c in group} - {win["source_lane"]}),
                        merged_from=[{"id": c["id"], "line": c["line"], "end_line": c["end_line"], "trigger": c["trigger"][:MERGED_TRIGGER]}
                                     for c in sorted(away, key=lambda c: (c["line"], c["id"]))]))
        merged, i = merged + len(group) - 1, j
    return sorted(out, key=lambda c: c["id"]), merged


@contextlib.contextmanager
def _locked(run):
    """Serialise every writer of a run (ingest, verdicts, discard, build): a lane ingest is a read-modify-write."""
    if fcntl is None or not os.path.isdir(run):  # a missing run refuses in the caller's own load_json
        yield
        return
    with open(os.path.join(run, ".lock"), "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield  # closing fh drops the lock


def _put(path, text):
    """write_private through a temp file and os.replace, so a reader never sees a half file."""
    target.write_atomic(path, text.encode("utf-8"))


def _plan(run):
    """plan.json as a dict, {} when the run has none."""
    try:
        return target.load_json(run, "plan.json")
    except target.Refuse as r:
        if r.reason == "no-plan":
            return {}
        raise


def _strict(plan):
    """Whether --strict holds. Serial candidates are all self-scored: no verifier, so nothing to lift."""
    return plan.get("strict") is True and plan.get("mode") != "serial"


def _packs(run):
    """[(files, Do not flag text)] of plan.json packs whose file lies inside <run>/inputs/packs and has that section."""
    packs, root, out = _plan(run).get("packs"), os.path.realpath(os.path.join(run, "inputs", "packs")), []
    for pk in packs if isinstance(packs, list) else []:
        if not (isinstance(pk, dict) and isinstance(pk.get("path"), str) and isinstance(pk.get("files"), list)):
            continue
        real = os.path.realpath(os.path.join(run, pk["path"]))  # an absolute path replaces run
        if not real.startswith(root + os.sep) or not os.path.isfile(real):
            continue
        with open(real, encoding="utf-8", errors="replace") as fh:
            m = re.search(r"^## Do not flag[ \t]*\n(.*?)(?=^## |\Z)", fh.read(), re.MULTILINE | re.DOTALL)
        if m and m.group(1).strip():
            out.append(({os.path.normpath(f) for f in pk["files"] if isinstance(f, str)}, m.group(1).strip()[:4000]))  # shortcut: 4000 chars, raise if packs outgrow it
    return out


def _declined(o, ctx, copied):
    """(valid entries, reasons of the invalid ones) of a {"declined": [{spec_line, why}]} trailer."""
    entries = o["declined"]
    if isinstance(entries, dict):  # a single entry missing its outer list (#111)
        entries = [entries]
    if not isinstance(entries, list):
        return [], ["declined-invalid:bad-entry"]
    good, bad = [], []
    for k, d in enumerate(entries, 1):
        if not (isinstance(d, dict) and _int(d.get("spec_line")) and d["spec_line"] in ctx and isinstance(d.get("why"), str)
                and _ws(d["why"])):
            bad.append("declined-invalid:bad-entry")
        elif len(d["why"]) > 300:
            bad.append("declined-invalid:too-long")
        elif got := copied(d["why"]):
            bad.append("declined-invalid:" + _copy_reason(len(got), {"why@%d" % k: got}))
        else:
            good.append({"spec_line": d["spec_line"], "why": _ws(d["why"])})
    return good, bad


def _answered(o, last):
    """(line ranges, whether any entry is invalid) of an {"answered": {"met": [...], "no_requirement": [...]}} line: an entry is a line
    or a [first, last] pair inside 1 to `last`."""
    said = o["answered"] if isinstance(o["answered"], dict) else {"": None}
    good, bad = [], not set(said) <= {"met", "no_requirement"}
    for k in ("met", "no_requirement"):
        for x in said[k] if isinstance(said.get(k), list) else [None] if k in said else []:
            a, b = x if isinstance(x, list) and len(x) == 2 else (x, x)
            ok = _int(a) and _int(b) and 1 <= a <= b <= last
            good, bad = good + [[a, b]] * ok, bad or not ok
    return good, bad


def diff_sections(run):
    """[(new name, old name, text)] of each file section of change.diff, names as shown."""
    with open(os.path.join(run, "change.diff"), encoding="utf-8", errors="replace", newline="") as fh:
        return [(target.shown(new), target.shown(old), text) for new, old, text in sanitize.sections(fh.read())]


def _diff_names(run):
    """{a name a lane may give: the change's name} of each file in change.diff, as shown; the old name of a rename maps
    to the new one. Empty for a path or repo target, whose change.diff is empty."""
    try:
        pairs = [(new, old) for new, old, _ in diff_sections(run)]
    except FileNotFoundError:
        return {}
    names = {old: new for new, old in pairs}
    names.update((new, new) for new, _ in pairs)
    for k, v in list(names.items()):
        names.setdefault(sanitize.escape_line(k), v)  # a lane may echo a name in this form
    return names


def _same(c):
    """What makes two candidates of one lane the same finding: one id may carry two, which _dedupe folds."""
    return c["id"], c["title"], c["trigger"], c["line"], c.get("spec_line")


def _read_lane(text, lane, run, shard=None):
    kept, areas, invalid, complete, answered, declined, rejected, repaired = {}, [], 0, False, [], [], [], 0  # kept: (id, title, trigger, line) -> candidate
    summary = None
    disp, sent = [], []
    ctx = _spec_lines(run) if lane == "spec" else _inventory(run) if lane == "sota" else None
    spec_lane = lane == "spec"  # CTX-03: a rejected row of this lane keeps no wire line
    prep = _spec_prep(run, ctx) if lane == "spec" else None  # one ledger read and one hidden-name lookup for both guards (review-code-lfya)
    spec_text = _spec_copy(run, prep) if prep else None
    last = max((x.line for x in coverage.scope(run, "spec")), default=0) if prep else 0
    adr = _spec_refs(run, prep) if prep else []
    base = run if shard is None else os.path.join(run, "shards", str(shard))  # conventions/ lives beside the tree
    pl = _plan(run)
    nit_mode = ("only" if pl.get("tier") == "lean" else True) if pl.get("nit") else False  # --nit --lean reports nits only
    parsed = list(_objects(text))  # read once: the paths of every line go into one ls-tree and one cat-file
    roots = [r for r in (target.root_of(target.load_json(run, "target.json")).rstrip(os.sep), os.path.join(base, "tree")) if r]
    unmatched = 0  # inspected entries that name no pinned or changed file
    claims = []  # per inspected entry, the names it may spell: they count only without a transcript
    changed = _diff_names(run)  # a deleted file and the old name of a rename are not pinned
    cited, named = set(), set()
    for _, o, _ in parsed:
        if o is None:
            continue
        p = ctx[o["item"]][0] if lane == "sota" and _int(o.get("item")) and o["item"] in ctx else o.get("path")
        if isinstance(p, str):  # a list or dict path is unhashable: _candidate rejects that one line as bad-type
            cited.add(p)
        for a in o["inspected"] if isinstance(o.get("inspected"), list) else ():
            if lane != "sota":
                named.update(_names(a, roots))
            elif _int(a) and a in ctx:
                named.add(ctx[a][0])
        named.update(_claimed(o))
    pin = _Pinned(run, cited | named | set(adr), cited, adr)
    esc = None
    copied = spec_text(pin, adr, (s for _, o, _ in parsed for s in _leaves(o))) if lane == "spec" else None
    for n, (ln, o, fixed) in enumerate(parsed, 1):
        repaired += fixed
        ok = "repaired" if fixed else None  # the reason of an accepted line that was repaired
        why = _syntax(ln) if o is None else None  # else the check that failed
        if o is not None and "path" not in o and "summary" in o and lane == "defects":  # the one summary per lane: the first valid wins
            if summary is None and _summary(o["summary"]):
                summary = _summary(o["summary"])
                disp.append(_disp(n, None, "accepted", ok))
            else:  # not counted invalid and not a rejected row: a summary holds no finding, so it never flips the verdict
                disp.append(_disp(n, None, "rejected", "bad-summary"))
            continue
        if o is not None and "path" not in o and ("inspected" in o or (lane == "spec" and ("declined" in o or "answered" in o))):
            if "inspected" in o:
                complete = True
                got = o["inspected"] if isinstance(o["inspected"], list) else []
                given, before = len(got), len(areas)
                if lane == "sota":  # item numbers, mapped back to their inventory paths
                    got = [ctx[a][0] for a in got if _int(a) and a in ctx]
                if lane != "sota" and any(isinstance(a, str) and "<" in a and _norm(a) not in pin.files for a in got):
                    if esc is None:  # a lane may echo the escaped name it was shown: map it back to the one file it names
                        by = {}
                        for f, _, _ in pin.every():
                            by.setdefault(target.shown(f), []).append(f)
                        esc = {k: v[0] for k, v in by.items() if len(v) == 1}
                # each form _names yields: a pinned name, else an escaped echo (esc holds pinned files only), the first hit wins
                for a in got:
                    claims.append(_names(a, roots))
                    areas += next(([q] for s in _names(a, roots) for q in [_norm(s) if _norm(s) in pin.files else (esc or {}).get(s) or changed.get(target.shown(_norm(s) or ""))] if q), [])
                unmatched += given - (len(areas) - before)
            row = ("accepted", ok)
            if "answered" in o and lane == "spec":
                good, bad = _answered(o, last)
                answered += good
                if bad:
                    invalid += 1
                    rejected.append(("answered-invalid", ln, n, spec_lane))
                    row = ("downgraded" if good else "rejected", "answered-invalid")
            if "declined" in o and lane == "spec":
                good, bad = _declined(o, ctx, copied)
                declined, invalid = declined + good, invalid + len(bad)
                rejected += [(b, ln, n, spec_lane) for b in bad]  # one row per invalid entry
                if bad:
                    row = ("downgraded" if good else "rejected", bad[0])
            disp.append(_disp(n, None, *row))
            continue
        if lane == "sota" and o is not None:  # the inventory, never the lane, picks the path and line
            o = dict(o, path=ctx[o["item"]][0], line=ctx[o["item"]][1]) if _int(o.get("item")) and o["item"] in ctx else None
        if lane == "defects" and summary is None and o is not None and "path" in o and not (fixed and _hostile(pin, o["path"])):
            summary = _summary(o.get("summary")) or None  # a summary glued to the first finding (live form B): kept whether the finding is accepted or not, no row of its own
        if fixed and o is not None and _hostile(pin, o.get("path")):  # dc5
            o = {k: v for k, v in o.items() if k not in CANDIDATE_OPTIONAL}
        c, check = _candidate(o, pin, lane, base, ctx, nit_mode) if o is not None else (None, "sota-invalid")
        hits = {k: copied(c[k], [(c["path"], _quote_rows(c["rows"], c["quote"]))]) for k in ("title", "trigger", "fix")} if c is not None and copied else {}
        if any(hits.values()):  # CTX-03: the count of the worst field and every field's positions, never its text
            c, check = None, _copy_reason(max(map(len, hits.values())), hits)
        same = c and _same(c)
        if c:
            # a lost line may hold the quote as sent, as stored, or as visible (without the marker of a removed span)
            seen_as = _fid(c["axis"], c["path"], c["category"], _HIDDEN_MARK.sub("", c["quote"]), c["severity"])
            sent.append(({_lost_id(ln, lane) or c["id"], c["id"], seen_as}, c["title"], c["trigger"]))
        if c is None or same in kept:
            if c is None:
                invalid += 1
                rejected.append((why or check, ln, n, spec_lane or check == "line-removed-as-hidden" or bool(o) and _holds_hidden(pin, o)))
                disp.append(_disp(n, _lost_id(ln, lane), "rejected", why or check))
            else:  # a duplicate loses nothing: no rejected row, so it is not counted invalid
                disp.append(_disp(n, c["id"], "rejected", "duplicate"))
        else:
            del c["rows"]  # the quote check's text is not stored
            if any(_norm(name) in pin.files for name in _claimed(c)):
                c["downgraded"] = "claims-missing"  # the pinned tree has what the finding calls missing: no verifier call
            disp.append(_disp(n, c["id"], "downgraded" if "downgraded" in c else "accepted", c.get("downgraded", ok)))
            kept[same] = dict(c, shard=shard) if shard is not None else c
    return {"candidates": sorted(kept.values(), key=lambda c: c["id"]), "inspected": areas, "complete": complete,
            **({"summary": summary} if summary else {}), "answered": answered, "declined": declined, "dropped": {"invalid": invalid}, "rejected": rejected,
            "repaired": repaired, "dispositions": disp, "unmatched": unmatched, "claims": claims, "sent": sent}


def _reject(run, name, rows):
    """<run>/rejected/<name>.txt holds one `reason line` row per rejected wire line, replaced whole by a re-ingest of
    the same lane or batch and removed when none is left. Rows are (reason, line, n, red): n is the line's position among
    the reply's wire lines (`dispositions[].index`, prose not counted). A red row (the spec axis: a line that may hold
    spec text, CTX-03; a line that quotes text removed as hidden, gh#118) keeps `index <n>` in place of the line, as does
    every row of a wire line that has a red row."""
    d, path = os.path.join(run, "rejected"), os.path.join(run, "rejected", name + ".txt")
    if rows:
        os.makedirs(d, mode=0o700, exist_ok=True)
        hot = {n for _, _, n, red in rows if red}
        _put(path, "".join("%s %s\n" % (why if why.startswith("invalid-json") or why == "retired-object-form" else "failed-validation:" + why,
                                        "index %d" % n if n in hot else ln) for why, ln, n, _ in rows))
    elif os.path.exists(path):
        os.remove(path)


def ingest(run, text, lane="defects", shard=None, agent=None, part=None):
    """Ingest the reply of one lane call under the run lock; the status dict. Without `text` the reply is the agent's capture; with both,
    `agent` only names the transcript that proves what was read. With neither, the call ended without a reply."""
    with _locked(run):
        key = coverage.key(lane, shard, part)
        if agent is not None:
            _bind(run, agent, key)
            if text is None:
                text = _take(run, agent, _planned(run).get(_base(key), {}).get("agent"), True)
            elif not any(True for _ in _wires(text)):  # words of an agent that stopped early are no reply
                raise _refuse("empty-capture")
        out = _ingest(run, text, lane, shard, part, agent)
        if agent is not None:
            _consume(run, agent, key)
        return out


def _bind(run, agent, key, record=False):
    """<run>/agents.json maps an agent id to the one call it served (a captures file knows only the id): another call
    key refuses agent-reused, the same key again is a retry. `record` stores the binding after a success."""
    try:
        bound = target.load_json(run, "agents.json")
    except target.Refuse as r:  # only a missing file starts empty: a corrupt one would reset every binding
        if r.reason != "no-agents":
            raise
        bound = {}
    if record:
        _put(os.path.join(run, "agents.json"), json.dumps(dict(bound, **{agent: key}), sort_keys=True))
    elif bound.get(agent, key) != key:
        raise target.Refuse("agent-reused", "this agent id already served another call of the run")


def _capped(fh):
    """The bytes of a reply stream, read no further than REPLY_MAX + 1: one over the cap refuses reply-too-large."""
    data = fh.read(REPLY_MAX + 1)
    if len(data) > REPLY_MAX:
        raise _refuse("reply-too-large")
    return data


def _take(run, agent, want, needs_inspected):
    """The reply the capture hook stored for `agent` (handback before stop), when it came from agent type `want` and
    holds what the step needs: an `inspected` line for a lane (`needs_inspected` true), else any wire line. Else
    empty-capture (a handback without it) or capture-incomplete (a stop capture without it: the handback is not captured
    yet), so closing words alone never stand in for a reply."""
    target.load_json(run, "target.json")
    for kind, caps in ((k, c) for k in capture.KINDS for c in _capture_dirs(run)):
        try:
            with open(capture.path(agent, kind, caps), "rb") as fh:
                got = json.loads(_capped(fh).decode("utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(got, dict) and isinstance(got.get("message"), str):
            if got.get("agent_type") != want:
                raise _refuse("agent-mismatch")
            if not any(o is not None and "inspected" in o and "path" not in o if needs_inspected else True for _, o, _ in _objects(got["message"])):
                raise _refuse("capture-incomplete" if kind == "stop" else "empty-capture")  # a stop capture holds the closing words only
            return got["message"].encode("utf-8", "replace").decode("utf-8")  # a lone surrogate cannot be stored
    raise _refuse("no-capture")


def _consume(run, agent, key):
    """After a successful --agent call: bind the agent id to its call and drop the capture."""
    _bind(run, agent, key, True)
    _drop(run, agent)


def _capture_dirs(run):
    """Where a capture of this run may be: the hook's directory, then the run's own state directory, where the hook of a
    plugin version before review-code-27u8 kept it (target._prune ages that one out). A no-capture refusal reports this list."""
    return capture.captures_dir(), os.path.join(os.path.dirname(os.path.abspath(run)), "captures")


def _drop(run, agent):
    """Remove every capture file of `agent`; a removal that fails (a sandboxed Bash) is left to capture.prune."""
    for kind in capture.KINDS:
        for caps in _capture_dirs(run):
            with contextlib.suppress(OSError):
                os.remove(capture.path(agent, kind, caps))


def _left(rows, own, asked=()):
    """The open row numbers of a lane whose stored calls are `own`: what none of them covers, and each text block of `asked` (Spec lane)
    that got no answer: a finding, a declined entry or an `answered` range, from a call that covered the line it names."""
    left, told = set(coverage.numbers(coverage.uncovered(rows, [r for v in own for r in v["read"] + v["claimed"]]))), set()
    for v in own if asked else ():
        told |= ({x["spec_line"] for x in v["candidates"] + v["declined"]} | set(coverage.numbers(v["answered"]))) & {
            rows[i - 1].line for i in coverage.numbers(v["read"] + v["claimed"])}
    silent = {n for a, b in asked if told.isdisjoint(range(a, b + 1)) for n in range(a, b + 1)}
    return left | {i for i, r in enumerate(rows, 1) if r.line in silent}


def _seen(run, key, given, agent, new, rows):
    """(proof, rows read, rows claimed) of one reply, whose call was given the row ranges `given`. Without a transcript the names in
    `inspected` count, for the rows of this call; the Spec lane has no such list."""
    kind = _planned(run).get(_base(key), {}).get("agent")
    got = coverage.returned(run, key, agent, kind, rows, given if coverage.parse(key).part is not None else None) if agent else None
    if got is not None:
        return True, got, []
    if coverage.parse(key).lane == "spec":
        return False, [], given if new["dispositions"] else []
    names = {r.name for r in rows}
    have = {target.shown(a) for a in new["inspected"]} | {
        n for forms in new["claims"] for n in [next((x for f in forms for x in (f, target.shown(_norm(f) or "")) if x in names), None)] if n}
    return False, [], coverage.ranges_of(i for i in coverage.numbers(given) if rows[i - 1].name in have)


def _next_parts(rows, left, lanes, parts, base):
    """{key: part} of the next wave of continuations: the open rows, cut once every call that holds one is stored. A wave that
    covered nothing new moves its lane to the next size, for good, or at the last size marks the next wave `stalled`. Then one piece
    probes that size: an agent that cannot read costs one start per size, not one per piece. One call per row is for the last few rows:
    while the open rows need more than one piece of the size before, that size is tried again. While a row is open, a call follows."""
    mine = {k: p for k, p in parts.items() if _base(k) == base}
    if not left or base not in lanes or any(k not in lanes and left & set(coverage.numbers(p["ranges"])) for k, p in mine.items()):
        return {}
    wave = max([p["wave"] for p in mine.values()], default=0)
    last = {k: p for k, p in mine.items() if p["wave"] == wave} or {base: {"size": 0}}
    done = [lanes[k]["barren"] for k in last if k in lanes]  # empty when a retry of an older call read what a probe was for
    barren = bool(done) and all(done)
    size = max(p["size"] for p in last.values()) + barren
    stalled = size == len(coverage.SIZES)
    if not barren and size == len(coverage.SIZES) - 1 and len(coverage.cut(rows, coverage.ranges_of(left), coverage.SIZES[size - 1])) > 1:
        size -= 1  # calls that failed for another reason, such as a rate limit, must not end in a call for each row
    pieces = coverage.cut(rows, coverage.ranges_of(left), coverage.SIZES[size - stalled])
    return {"%s+%d" % (base, len(mine) + n): {"ranges": x, "size": size - stalled, "wave": wave + 1, "stalled": stalled}
            for n, x in enumerate(pieces[:1] if barren else pieces, 1)}


def _no_reply():
    """What a call that ended without a reply stores."""
    return {"candidates": [], "inspected": [], "complete": False, "answered": [], "declined": [], "dropped": {"invalid": 0}, "rejected": [], "repaired": 0,
            "dispositions": [], "unmatched": 0, "claims": [], "sent": []}


def _ingest(run, text, lane, shard, part=None, agent=None):
    target.load_json(run, "target.json")
    _counts(run)  # refuse a corrupt counters.json before anything is replaced
    if os.path.exists(_replies(run)) or os.path.exists(os.path.join(run, "verdicts.json")):  # it would drop the verdicts
        raise target.Refuse("late-reply", "verification already started: run `status` and go on from it")
    planned = _planned(run)
    if coverage.key(lane, shard) not in planned and (shard is not None or planned):  # without a plan the gate refuses the report
        raise target.Refuse("bad-shard", "--lane and --shard name no call of plan.json")
    nonce = secrets.token_hex(8)
    cand = target.load_json(run, "candidates.json") if os.path.exists(os.path.join(run, "candidates.json")) else {}
    lanes, parts, cover, state = (x if isinstance(x, dict) else {} for x in map(cand.get, ("lanes", "parts", "coverage", "lane_state")))
    _known(lanes)
    base, key = coverage.key(lane, shard), coverage.key(lane, shard, part)
    if part is not None and key not in parts:
        raise target.Refuse("bad-part", "--part is not a part of a lane_calls entry of this lane")
    prior = lanes.get(key)
    if text is None and prior:  # a retry that brought nothing takes nothing away
        _counts(run, key)
        return {"status": "ok", "lanes": state}
    new = _read_lane(text, lane, run, shard) if text is not None else _no_reply()
    rows = coverage.scope(run, base)
    given = parts[key]["ranges"] if part is not None else [[1, len(rows)]] if rows else []
    proof, read, claimed = _seen(run, key, given, agent, new, rows)
    new.update(proof=proof, read=read, claimed=claimed)
    rejected, repaired, disp, unmatched, _, sent = (new.pop(k) for k in ("rejected", "repaired", "dispositions", "unmatched", "claims", "sent"))  # unmatched: a count only, an entry's text may hold spec text or a hidden character
    lost = [ln for why, ln, _, _ in rejected if why not in nit.REFUSED]  # the rejected file and the disposition keep a refused nit
    ids, full = _lost_ids(lost, lane, sent), new["complete"]
    found = _recovered(_counts(run)["lost_ids"].get(key, ()), sent, prior["candidates"] if prior else ())  # of this reply alone: a try recovers only what it carries
    if prior:  # a try adds to the earlier ones of its call; a repeat stays as first sent
        new = dict(prior, **new)
        new.update({k: prior[k] or new[k] for k in ("proof", "complete")}, candidates=sorted(
            {_same(c): c for c in new["candidates"] + prior["candidates"]}.values(), key=lambda c: c["id"]))
        new.update((k, prior[k] + [x for x in new[k] if x not in prior[k]]) for k in ("inspected", "declined"))
        new.update((k, coverage.ranges_of(coverage.numbers(prior[k] + new[k]))) for k in ("read", "claimed", "answered"))
    lanes[key] = new
    own = {n: v for n, v in lanes.items() if _base(n) == base}
    asked = coverage.blocks(run) if lane == "spec" else ()
    left = _left(rows, list(own.values()), asked)
    new["barren"] = _left(rows, [v for n, v in own.items() if n != key], asked) <= left
    more = _next_parts(rows, left, lanes, parts, base)
    parts.update(more)
    open_ = coverage.ranges_of(left)
    cover[base] = {"open": open_, "spans": coverage.spans(rows, open_), "proof": any(v["proof"] for v in own.values())
                   and not coverage.uncovered(rows, [r for v in own.values() for r in v["read"]])}
    state[base] = "complete" if not left and any(v["proof"] or v["complete"] or v["claimed"] for v in own.values()) else "incomplete"
    tj = target.load_json(run, "target.json")
    every = [c for n in sorted(lanes) for c in lanes[n]["candidates"]]
    whole, added = _added_lines(run)
    dooms = lambda c: _doomed(c, whole, added)  # noqa: E731
    cands, merged = _dedupe([c for c in every if "downgraded" not in c], dooms)  # a claims-missing one never absorbs a real one
    real = {x["id"] for x in cands}
    down, n = _dedupe([c for c in every if "downgraded" in c and c["id"] not in real], dooms)
    merged += n
    cands = sorted(cands + down, key=lambda c: c["id"])
    doomed = {c["id"] for c in cands if dooms(c)}
    queue = _queue(cands, doomed)
    dropped = {"invalid": sum(v["dropped"]["invalid"] for v in lanes.values())}
    packs = _packs(run)
    refs = {sh: _refs(run, sh) for sh in {c.get("shard") for c in queue}}
    diff, root = ledger.difference_path(tj), target.root_of(tj)
    plan = _plan(run)
    texts = [_handoff(c, run, nonce, packs, refs, diff, _strict(plan), root) for c in queue]
    # a lone surrogate (JSON \udcff in a path or text, or a non-UTF-8 run path) cannot be written; refuse before the run changes
    # every stored candidate (a downgraded one included) and every lane's inspected paths: candidates.json would escape them into render
    target.require_utf8(texts + [json.dumps([every, [v["inspected"] for v in lanes.values()]], ensure_ascii=False)],
                        "non-utf8-name", "a finding path or text is not valid UTF-8")
    for stale in ("handoff", "repro", "replies"):
        shutil.rmtree(os.path.join(run, stale), ignore_errors=True)
    for n in _rejected(run)[1]:  # their replies are gone (4gj)
        os.remove(os.path.join(run, "rejected", ("serial" if n == "serial" else "batch-" + n) + ".txt"))
    if os.path.exists(os.path.join(run, "verdicts.json")):
        os.remove(os.path.join(run, "verdicts.json"))
    hand = os.path.join(run, "handoff")
    os.makedirs(hand, mode=0o700, exist_ok=True)
    for c, t in zip(queue, texts):
        target.write_private(os.path.join(hand, c["id"] + ".md"), t)
    os.makedirs(os.path.join(run, "parts"), mode=0o700, exist_ok=True)
    for k, x in more.items():
        target.write_private(_part_file(run, k), coverage.render(rows, x["ranges"]))
    _reject(run, key, rejected)
    _counts(run, key, len(ids), {key: repaired}, lambda n: n == key or n == "serial" or n.startswith("batch-"), ids, found, full)
    short = _short(run, {"lane_state": state})
    _put(os.path.join(run, "candidates.json"), json.dumps(
        {"candidates": cands, "dropped": dropped, "inspected": [a for n in sorted(lanes) for a in lanes[n]["inspected"]],
         "lanes": lanes, "parts": parts, "coverage": cover, "lane_state": state, "merged": merged, "doomed_ids": sorted(doomed),
         "verify_calls": [] if short else _batches(queue, hand, plan)}, sort_keys=True, indent=2))
    return {"status": "ok", "ids": [c["id"] for c in queue if c["axis"] != "spec"],
            "spec_ids": [c["id"] for c in queue if c["axis"] == "spec"], "dropped": dropped, "handoff": hand,
            "lanes": state, "merged": merged, "repaired": repaired, "dispositions": disp,
            "lane_dropped": lanes[key]["dropped"], "inspected_unmatched": unmatched,
            "rejected": [{"lane": key, "index": i, "check": why} for i, (why, *_) in enumerate(rejected, 1)]}


def verdicts(run, text, batch=None, agent=None):
    """Store one verifier batch's reply (stdin text, or the agent's capture) under the run lock."""
    with _locked(run):
        return _verdicts(run, text, batch, agent)


def _replies(run):
    return os.path.join(run, "replies", "verify")


def _one(parsed, allowed, cand_ids, pin, spec, copied, got, paths):
    """Fold one stored reply (its _objects rows) into got (first verdict per id wins); returns (count of ids outside
    `allowed`, rejected rows, repaired line count, disposition rows).
    allowed None is a serial reply (any queued id); a set is a batch, whose refuted needs a cite that validates against
    the pinned tree `pin` in any file (the code elsewhere may already cover the claim) and that no other refuted id of the
    reply uses (review-code-8dt). A refuted that cannot stand is stored `unverifiable` with `downgraded` naming why."""
    foreign, mine, bad, fixed, disp, at = 0, [], [], 0, [], {}  # at: id -> index of its row in disp
    reach = cand_ids if allowed is None else allowed

    def _spec_line(o):  # CTX-03: may the rejected line hold spec text? A line naming no queued id counts when the reply reaches a spec id
        i = o and o.get("id")
        return bool(spec) and (i in spec if isinstance(i, str) and i in cand_ids else bool(spec & reach))

    for n, (ln, o, fix) in enumerate(parsed, 1):
        fixed += fix
        if o is not None and set(o) == {"redacted"}:  # a stored marker of a line that held spec text: it judges as it did
            why = o["redacted"] if isinstance(o["redacted"], str) and _MARKED.fullmatch(o["redacted"]) else "bad-type"
            if why in _KEPT:  # these lines were never rejected rows: a disposition only
                foreign += why == "other-batch"
            else:
                bad.append((why, ln, n, True))
            disp.append(_disp(n, None, "rejected", why))
            continue
        raw, o = o, o and {k: o.get(k) for k in VERDICT_KEYS}  # raw: a line is stored as sent, so every string of it is checked
        if o is None or not isinstance(o.get("id"), str) or o.get("verdict") not in VERDICTS:
            why = _syntax(ln) if o is None else "bad-type"
            ev = o.get("evidence") if o else None
            bad.append((why, ln, n, _spec_line(o) or any(isinstance(e, dict) and _holds_hidden(pin, e) for e in (ev if isinstance(ev, list) else []))))
            disp.append(_disp(n, _did(o and o.get("id")), "rejected", why))
            continue
        if allowed is not None and o["id"] not in allowed:
            foreign += 1
            disp.append(_disp(n, _did(o["id"]), "rejected", "other-batch"))
            continue
        if o["id"] not in cand_ids or o["id"] in got:
            disp.append(_disp(n, _did(o["id"]), "rejected", "unknown-id" if o["id"] not in cand_ids else "duplicate"))
            continue
        ev = o.get("evidence")
        ev = [dict(e, quote=_esc(e["quote"])) if isinstance(e, dict) and "quote" in e else e for e in ev] if isinstance(ev, list) else ev
        rows = {id(e): _cited(pin, e.get("path"), e.get("line"), e.get("line"), e.get("quote"))
                for e in (ev if isinstance(ev, list) else []) if isinstance(e, dict)}
        reason, hidden = o.get("reason"), False
        for e in ev if isinstance(ev, list) else []:
            if isinstance(e, dict) and rows[id(e)] is None:
                shown, why = _unhide(pin, e.get("path"), e.get("line"), e.get("line"), e.get("quote"),
                                     reason if isinstance(reason, str) else "") or (None, None)
                hidden = hidden or why is not None
                if shown is not None:
                    e["quote"], rows[id(e)] = shown, _cited(pin, e["path"], e["line"], e["line"], shown)
        cites = [e for e in (ev if isinstance(ev, list) else []) if isinstance(e, dict) and rows[id(e)] is not None]
        if hidden:  # the reason explains a cite of hidden text, and the report prints it
            reason = "line-removed-as-hidden"
        pairs = [(e["path"], rows[id(e)]) for e in cites]  # every validated cite exempts its own quote, dropped below or not (review-code-j959)
        # dc5: a repaired line carries no cite out of its candidate's file, nor out of a cite file holding a verdict-key token
        kept = [] if fix and _hostile(pin, paths[o["id"]], _VTOKEN) else [e for e in cites if not (fix and _hostile(pin, e["path"], _VTOKEN))]
        dropped, cites = len(cites) - len(kept), kept  # out of a file holding a token of a key a verdict line carries
        rev = raw.get("evidence")  # a validated cite is no copy by its path (review-code-rae6), and its quote is read escaped, as the rows hold it (review-code-6u3h)
        ok_ev = [isinstance(r, dict) and rows.get(id(e)) is not None and isinstance(r.get("path"), str) for r, e in zip(rev, ev)] if isinstance(rev, list) else []
        body = dict(raw, evidence=[{k: v for k, v in r.items() if k not in ("path", "quote")} if ok else r
                                   for r, ok in zip(rev, ok_ev)]) if ok_ev else raw
        dup, hits = 0, {}
        if o["id"] in spec:
            found = [(k if k in _FIELDS else "other", copied(x, pairs)) for k, v in body.items() for x in _leaves({k: v}, True)]
            found += [("evidence", copied(e["quote"], pairs, True)) for e, ok in zip(ev, ok_ev) if ok]
            for field, words in found:
                if words:
                    dup += len(words)
                    hits.setdefault(field, set()).update(words)
        if dup:  # CTX-03: the line is dropped; the count and positions of its words in a copied run, never the text
            why = _copy_reason(dup, hits)
            bad.append((why, ln, n, True))
            disp.append(_disp(n, o["id"], "rejected", why))
            continue
        kind, down = o["verdict"], None  # a downgrade is a verdict that cannot stand as sent, and says why
        if kind == "refuted":
            if fix:  # a repaired line never refutes: text read from a quote must not drop a finding
                kind, down = "unverifiable", "repaired"
            elif allowed is not None and not cites:
                kind, down = "unverifiable", "line-removed-as-hidden" if hidden else "quote-from-checkout" if any(isinstance(e, dict) and _from_checkout(
                    pin, e.get("path"), e.get("quote")) for e in (ev if isinstance(ev, list) else [])) else "no-cite"
        elif dropped:  # a confirmed or unverifiable verdict keeps its kind; the reason shows why cites are missing
            down = "cites-dropped-wire-token"
        got[o["id"]] = dict({"verdict": kind, "reason": reason if isinstance(reason, str) else "",
                             "cites": [{k: e[k] for k in CITE_KEYS} for e in cites]},
                             **({"downgraded": down} if down else {}), **({"cites_dropped": dropped} if dropped else {}))
        mine.append(o["id"])
        at[o["id"]] = len(disp)
        disp.append(_disp(n, o["id"], "downgraded" if down else "accepted", down or ("repaired" if fix else None)))
    key = lambda e: (os.path.normpath(e["path"]), e["line"], _ws(e["quote"]))  # noqa: E731
    used = [k for i in mine if allowed is not None and got[i]["verdict"] == "refuted" for k in {key(e) for e in got[i]["cites"]}]  # a cite counts once per finding
    for i in mine:
        if got[i]["verdict"] == "refuted" and any(used.count(key(e)) > 1 for e in got[i]["cites"]):
            got[i].update(verdict="unverifiable", downgraded="shared-cite")  # one cite cannot refute two findings
            disp[at[i]] = _disp(disp[at[i]]["index"], i, "downgraded", "shared-cite")
    return foreign, bad, fixed, disp


def _stored(text, marks):
    """The reply as kept in replies/verify (CTX-03): each wire line at a position of `marks` (position -> reason) becomes a
    marker wire line that judges again as the same rejection, so the positions after it hold. Prose is dropped: no check
    judges it and replay ignores it."""
    return "\n".join(json.dumps([["redacted", marks[n]]]) if n in marks else ln
                     for n, ln in enumerate(_wires(text.replace("\r\n", "\n").replace("\r", "\n")), 1))


def _verdicts(run, text, batch, agent=None):
    """verdicts() without the lock."""
    cand = target.load_json(run, "candidates.json")
    _gate(run, cand)
    _counts(run)
    ids = {c["id"] for c in cand["candidates"] if c["category"] != "sota"}
    queued = {c["id"] for c in _queue(cand["candidates"], cand.get("doomed_ids", ()))}  # what status owes
    paths = {c["id"]: c["path"] for c in cand["candidates"]}
    spec = {c["id"] for c in cand["candidates"] if c["axis"] == "spec"}
    prep = _spec_prep(run, _spec_lines(run)) if spec else None  # before any write below, marks.json included; one lookup for both guards
    spec_text = _spec_copy(run, prep) if prep else None
    adr = _spec_refs(run, prep) if prep else []
    calls = {c["batch"]: set(c["ids"]) for c in cand.get("verify_calls", []) if isinstance(c, dict)}
    if batch is None and calls and _plan(run).get("mode") == "parallel":  # it would replace every stored batch (review-code-3k5)
        raise target.Refuse("batch-required", "plan mode is parallel: pass --batch for each verify call")
    if batch is not None and batch not in calls:
        raise target.Refuse("bad-batch", "--batch is not a batch of candidates.json verify_calls")
    if agent is not None:
        if batch is None:
            raise target.Refuse("batch-required", "--agent needs --batch")
        _bind(run, agent, "batch-%d" % batch)
        text = _take(run, agent, next(c.get("agent") for c in cand["verify_calls"] if isinstance(c, dict) and c.get("batch") == batch), False)
        objs = [o for _, o, _ in _objects(text) if o is not None]  # a line that does not parse is rejected below, by name
        if objs and not any(isinstance(o.get("id"), str) and o["id"] in calls[batch] for o in objs):  # another batch's reply
            raise _refuse("agent-mismatch")
    store = _replies(run)
    new = "serial.txt" if batch is None else "%d.txt" % batch
    # the single-call path: this reply replaces every stored one, as it always replaced verdicts.json
    names = [new] + ([] if batch is None or not os.path.isdir(store) else
                     [n for n in os.listdir(store) if re.fullmatch(r"serial\.txt|[1-9][0-9]*\.txt", n) and n != new])
    got, foreign, repaired, fixes, lost, disp, rej = {}, 0, 0, {}, 0, [], []
    replies = []
    for n in sorted(names, key=lambda n: (n != "serial.txt", int(n[:-4]) if n[0].isdigit() else 0)):
        k = int(n[:-4]) if n[0].isdigit() else None
        if k is None or k in calls:
            if n == new:  # the reply as reading its stored copy back gives it (universal newlines)
                body = text.replace("\r\n", "\n").replace("\r", "\n")
            else:
                with open(os.path.join(store, n), encoding="utf-8") as fh:
                    body = fh.read()
            replies.append((k, [(ln, dict(o, evidence=[o["evidence"]]) if o and isinstance(o.get("evidence"), dict) else o, fix)  # a single cite missing its outer list
                                for ln, o, fix in _objects(body, [INGEST_STEPS])]))  # each stored batch has its own repair budget
    # every stored batch is judged again, so all their cites share one ls-tree and one cat-file; the pin and the record
    # reads run before the store is touched, so their refusals (pin-pruned, bad-ref, record-unreadable) write nothing
    cited = set(paths.values()) | {e.get("path") for _, parsed in replies for _, o, _ in parsed
                                   if o and isinstance(o.get("evidence"), list) for e in o["evidence"]
                                   if isinstance(e, dict) and isinstance(e.get("path"), str)}
    pin = _Pinned(run, cited | set(adr), cited, adr)
    copied = spec_text(pin, adr, (s for _, parsed in replies for _, o, _ in parsed for s in _leaves(o, True))) if spec else None
    if batch is None:
        shutil.rmtree(os.path.dirname(store), ignore_errors=True)
        for n in _rejected(run)[1]:
            if n != "serial":
                os.remove(os.path.join(run, "rejected", "batch-" + n + ".txt"))
    judged = [(k, _one(parsed, None if k is None else calls[k], ids, pin, spec, copied, got, paths)) for k, parsed in replies]
    marks = {n: why for k, (_, bad, _, _) in judged if k == batch for why, _, n, red in bad if red}  # judged first: the store keeps no spec text
    marks.update({d["index"]: d["reason"] for k, (_, _, _, rows) in judged if k == batch for d in rows if d["reason"] in _KEPT})
    reach = ids if batch is None else calls[batch]
    os.makedirs(store, mode=0o700, exist_ok=True)
    _put(os.path.join(store, new), _stored(text, marks) if spec & reach else text)
    for k, (f, bad, fixed, rows) in judged:
        if k == batch:
            disp, rej = rows, [{"batch": batch if k else "serial", "index": i, "check": why} for i, (why, *_) in enumerate(bad, 1)]
        _reject(run, "serial" if k is None else "batch-%d" % k, bad)
        fixes["serial" if k is None else "batch-%d" % k] = fixed
        lost += len(bad) if k == batch else 0
        foreign, repaired = foreign + (f if k == batch else 0), repaired + (fixed if k == batch else 0)
    _put(os.path.join(run, "verdicts.json"), json.dumps(got, sort_keys=True, indent=2))
    _counts(run, "serial" if batch is None else "batch-%d" % batch, lost, fixes, lambda n: n == "serial" or n.startswith("batch-"))
    if agent is not None:
        _consume(run, agent, "batch-%d" % batch)
    conf = sorted(i for i, v in got.items() if v["verdict"] == "confirmed" and v["cites"])
    ref = sorted(i for i, v in got.items() if v["verdict"] == "refuted")
    # confirmed, refuted, unverifiable and base_ids describe every stored batch (verdicts.json is cumulative); batch_ids names the ids of
    # this call, no_verdict the queued ids with no stored verdict (not yet ingested, or their line was rejected)
    out = {"status": "ok", "confirmed": conf, "refuted": ref, "base_ids": _base_ids(cand, got), "unverifiable": sorted(set(got) - set(conf) - set(ref)),
           "cumulative": ["confirmed", "refuted", "unverifiable", "base_ids"],
           "no_verdict": sorted(queued - set(got)), "batch_ids": sorted(queued if batch is None else calls[batch]),
           "repaired": repaired, "dispositions": disp, "rejected": rej}
    return out if batch is None else dict(out, foreign=foreign)


def discard(run):
    """Drop every lane result, so a serial re-plan never renders lanes from the parallel attempt (SKILL step 7)."""
    target.load_json(run, "target.json")
    with _locked(run):
        return _discard(run)


def _discard(run):
    """Remove the derived files of a run so a re-plan starts clean; captures are left alone."""
    for d in ("handoff", "repro", "replies", "rejected", "parts"):
        shutil.rmtree(os.path.join(run, d), ignore_errors=True)
    for f in ("candidates.json", "verdicts.json", "counters.json", "agents.json", "report.txt", "report.json", "report.sarif"):
        if os.path.exists(os.path.join(run, f)):
            os.remove(os.path.join(run, f))
    return {"status": "ok"}


def _says_base(c):
    """A `test` finding that claims the change's own test passes on the merge base; a test gap has no such claim."""
    return c["category"] == "test" and c["trigger"].lower().startswith(BASE_PREFIX)


def _base_claim(c, ver):
    """A merge-base claim that reading did not settle: only `repro.py --base` shows it."""
    v = ver.get(c["id"], {})
    return _says_base(c) and v.get("verdict") == "unverifiable" and bool(v.get("cites"))


def _base_ids(cand, ver):
    return [c["id"] for c in cand["candidates"] if _base_claim(c, ver)]


def _cap(cls, category):
    """Strongest severity the evidence class allows (VERI-03)."""
    if cls in ("reproduced", "traced"):
        return "blocking" if category in BLOCKING else "required"
    if cls == "inferred":
        return "required" if category == "accessibility" else "suggestion"
    return "noted"


def _repro(run, fid, modes=None):
    """The repro outcome of a finding; with `modes`, only a record that repro.py wrote in one of them (older records have none: None)."""
    try:
        rec = target.load_json(run, os.path.join("repro", fid + ".json"))
    except target.Refuse:  # missing, unreadable or not an object
        return None
    return rec.get("outcome") if modes is None or rec.get("mode") in modes else None


NOT_RUN_ITEM = r"(?:defects|standards|spec|sota)(?:@[0-9]+)?|repro|serial"


# plan.py skips that mean there was nothing to run on (no spec given, no dependency to check), not a lane that failed to run
NOT_A_FAILURE_SKIPS = ("no spec", "no dependency or import names in the change")


def _not_run(run, led, skipped, lanes, serial, findings):
    """What this run did not do, from data it already has, in a closed vocabulary (a pack name or free text never passes):
    plan skipped[] `what`s, lanes not complete, serial mode, and repro when trust is not own or a finding has no repro
    outcome while the ledger lists tests or config (the case step 9 could have run)."""
    out = {s.get("what") for s in skipped if isinstance(s.get("what"), str) and s.get("why") not in NOT_A_FAILURE_SKIPS} | {n for n, v in lanes.items() if v != "complete"}
    out = {n for n in out if re.fullmatch(NOT_RUN_ITEM, n)} | ({"serial"} if serial else set())
    if ledger.stored_trust(led) != "own" or (not serial and (led.get("tests") or led.get("config"))
                                               and any(_repro(run, i["id"]) is None for i in findings)):
        out.add("repro")
    return sorted(out)


def build(run):
    with _locked(run):
        return _build(run)


def _dropped_row(c, reason):
    """A finding the report leaves out, as listed with those it absorbed: no verdict, SARIF or fix reads it; post.py lists none and uses the IDs, so that an earlier finding is `unknown`, not `fixed`."""
    return dict({"id": c["id"], "path": c["path"], "line": c["line"], "title": c["title"], "severity": c["severity"], "reason": reason},
                **({"merged_from": c["merged_from"]} if c.get("merged_from") else {}))


def _refuted_row(c, ver, plan):
    """The _dropped_row of a finding that its verdict refutes, else None. --strict keeps such a finding as a question (gh#82); SOTA has no verifier."""
    v = ver.get(c["id"], {})
    return _dropped_row(c, "refuted: " + v["reason"]) if v.get("verdict") == "refuted" and c["category"] != "sota" and not _strict(plan) else None


def _build(run):
    tj, led, cand = (target.load_json(run, n) for n in ("target.json", "ledger.json", "candidates.json"))
    _gate(run, cand)
    try:
        ver = target.load_json(run, "verdicts.json")
    except target.Refuse as r:
        if r.reason != "no-verdicts":
            raise
        ver = {}
    whole, added = _added_lines(run)
    plan = _plan(run)
    serial = plan.get("mode") == "serial"
    strict = _strict(plan)
    items, listed, dropped = [], [], dict(cand["dropped"], refuted=0, do_not_flag=0)
    for c in cand["candidates"]:
        v = {} if c["category"] == "sota" else ver.get(c["id"], {})
        cites, kind = v.get("cites", []), v.get("verdict")
        row = _refuted_row(c, ver, plan)
        if row:
            dropped["refuted"] += 1
            listed.append(row)
            continue
        lifted = False
        if c["category"] == "sota":
            cls, reason = "inferred", "web-sourced"
        elif kind == "confirmed" and cites and serial:  # a self-score is not independent verification (VERI-03)
            cls, reason = "inferred", "self-scored"
        elif kind == "confirmed" and cites:
            cls, reason = ("reproduced" if _repro(run, c["id"], ("run", None)) == "reproduced" else "traced"), v["reason"]
        elif not serial and _base_claim(c, ver) and _repro(run, c["id"], ("base",)) == "reproduced":
            cls, reason = "reproduced", v["reason"]  # "passes on the merge base" is observed by repro.py --base, not by reading
        elif strict and kind == "unverifiable" and cites and v["reason"].startswith(STRICT_PREFIX):
            cls, reason, lifted = STRICT_CLASS, v["reason"], True  # the verifier re-derived the trigger by reading: a finding, capped like a traced finding of its category
        else:
            cls = "inferred" if cites else "speculative"
            reason = "refuted: " + v["reason"] if kind == "refuted" else v["reason"] if kind == "unverifiable" else v.get("downgraded") or "no-valid-cite" if kind == "confirmed" else c.get("downgraded", "no-verdict")
        # a partial drop still says so, whatever the class; a confirmed verdict left no cite already has the note as its reason (the recorded state, not a prefix of the verifier's text, review-code-lqf5)
        if v.get("cites_dropped") and not (kind == "confirmed" and not cites and v.get("downgraded") == "cites-dropped-wire-token"):
            reason = "cites-dropped-wire-token; " + reason
        sev = SEVERITIES[max(_given(c), SEVERITIES.index(_cap("traced" if lifted else cls, c["category"])))]
        if _doomed(c, whole, added):
            dropped["do_not_flag"] += 1
            listed.append(_dropped_row(c, "minor finding on an unchanged line"))
            continue
        items.append(dict({k: x for k, x in c.items() if k != "downgraded"}, severity=sev, evidence=cites, evidence_class=cls, score=SCORE[cls],
                          verified=lifted or cls in ("reproduced", "traced"), origin=_origin(c, whole, added), reason=reason))
    items.sort(key=lambda i: (AXES.index(i["axis"]), SEVERITIES.index(i["severity"]), i["path"], i["line"], i["id"]))
    findings = [i for i in items if i["verified"]]
    for i in findings:
        i["impact"] = i["reason"]  # the verifier names the production impact in its reason (verifier.md)
    unverifiable = [i for i in items if not i["verified"]]
    if plan.get("sweep") is True and not whole:  # opt-in (plan.json sweep); a whole-file target has no diff to be outside of
        _sweep(tj, findings, added)
    rank = {i["severity"] for i in findings}
    # Defects: any unverifiable item but a nit needs discussion (no nit changes the verdict, ADR 0002). Standards and Spec: only an item at required does, so
    # unverifiable smell, lean and comment suggestions never flip the verdict; SOTA never counts (its ceiling is suggestion).
    label = ("Needs changes" if "blocking" in rank else
             "Needs discussion" if any(i["severity"] == "required" for i in items if i["axis"] != "defects")
             or "required" in rank or any(i["axis"] == "defects" and i["severity"] != "nit" for i in unverifiable) else "No blocking findings")
    lanes = cand["lane_state"]
    claimed = sorted(n for n, v in cand["coverage"].items() if n != "sota" and not v["proof"])
    if label == "No blocking findings" and claimed:
        label = "Needs discussion"  # no tool result shows that the lane read its lines
    (rej, rejb), lost = _rejected(run), _no_verdict(run, cand, ver, owed=True)
    cnt = _counts(run)
    repaired, gone = ({n: k for n, k in cnt[w].items() if k} for w in ("repaired", "lost"))
    if label == "No blocking findings" and (rej or rejb or lost or gone):
        label = "Needs discussion"  # a lane line or verdict that was dropped may have held a finding or a refutation
    areas = sorted(set(cand["inspected"]))  # checked against the lane's own tree at ingest
    skipped = plan.get("skipped")
    skipped = [s for s in skipped if isinstance(s, dict)] if isinstance(skipped, list) else []
    if label == "No blocking findings" and any(s.get("what") == "defects" for s in skipped):
        label = "Needs discussion"  # a tier that never ran Defects proves nothing about bugs (review-code-2og)
    done = sorted({coverage.parse(n).shard for n in cand.get("lane_state", {})} - {None})
    sh = plan.get("shards") if isinstance(plan.get("shards"), list) else []
    count = {x["id"]: len(x["files"]) if isinstance(x.get("files"), list) else x.get("files") for x in sh
             if isinstance(x, dict) and _int(x.get("id"))}
    shards = {"reviewed": done, "files": {str(n): count[n] for n in done if _int(count.get(n))}}
    spec = led.get("spec")
    if (not isinstance(spec, dict) or spec.get("status") == "none") and not any(s.get("what") == "spec" for s in skipped):
        skipped.append({"what": "spec", "why": "no spec"})
    declined = sorted((d for v in cand.get("lanes", {}).values() for d in v.get("declined", [])),
                      key=lambda d: (d["spec_line"], d["why"]))
    summary = [{"lane": n, "text": v["summary"]} for n, v in sorted(
        {_base(n): v for n, v in sorted(cand["lanes"].items(), key=lambda kv: _order(kv[0]), reverse=True) if v.get("summary")}.items(),
        key=lambda kv: _order(kv[0]))]  # one per lane: its first call wins
    doc = {"schema_version": SCHEMA_VERSION, "summary": summary, "not_run": _not_run(run, led, skipped, lanes, serial, findings),
            "target": {"kind": tj["kind"], "head_sha": tj["head_sha"], "merge_base": tj["merge_base"],
                       "label": led["label"], "not_a_change": whole},
            "trust": "own" if ledger.stored_trust(led) == "own" else "external",
            "verdict": label, "findings": findings, "unverifiable": unverifiable, "dropped": dropped, "dropped_findings": listed, "skipped": skipped, "declined": declined,
            "shards": shards, "mode": "serial" if serial else "parallel", "tier": plan["tier"] if isinstance(plan.get("tier"), str) else None,
            "lost_guarantees": ([x for x in plan["lost_guarantees"] if isinstance(x, str)]
                                if isinstance(plan.get("lost_guarantees"), list) else []),
            "basis": {"pinned_head": tj.get("pinned_head"), "pinned_tree": tj.get("pinned_tree"), "difference": tj.get("difference_count"),
                      "lost_capabilities": [x for x in plan.get("lost_capabilities", []) if isinstance(x, str)]
                      if isinstance(plan.get("lost_capabilities"), list) else []},
            "lanes": lanes, "merged": cand.get("merged", 0),
            "lean_lines": sum(i["end_line"] - i["line"] + 1 for i in findings if i["category"] == "lean"),  # an estimate
            "inspected": {"files": tj["included"], "areas": areas,
                          "ledger_counts": {k: len(led[k]) for k in ledger.CATEGORIES}}}
    if plan.get("nit"):  # --nit: the count rides in the summary; it never changes the verdict
        doc["nit"] = sum(1 for i in findings if i["severity"] == "nit")
    if strict:  # --strict: these two keys are absent otherwise (the same_class sweep is opt-in via plan.json sweep, gh#86)
        doc["strict"], doc["inferred"] = True, sum(1 for i in findings if i["evidence_class"] == STRICT_CLASS)
    elif plan.get("strict") is True:
        doc["lost_guarantees"].append("--strict ignored: serial mode self-scores every candidate")
    no_text = [x for x in plan.get("no_text", []) if isinstance(x, dict)]
    doc["coverage"] = {"claimed": claimed, "files": len(set(tj["included"])) - len(no_text)}  # distinct files: a large one lies in several shards
    left_out = [{"path": target.shown(str(x.get("path"))), "reason": str(x.get("reason"))} for x in no_text + tj.get("excluded", [])]
    if left_out:
        doc["not_reviewed"] = sorted(left_out, key=lambda x: (x["path"], x["reason"]))
    cut = _history_cut(led)
    if cut:  # what history.build's caps left out of the files lanes were told to read
        doc["history_cut"] = cut
    flagged, routine = ledger.hidden_notes(led["hidden_text"])  # kept and signalled spans singly, the rest as a count per file
    hc = [dict({"file": h.get("path", h["file"]), "line": h["line"], "kind": h["kind"], "length": h["length"], "name": False},
               **{k: h[k] for k in ("end_line", "signal", "provenance", "kept", "source") if h.get(k)},
               **({"in_diff": True} if "path" in h and "end_line" in h else {})) for h in flagged]
    hc += [{"file": h["file"], "line": h.get("line"), "kind": "hidden-chars", "codepoints": h["codepoints"],
            "name": h.get("name") is True} for h in led["hidden_chars"]]
    if rej or rejb or lost:
        doc.update(rejected=rej, rejected_batches=rejb, no_verdict=lost)
    if repaired:
        doc.update(repaired=repaired)
    if gone:  # lines dropped by any ingest, kept until discard unless a later ingest of the lane recovers them: a retry that omits them must not clear the warning (dc5)
        doc.update(lost=gone)
    won = {n: k for n, k in cnt["recovered"].items() if k}
    if won:  # lost lines whose finding a later ingest of the lane carried (_counts): reported, but they no longer force Needs discussion
        doc.update(recovered=won)
    if hc:  # OUT-02: notes outside the evidence gate; positions and sizes, never the payload
        doc.update(hidden_content=hc)
    if routine:
        doc.update(hidden_routine=routine)
    return doc


def _history_cut(led):
    """The ledger's capped.history ({hunks, logs, files_omitted, unread: positive counts; bytes, log_failed: true}) with
    every other key or value dropped, or None: a hand-edited ledger never reaches the report as free text."""
    cut = led.get("capped", {}).get("history")
    if not isinstance(cut, dict):
        return None
    out = {k: cut[k] for k in ("hunks", "logs", "files_omitted", "unread") if type(cut.get(k)) is int and cut[k] > 0}
    out.update((k, True) for k in ("bytes", "log_failed") if cut.get(k) is True)
    return out or None


def _cut_text(cut):
    """The one report row for a history cut, from fixed words and counts."""
    def n(k, noun):
        return "%d %s%s" % (cut[k], noun, "" if cut[k] == 1 else "s")
    parts = ([n("hunks", "hunk") + " with older commits not shown"] if "hunks" in cut else []) + (
        [n("logs", "log") + " with older commits not shown"] if "logs" in cut else [])
    if "bytes" in cut:
        parts.append("byte cap reached (%s without history)" % (n("files_omitted", "file") if "files_omitted" in cut else "0 files"))
    parts += [n("unread", "file") + " without blame"] if "unread" in cut else []
    return "- change history cut: " + ", ".join(parts + (["log call failed"] if "log_failed" in cut else []))


_LEVEL = {"blocking": "error", "required": "warning", "suggestion": "note", "nit": "note", "noted": "note"}


def _hidden_place(h):
    """The SARIF location of a hidden_content entry: a region of a file (none for lines of change.diff), or the name of a text that is no file (an issue)."""
    if h.get("source") == "text":
        return {"logicalLocations": [{"name": "%s:%s" % (h["file"], _range(h["line"], h["end_line"]))}]}
    at = dict({"startLine": h["line"]}, **({"endLine": h["end_line"]} if "end_line" in h else {}))
    return {"physicalLocation": dict({"artifactLocation": {"uri": quote(h["file"])}},
                                     **({"region": at} if h["line"] is not None and not h.get("in_diff") else {}))}


def _range(first, last):
    return "%d" % first if first == last else "%d-%d" % (first, last)


def _hidden_row(h, e):
    """The text report's row for a hidden_content entry."""
    return "- %s%s  %s%s%s%s%s%s%s" % (
        e(h["file"]), ":" + _range(h["line"], h.get("end_line", h["line"])) if h["line"] is not None else "", h["kind"],
        ", length %d" % h["length"] if "length" in h else "",
        ", codepoints " + " ".join(str(c) for c in h["codepoints"]) if "codepoints" in h else "",
        ", file name" if h["name"] else "", ", kept in the text: possibly hidden, its end is not certain" if h.get("kept") else "",
        ", " + h["signal"] if h.get("signal") else "",
        ", added by the change" if h.get("provenance") == "added" else "") + (" (lines of change.diff)" if h.get("in_diff") else "")


def _routine_row(r, e):
    """The text report's row for a hidden_routine entry."""
    return "- %s  %d routine hidden span%s removed (%s)" % (
        e(r["file"]), r["count"], "" if r["count"] == 1 else "s", ", ".join("%s %d" % (k, n) for k, n in sorted(r["kinds"].items()))) + (
        ", %d of them added by the change" % r["added"] if r.get("added") else "") + "".join(
        ", %s %s" % (head, ", ".join(_range(*x) for x in r[k])) for k, head in (("lines", "lines"), ("diff_lines", "lines of change.diff")) if k in r)


def _sarif(doc):
    fs, areas, hc = doc["findings"], doc["inspected"]["areas"], doc.get("hidden_content", [])
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0", "runs": [{
        "tool": {"driver": {"name": "review-code",
                            "rules": [{"id": "review-code/" + c} for c in sorted({f["category"] for f in fs})]
                 + ([{"id": "hidden-content"}] if hc else [])}},
        "results": [{"ruleId": "review-code/" + f["category"], "level": _LEVEL[f["severity"]],
                     "message": {"text": f["title"]},
                     "locations": [{"physicalLocation": {"artifactLocation": {"uri": quote(f["path"])},
                                                         "region": {"startLine": f["line"], "endLine": f["end_line"]}}}],
                     "partialFingerprints": {"reviewCodeId/v1": f["id"]},
                     "properties": dict({"evidenceClass": f["evidence_class"], "severity": f["severity"],
                                        "origin": f["origin"], "score": f["score"], "axis": f["axis"]},
                                       **{k: f[k] for k in ("basis", "rule") if k in f})} for f in fs]
        + [{"ruleId": "hidden-content", "level": "note",
            "message": {"text": ("possibly hidden text, kept: " if h.get("kept") else "hidden content in a change: ") + h["kind"]},
            "locations": [_hidden_place(h)],
            "properties": {k: h[k] for k in ("length", "codepoints", "name", "kept") if k in h and h[k] is not None}} for h in hc],
        "properties": dict({"inspectedAreas": areas[:MAX_AREAS], "inspectedAreasOmitted": max(0, len(areas) - MAX_AREAS)},
                           **({"coverageClaimed": doc["coverage"]["claimed"]} if doc["coverage"]["claimed"] else {}),
                           **({"notReviewed": doc["not_reviewed"]} if "not_reviewed" in doc else {}))}]}


def basis_line(b, lead):
    """What the review was judged against (gh#48): the pinned head, or the pinned tree for an in-place target, and the
    checkout difference size. Object ids and a count only, so the line holds no repository text."""
    n = b["difference"]
    return "%s%s, checkout difference %d path%s" % (lead, ("head " + b["pinned_head"]) if b["pinned_head"] else (
        "tree " + b["pinned_tree"]), n, "" if n == 1 else "s")


def _text(doc):
    e = sanitize.escape_line  # repo and LLM text reaches the terminal only through here; one line each, so no CR overwrite

    def item(i):
        out = ["- [%s] %s:%d  %s (%s, score %d, %s)" % (i["id"], e(i["path"]), i["line"], e(i["title"]),
                                                      i["evidence_class"], i["score"], i["origin"]),
               "    trigger: " + e(i["trigger"])] + _merged_rows(i, e)
        out += ["    spec: inputs/spec.md:%d" % i["spec_line"]] if "spec_line" in i else []
        out += ["    same class elsewhere (outside the diff): %s:%d  %s" % (e(h["path"]), h["line"], e(h["text"])) for h in i.get("same_class", [])]
        out += ["    same class elsewhere: +%d more" % i["same_class_omitted"]] if i.get("same_class_omitted") else []
        out += ["    evidence: %s:%d  %s" % (e(c["path"]), c["line"], e(c["quote"])) for c in i["evidence"]]
        out += ["    impact: " + e(i["impact"])] if i["impact"] else []
        return out + (["    fix: " + e(i["fix"])] if i["fix"] else [])

    t, d, fs = doc["target"], doc["dropped"], doc["findings"]
    out = ["Summary", "verdict: " + doc["verdict"]]
    out += ["%s change summary (model text, unverified): %s" % (e(x["lane"]), e(x["text"])) for x in doc["summary"]]
    out += ["target: %s %s (merge base %s), ledger %s" % (
        e(t["kind"]), e(t["head_sha"]), e(t["merge_base"]), e(t["label"]))]
    if t["not_a_change"]:
        out.append("Target is not a change: whole-file findings")
    out += ["mode: " + doc["mode"]] + (["tier: " + e(doc["tier"])] if doc["tier"] else [])
    out += ["lost guarantee: " + e(g) for g in doc["lost_guarantees"]]
    out += [basis_line(doc["basis"], "basis: pinned ")] if doc["basis"]["pinned_tree"] else []
    out += ["lost capability: " + e(c) for c in doc["basis"]["lost_capabilities"]]
    ig = doc.get("integrity")
    if ig:
        rows = (["integrity warning: %s (working tree) %s" % (e(p), ig["cause"]) for p in ig["working_tree"]]
                + (["integrity warning: index " + ig["cause"]] if ig["index"] else [])
                + ["integrity note: %s %s" % (e(p), ig["cause"]) for p in ig["knowledge"]]
                + (["integrity note: " + ig["version_note"]] if ig.get("version_note") else []))  # a row: no clean line
        caps = [(k, ig[k]) for k in ("tracked", "untracked") if ig.get(k)]  # over a snapshot cap: a change is detected, not itemised
        rows = ["integrity warning: %s files changed (not fully seen: %d %s files, not itemised) %s" % (k, u["count"], k, ig["cause"])
                for k, u in caps if u["changed"]] + rows
        nf = "; ".join("not fully seen: %d %s files" % (u["count"], k) for k, u in caps if not u["changed"])
        if nf and rows:
            rows.append("integrity note: " + nf)  # the clean line is not shown, so say it here
        out += (rows[:MAX_ROWS] + (["integrity: +%d more in --format json" % (len(rows) - MAX_ROWS)] if len(rows) > MAX_ROWS else [])
                if rows else ["integrity: no change to the checkout, index or tool knowledge during the run "
                              "(not seen: submodule worktrees, nested repositories, files flagged assume-unchanged or skip-worktree%s)" % ("; " + nf if nf else "")])
    out += ["findings: %d, unverifiable: %d" % (len(fs), sum(1 for i in doc["unverifiable"] if i["category"] != "sota")),
            "dropped: refuted %d, do-not-flag %d, invalid %d" % (d["refuted"], d["do_not_flag"], d["invalid"]),
            "trust: " + doc["trust"]]
    out += ["nits: %d" % doc["nit"]] if "nit" in doc else []
    out += ["strict: %d inferred" % doc["inferred"]] if "inferred" in doc else []
    for ax in AXES:
        mine = [i for i in fs if i["axis"] == ax]
        out.append("%s: %d finding%s, worst %s" % (ax, len(mine), "" if len(mine) == 1 else "s", min(
            (i["severity"] for i in mine), key=SEVERITIES.index, default="none")))
    sh = doc["shards"]
    out += ["shards reviewed: " + ", ".join("%d (%s files)" % (n, sh["files"].get(str(n), "?")) for n in sh["reviewed"])] if sh["reviewed"] else []
    cov = doc["coverage"]
    out += ["coverage claimed, not verified: %s (%d files)" % (e(", ".join(cov["claimed"])), cov["files"]) if cov["claimed"] else
            "coverage: every line %s%d files read" % ("of " if doc["target"]["not_a_change"] else "of the change in ", cov["files"])]
    out += ["lane %s incomplete: reply had no inspected line" % e(n) for n, v in sorted(doc["lanes"].items()) if v != "complete"]
    out += ["Not run: " + ", ".join(doc["not_run"])] if doc["not_run"] else []
    out += ["Lean: -%d lines possible (estimate)" % doc["lean_lines"]] if doc["lean_lines"] else []
    if (doc.get("rejected") or doc.get("rejected_batches") or doc.get("no_verdict") or doc.get("repaired") or doc.get("lost")
            or doc.get("recovered")):
        out += ["", "Warning"]
        out += ["rejected lines: %d (%s)" % (sum(doc["rejected"].values()), ", ".join(
            "%s %d" % (e(n), k) for n, k in sorted(doc["rejected"].items())))] if doc.get("rejected") else []
        out += ["rejected verdict lines: %d (%s)" % (sum(doc["rejected_batches"].values()), ", ".join(
            "batch %s %d" % (e(n), k) for n, k in sorted(doc["rejected_batches"].items())))] if doc.get("rejected_batches") else []
        out += ["repaired lines: %d (%s)" % (sum(doc["repaired"].values()), ", ".join(
            "%s %d" % (e(n), k) for n, k in sorted(doc["repaired"].items())))] if doc.get("repaired") else []
        out += ["lost lines: %d (%s)" % (sum(doc["lost"].values()), ", ".join(
            "%s %d" % (e(n), k) for n, k in sorted(doc["lost"].items())))] if doc.get("lost") else []
        out += ["recovered lines: %d (%s)" % (sum(doc["recovered"].values()), ", ".join(
            "%s %d" % (e(n), k) for n, k in sorted(doc["recovered"].items())))] if doc.get("recovered") else []
        out += ["no verdict: %d (%s)" % (len(doc["no_verdict"]), ", ".join(doc["no_verdict"]))] if doc.get("no_verdict") else []
    out.append("")

    def section(head, rows):
        return [head] + (rows or ["none"]) + [""]

    for ax in AXES:
        out.append(ax.capitalize())
        sota = [i for i in doc["unverifiable"] if i["category"] == "sota"] if ax == "standards" else []
        unv = [i for i in doc["unverifiable"] if i["axis"] == ax and i not in sota]
        if (ax != "defects" or any(x.get("what") == "defects" for x in doc["skipped"])) and not unv and not sota and not any(i["axis"] == ax for i in fs) and not (ax == "spec" and doc["declined"]):
            why = [s.get("why") for s in doc["skipped"] if s.get("what") == ax]
            out += ["%s: skipped (%s)" % (ax.capitalize(), e(why[0])) if why else "none", ""]
            continue
        for head, pick in (("Blocking", ("blocking",)), ("Required", ("required",)),
                           ("Suggestions", ("suggestion", "noted"))):
            out += section(head, [x for i in fs if i["axis"] == ax and i["severity"] in pick for x in item(i)])
        nits = [i for i in fs if i["axis"] == ax and i["severity"] == "nit"]
        out += section("Nits", nit.rows(nits, e)) if nits else []
        out += section("Unverifiable", [x for i in unv for x in ["- [%s] %s:%d  %s (%s): %s" % (
            i["id"], e(i["path"]), i["line"], e(i["title"]), i["evidence_class"], e(i["reason"]))
            + (" [inputs/spec.md:%d]" % i["spec_line"] if "spec_line" in i else "")] + _merged_rows(i, e)])
        if sota:
            out += section("SOTA (advisory)", [x for i in sota for x in (
                ["- [%s] %s:%d  %s (%s: %s)" % (i["id"], e(i["path"]), i["line"], e(i["title"]), i["evidence_class"],
                                                 e(i["reason"])), "    trigger: " + e(i["trigger"])]
                + ["    source: " + e(u) for u in i["sources"]])])
        if ax == "spec" and doc["declined"]:
            out += section("Declined", ["- inputs/spec.md:%d: %s" % (d["spec_line"], e(d["why"])) for d in doc["declined"]])
    if doc.get("hidden_content") or doc.get("hidden_routine"):
        out += section("Hidden content (notes)", [_hidden_row(h, e) for h in doc.get("hidden_content", [])]
                       + [_routine_row(r, e) for r in doc.get("hidden_routine", [])])
    if doc["dropped_findings"]:
        out += section("Dropped findings", [x for r in doc["dropped_findings"] for x in ["- [%s] %s:%d  %s (%s): %s" % (
            r["id"], e(r["path"]), r["line"], e(r["title"]), r["severity"], e(r["reason"]))] + _merged_rows(r, e)])
    if doc.get("not_reviewed"):
        out += section("Not reviewed", ["- %s: %s" % (e(x["path"]), e(x["reason"])) for x in doc["not_reviewed"]])
    out += section("Areas inspected", ["- " + e(a) for a in doc["inspected"]["areas"]]
                   + ([_cut_text(doc["history_cut"])] if doc.get("history_cut") else []))
    return "\n".join(out + ["Verdict", doc["verdict"] + " (advisory only)", ""])


def _integrity(run, tj):
    """gh#51: what changed in the checkout, its index and tool knowledge since target.py's snapshot, or None when the
    run has no snapshot or the comparison fails. It reports only: never a refusal, the verdict or a finding."""
    try:
        snap = target.load_json(run, "integrity.json")
        return target.integrity_changes(target.root_of(tj), snap)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, target.Refuse):
        return None


def _shortened(body, n_summary, tail):
    """The lines of the escaped text report that are not indented (header, section heads, first line of each entry), cut
    at target.MAX_PREVIEW, plus the nit places that still fit. Change summaries go first when the header alone would not
    fit, so `Not run:` stays."""
    lines, keep, nits, head = body.split("\n")[:-1], [], [], ""
    for i, x in enumerate(lines):
        if x.startswith("    "):
            nits += [i] if head == "Nits" else []
        else:
            keep.append(i)
            head = head if x.startswith("- ") else x
    room = target.MAX_PREVIEW - len(tail) - len("shortened: %d of %d lines shown\n" % (len(lines), len(lines)))
    if sum(len(x) + 1 for x in lines[:lines.index("")]) > room:
        del keep[2:2 + n_summary]
    out = []
    for i in keep + nits:
        room -= len(lines[i]) + 1
        if room < 0:
            break
        out.append(i)
    return "".join(lines[i] + "\n" for i in sorted(out)) + "shortened: %d of %d lines shown\n" % (len(out), len(lines)) + tail


def render(run, fmt):
    """Write the whole report to <run>/report.txt, .json or .sarif and return what to print, at most
    target.MAX_PREVIEW characters: the report (text adds its path), else a shortened text or one status line."""
    doc = build(run)
    doc["integrity"] = _integrity(run, target.load_target(run))  # render only: post.py's build runs no status
    body = _text(doc) if fmt == "text" else json.dumps(
        _sarif(doc) if fmt == "sarif" else doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"
    path = os.path.join(run, "report." + ("txt" if fmt == "text" else fmt))
    target.write_private(path, body)
    if fmt == "text":
        tail = "full report: %s\n" % path
        return body + tail if len(body + tail) <= target.MAX_PREVIEW else _shortened(body, len(doc["summary"]), tail)
    if len(body) <= target.MAX_PREVIEW:
        return body
    return json.dumps({"status": "ok", "report": path, "verdict": doc["verdict"], "findings": len(doc["findings"]),
                       "not_run": doc["not_run"]}, sort_keys=True) + "\n"


def _usage():
    """The refusal for a bad command line."""
    return target.Refuse("usage", "usage: report.py ingest --run DIR [--lane defects|standards|spec|sota] [--shard N] [--part N] [--agent ID [--stdin] | --no-reply] | verdicts --run DIR [--batch K] [--agent ID] | render --run DIR [--format text|json|sarif] | discard --run DIR | status --run DIR")


def main(argv):
    """CLI entry: run one subcommand and print its one JSON line (render prints the report)."""
    try:
        sub, rest = (argv[0], argv[1:]) if argv else ("", [])
        if sub not in ("ingest", "verdicts", "render", "discard", "status") or rest[:1] != ["--run"] or len(rest) < 2:
            raise _usage()
        run, tail = rest[1], rest[2:]
        if sub == "render":
            if tail not in ([], ["--format", "text"], ["--format", "json"], ["--format", "sarif"]):
                raise _usage()
            sys.stdout.write(render(run, tail[1] if tail else "text"))
            return 0
        if sub in ("discard", "status"):
            if tail:
                raise _usage()
            print(json.dumps((discard if sub == "discard" else status)(run), sort_keys=True))
            return 0
        opts = {}
        while tail and tail[0] not in opts:
            n = 1 if sub == "ingest" and tail[0] in ("--stdin", "--no-reply") else 2
            if len(tail) < n or n == 2 and tail[0] not in (("--lane", "--shard", "--part", "--agent") if sub == "ingest" else ("--batch", "--agent")):
                break
            opts[tail[0]], tail = tail[n - 1], tail[n:]
        lane = opts.get("--lane", "defects")
        if tail or lane not in LANE_AXIS or "--no-reply" in opts and {"--agent", "--stdin"} & set(opts):
            raise _usage()
        if "--shard" in opts and not re.fullmatch(r"[1-9][0-9]{0,8}", opts["--shard"]):
            raise target.Refuse("bad-shard", "--shard is not a positive integer")
        if "--part" in opts and not re.fullmatch(r"[1-9][0-9]{0,8}", opts["--part"]):
            raise target.Refuse("bad-part", "--part is not a positive integer")
        if "--batch" in opts and not re.fullmatch(r"[1-9][0-9]{0,8}", opts["--batch"]):
            raise target.Refuse("bad-batch", "--batch is not a positive integer")
        agent = opts.get("--agent")
        if agent is not None and not capture.ID.fullmatch(agent):
            raise target.Refuse("bad-agent", "--agent is not an agent id")
        text = None if "--no-reply" in opts or agent and "--stdin" not in opts else _capped(sys.stdin.buffer).decode("utf-8", "replace")  # the capture replaces stdin
        shard, batch, part = (int(opts[k]) if k in opts else None for k in ("--shard", "--batch", "--part"))
        out = ingest(run, text, lane, shard, agent, part) if sub == "ingest" else verdicts(run, text, batch, agent)
    except target.Refuse as r:
        out, rc = dict({"status": "refuse", "reason": r.reason, "detail": r.detail}, **getattr(r, "more", {})), 1  # as plan.py; json.dumps escapes it
        if r.reason == "no-capture":
            out["searched"] = list(_capture_dirs(run))  # gh#97: the directories _take read, in order
    except (OSError, KeyError, ValueError, TypeError) as e:  # the skill reads one JSON line; never a traceback
        out, rc = {"status": "refuse", "reason": "internal-error", "detail": type(e).__name__}, 1
    else:
        rc = 0
    print(json.dumps(out, sort_keys=True))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
