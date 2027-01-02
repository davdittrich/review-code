"""Isolated-git fixture helpers shared by the test modules."""
import atexit
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

import paths

_FIXED = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Fixture",
    "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "Fixture",
    "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
}


def env():
    e = dict(os.environ)
    e["GIT_CONFIG_GLOBAL"] = "/dev/null"
    e.update(_FIXED)
    return e


_env = env
ROLE = {"defects": "finder", "standards": "standards", "spec": "spec", "sota": "sota"}  # the agent of each lane
_TEMP = tempfile.gettempdir()  # read before a test moves it (isolated)


def run(argv, cwd, env=None):
    p = subprocess.run(argv, cwd=cwd, env=env if env is not None else _env(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    return p.stdout.decode("utf-8", "replace")


def make_repo(root):
    os.makedirs(root, exist_ok=True)
    run(["git", "init", "-q", "-b", "main"], root)
    return root


def commit(repo, files, message):
    for rel, data in files.items():
        path = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        run(["git", "add", "--", rel], repo)
    run(["git", "commit", "-q", "-m", message], repo)
    return run(["git", "rev-parse", "HEAD"], repo).strip()


def mask(text, run, tmp):
    """Run and temporary directory names are not ours to choose: mask them before a banned-word assertion reads `text`."""
    for raw, tag in ((run, "<run>"), (tmp, "<tmp>")):  # a handoff writes a path with json.dumps, escaped or not
        for form in {raw, json.dumps(raw)[1:-1], json.dumps(raw, ensure_ascii=False)[1:-1]}:
            text = text.replace(form, tag)
    return text


class FeatureRepo(unittest.TestCase):
    """A temp repo with a `base_files` commit on main and a `feat_files` commit on branch feat."""
    base_files, feat_files = {}, {}

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = os.path.realpath(self._td.name)
        self.repo = make_repo(os.path.join(self.tmp, "repo"))
        commit(self.repo, self.base_files, "base")
        run(["git", "checkout", "-q", "-b", "feat"], self.repo)
        commit(self.repo, self.feat_files, "feat")

    def git(self, *a):
        return run(["git"] + list(a), self.repo).strip()


def state(tmp):
    """The REVIEW_CODE_STATE_HOME every fixture process gets, so the capture hook never writes the real ~/.local/state."""
    return os.path.join(tmp, "xdg-state")


def config(tmp):
    """The CLAUDE_CONFIG_DIR every fixture process gets: the transcripts of its agents, never the real ones."""
    return os.path.join(tmp, "claude-config")


def captures(tmp):
    return os.path.join(state(tmp), "review-code", "captures")


@contextlib.contextmanager
def isolated(tmpdir):
    keys = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "TMPDIR", "REVIEW_CODE_STATE_HOME")
    saved = {k: os.environ.get(k) for k in keys}
    old_tempdir = tempfile.tempdir
    os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    os.environ["TMPDIR"] = tmpdir
    os.environ["REVIEW_CODE_STATE_HOME"] = state(tmpdir)
    tempfile.tempdir = tmpdir  # tempfile caches its directory; TMPDIR alone does not move mkdtemp
    try:
        yield
    finally:
        tempfile.tempdir = old_tempdir
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _startup(e):
    """The settings that Python reads only when it starts."""
    return {k: v for k, v in e.items() if k.startswith(("PYTHON", "LC_", "LANG"))}


class _Warm:
    """One warm.py process: run() is subprocess.run for a skill script, without the start of Python and its imports."""

    def __init__(self):
        self.startup = _startup(os.environ)
        self.dir = tempfile.TemporaryDirectory(dir=_TEMP)
        self.stdio = [os.path.join(self.dir.name, n) for n in ("in", "out", "err")]
        self.p = subprocess.Popen([sys.executable, os.path.join(paths.HERE, "warm.py"), paths.SCRIPTS],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        atexit.register(self.close)

    def close(self):
        self.p.communicate()
        self.dir.cleanup()

    def run(self, argv, cwd, e, stdin):
        for name, data in zip(self.stdio, (stdin, b"", b"")):
            with contextlib.suppress(FileNotFoundError):
                os.remove(name)  # a process that an earlier call left behind keeps its own file
            with open(name, "wb") as fh:
                fh.write(data)
        self.p.stdin.write(json.dumps({"argv": argv, "cwd": os.path.abspath(cwd), "env": e, "stdio": self.stdio}).encode() + b"\n")
        self.p.stdin.flush()
        status = int(self.p.stdout.readline())
        out, err = (open(n, "rb") for n in self.stdio[1:])
        with out, err:
            return -os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.WEXITSTATUS(status), out.read(), err.read()


_warm = None


def cli(script, args, cwd, tmp, stdin=b"", extra=None):
    """Run a skill script in an isolated env; stdin may be str or bytes. Returns (rc, stdout, stderr)."""
    global _warm
    e = env()
    e["TMPDIR"] = tmp
    e["REVIEW_CODE_STATE_HOME"] = state(tmp)
    e["CLAUDE_CONFIG_DIR"] = config(tmp)
    e.update(extra or {})
    if isinstance(stdin, str):
        stdin = stdin.encode("utf-8")
    argv = [os.path.join(paths.SCRIPTS, script)] + list(args)
    if _warm is None and hasattr(os, "fork"):
        _warm = _Warm()
    if _warm and _startup(e) == _warm.startup:
        rc, out, err = _warm.run(argv, cwd, e, stdin)
    else:
        p = subprocess.run([sys.executable] + argv, cwd=cwd, env=e, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        rc, out, err = p.returncode, p.stdout, p.stderr
    return rc, out.decode("utf-8"), err.decode("utf-8")


def numbered(text, first=1, last=None, form="%d\t%s"):
    """What a numbered read of a file with `text` returns for its lines first to last."""
    rows = text.split("\n")[:-1]
    return "\n".join(form % (n, rows[n - 1]) for n in range(first, (last or len(rows)) + 1))


def transcript(config, agent, kind, *results, **meta):
    """Write the transcript of one agent as Claude Code keeps it. A result is its text, or a dict that replaces keys of the
    tool_result block (`extra`: keys of the entry around it)."""
    d = os.path.join(config, "projects", "-home-u-repo", "5e55-10n", "subagents")
    os.makedirs(d, exist_ok=True)
    rows = [{"type": "user", "message": {"role": "user", "content": "Defects lane. Input: x"}}]
    for i, r in enumerate(results):
        r = {"content": [{"type": "text", "text": r}]} if isinstance(r, str) else dict(r)
        extra = r.pop("extra", {})
        rows.append({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_%d" % i, "name": "Read", "input": {"file_path": "x"}}]}})
        rows.append(dict({"type": "user", "message": {"role": "user", "content": [
            dict({"type": "tool_result", "tool_use_id": "toolu_%d" % i}, **r)]}}, **extra))
    path = os.path.join(d, "agent-%s.jsonl" % agent)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(x) + "\n" for x in rows))
    with open(path[:-5] + "meta.json", "w", encoding="utf-8") as fh:
        json.dump(dict({"agentType": kind, "toolUseId": "toolu_x"}, **meta), fh)
    return path


def reads(tmp, args, proof=True):
    """The arguments of a `report.py ingest` call, for the reply on stdin of an agent that read the whole scope of the call: its
    transcript is written, and a plan.json without the call gets it. Arguments of another command, with --agent, of a run
    that has no such scope, or without `proof`, come back as they are."""
    opts = dict(zip(args[1::2], args[2::2]))
    run, lane = opts.get("--run", ""), opts.get("--lane", "defects")
    home = os.path.join(run, "shards", opts["--shard"]) if "--shard" in opts else run
    if args[0] != "ingest" or "--agent" in args or "--no-reply" in args or lane not in ROLE or not os.path.isfile(os.path.join(home, "target.json")):
        return args
    path, plan = os.path.join(run, "plan.json"), {}
    with contextlib.suppress(FileNotFoundError, ValueError), open(path, encoding="utf-8") as fh:
        plan = json.load(fh)
    if not isinstance(plan, dict) or not isinstance(plan.setdefault("calls", []), list):
        return args
    shard = int(opts["--shard"]) if "--shard" in opts else None
    call = next((c for c in plan["calls"] if (c["lane"], c.get("shard")) == (lane, shard)), None)
    if call is None:
        call = {"lane": lane, "shard": shard}
        plan["calls"].append(call)
    if not call.get("agent"):
        call["agent"] = "review-code:" + ROLE[lane]
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
    if lane == "sota" or not proof:  # SOTA reads no file
        return args
    key = os.path.basename(home) + lane + opts.get("--part", "")
    agent = "a" + hashlib.sha256(key.encode()).hexdigest()[:16]
    if "--part" in opts:
        name = os.path.join(run, "parts", "%s+%s.txt" % (lane + ("@%d" % shard if shard else ""), opts["--part"]))
    else:
        name = os.path.join(home, "inputs/spec.md" if lane == "spec" else "change.diff")
    if not os.path.isfile(name):
        return args
    with open(name, encoding="utf-8", errors="replace", newline="") as fh:
        text = fh.read()
    if not text:  # a path or repo target: its scope file is scope.txt, which plan.py writes
        import coverage  # not at the top: gitfix comes before the script path in some modules
        rows = coverage.scope(run, lane + ("@%d" % shard if shard else ""))
        text = coverage.render(rows, [[1, len(rows)]])
    transcript(config(tmp), agent, call["agent"], numbered(text))
    return args + ["--stdin", "--agent", agent]


def answers(run, lane="spec"):
    """The line that answers every text block of the Spec input; "" for another lane."""
    import coverage
    if lane != "spec" or not os.path.isfile(os.path.join(run, coverage.SPEC)):
        return ""
    return lines({"answered": {"no_requirement": coverage.blocks(run)}})


def finish(case, run):
    """A reply without findings, with the transcript of a full read, for every lane call that `status` still lists."""
    def report(*args, stdin=""):
        rc, out, err = cli("report.py", args, case.repo, case.tmp, stdin)
        case.assertEqual((rc, err), (0, ""), out)
        return json.loads(out)
    for _ in range(9):  # a loop without an end must fail, not hang
        calls = report("status", "--run", run)["lane_calls"]
        if not calls:
            return
        for c in calls:
            extra = [x for k in ("lane", "shard", "part") if c[k] is not None for x in ("--" + k, str(c[k]))]
            report(*reads(case.tmp, ["ingest", "--run", run] + extra), stdin=lines({"inspected": []}) + answers(run, c["lane"]))
    case.fail("status still lists lane calls after 9 rounds")


def nested_reads_as_corrupt(case, path, call):
    """review-code-oved: a 100000-deep file at `path` must read as any unparseable file does: `call()` (rc, out, err) gives the
    same rc and stdout as for `{`, and no traceback. Returns the nested result."""
    got = []
    for text in ("{", "[" * 100000 + "]" * 100000):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        got.append(call())
    case.assertEqual(got[1][2], "")  # no traceback
    case.assertEqual(got[1][:2], got[0][:2])
    return got[1]


def wire(o):
    """dict -> [[key, value], ...], recursively: the brace-free wire form (the Bash guard denies a brace and a quote)."""
    if isinstance(o, dict):
        return [[k, wire(v)] for k, v in o.items()]
    return [wire(v) for v in o] if isinstance(o, list) else o


def lines(*objs):
    return "\n".join(o if isinstance(o, str) else json.dumps(wire(o)) for o in objs) + "\n"


def fid(path, category, quote, *salt):  # salt: "base" for a merge-base claim
    return "F-" + hashlib.sha256("\0".join((path, category, " ".join(quote.split())) + salt).encode()).hexdigest()[:10]
