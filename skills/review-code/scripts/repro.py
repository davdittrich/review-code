"""Run one user-confirmed failing test for one finding in a throwaway worktree and record the outcome.

Stdlib only, Python 3.9 grammar. Runs target code (fix.py is the other place), and only after
ledger.trust_gate passes. Prints one JSON line; never a traceback. No sandbox: the environment
allowlist keeps secrets out, nothing more.
"""
import sys

if sys.version_info < (3, 9):
    print('{"reason": "python-too-old", "status": "refuse"}')
    sys.exit(1)

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
from typing import List, Optional

import ledger
import report
import target

ID_RE = report.ID_RE
TIMEOUT = 120  # seconds; read at call time. SKILL.md step 9 gives the Bash call 300000 ms: the rest is setup and cleanup
ENV_KEEP = ("PATH", "LANG", "LC_ALL", "TERM")
SENTINEL = "REPRO-"
USAGE = "usage: repro.py run --run DIR --id ID --test RELPATH [--base] -- CMD [ARG ...]"


def _test_path_ok(rel: str) -> bool:
    return bool(rel) and "\0" not in rel and not os.path.isabs(rel) and ".." not in rel.split("/")


def _kill(p) -> None:
    """SIGKILL the child's whole group, then reap the child so the group is really gone."""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        p.kill()
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:  # shortcut: a grandchild that left the session keeps the pipe; abandon it
        pass
    p.stdout.close()


def _says(text: str, mark: str, echoes: List[str]) -> bool:
    """Whether the run printed `mark` itself: a traceback echoes the test's own source lines and path; drop those first.
    shortcut: a message that equals a whole source line is dropped too, upgrade with a parser per test runner."""
    for e in sorted(echoes, key=len, reverse=True):  # longer first: a short echo can sit inside a longer one
        text = text.replace(e, "")
    return mark in text


def _execute(cmd: List[str], cwd: str, env: dict, fid: Optional[str], timeout: Optional[float] = None,
             echoes: List[str] = ()) -> dict:
    """Run cmd in its own session; on timeout or any BaseException kill the whole group. tail: last 2000 characters."""
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True)
    except OSError:
        return {"outcome": "error", "exit": None, "tail": ""}
    try:
        out, _ = p.communicate(timeout=TIMEOUT if timeout is None else timeout)
    except subprocess.TimeoutExpired:
        _kill(p)
        return {"outcome": "timeout", "exit": None, "tail": ""}
    except BaseException:
        _kill(p)
        raise
    finally:
        target._NO_FILTERS.clear()  # the command may have defined a filter: the next git call reads the config afresh
    text = out.decode("utf-8", "replace")
    hit = p.returncode == 0 if fid is None else p.returncode != 0 and _says(text, SENTINEL + fid, echoes)  # fid None: base mode, exit 0 is the claim
    outcome = "reproduced" if hit else "not-reproduced"
    return {"outcome": outcome, "exit": p.returncode, "tail": text[-2000:]}


def _checkout(repo: str, at: str, commit: str, tree: str) -> None:
    """A detached worktree of `commit` at `at` that holds every file of `tree`, whatever the sparse checkout of `repo` leaves out."""
    target.git_bytes(["worktree", "add", "--no-checkout", "--detach", at, commit], repo)
    target.git_bytes(["read-tree", "--no-recurse-submodules", "--no-sparse-checkout", "-u", "--reset", tree], at)


def _remove(path: str) -> None:
    """Delete what a command left at `path`, its read-only folders too; never follow a link, it may lead out of the run."""
    if os.path.islink(path) or not os.path.isdir(path):
        with contextlib.suppress(OSError):
            os.unlink(path)
        return
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    for root, dirs, _ in os.walk(path):
        for d in dirs:
            if not os.path.islink(os.path.join(root, d)):
                with contextlib.suppress(OSError):
                    os.chmod(os.path.join(root, d), 0o700)
    shutil.rmtree(path, ignore_errors=True)


def run(run_dir: str, fid: str, test: str, cmd: List[str], source: bytes, base: bool = False) -> dict:
    """base: the finding claims `test` passes on the merge base; run the head's copy of it there (exit 0 = reproduced)."""
    if not re.fullmatch(ID_RE, fid):
        raise target.Refuse("bad-id")
    if not _test_path_ok(test):
        raise target.Refuse("bad-test-path")
    if base and not any(test in a for a in cmd):
        raise target.Refuse("cmd-misses-test")
    ledger.trust_gate(run_dir, cmd)  # first effectful call: external or unset trust ends here
    try:
        with open(os.path.join(run_dir, "target.json"), encoding="utf-8") as fh:
            rec = json.load(fh)
        repo, tree, head, mb = rec["repo"], rec["pinned_tree"], rec["head_sha"], rec.get("merge_base")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise target.Refuse("no-target")
    if base and not mb:
        raise target.Refuse("no-merge-base")
    wt, home, tmp = (os.path.join(run_dir, p + fid) for p in ("wt-", "repro-home-", "repro-tmp-"))
    wth = os.path.join(run_dir, "wt-head-" + fid)  # base mode only: where the head's copy of the test is read
    # review-code-6f3w/vb7w: target.stop raises SystemExit; a signal inside setup-to-cleanup would leak wt-<id>. Block them from
    # here: they are delivered only around _execute, and the cleanup below runs masked. Git children started during
    # setup inherit the blocked mask (harmless).
    sigs = set(target.STOPS)
    prev = signal.pthread_sigmask(signal.SIG_BLOCK, sigs) if hasattr(signal, "pthread_sigmask") else None
    try:
        at = wth if base else wt  # the reviewed content: the pinned tree, whatever the checkout holds now
        _checkout(repo, at, head, tree)
        if base:
            hp = os.path.realpath(os.path.join(wth, test))
            if not hp.startswith(os.path.realpath(wth) + os.sep):
                raise target.Refuse("bad-test-path")
            if not os.path.isfile(hp):
                raise target.Refuse("no-test-at-head")
            with open(hp, "rb") as fh:
                source = fh.read()
            _checkout(repo, wt, mb, mb)
        # after the checkout: a symlink the change creates (directory or last part) is resolved too
        wt_real = os.path.realpath(wt)
        path = os.path.realpath(os.path.join(wt, test))
        if not path.startswith(wt_real + os.sep):
            raise target.Refuse("bad-test-path")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(source)
        os.mkdir(home, 0o700)
        os.mkdir(tmp, 0o700)
        mark = SENTINEL + fid
        code = [ln.strip() for ln in source.decode("utf-8", "replace").split("\n") if mark in ln]
        # a line that starts with the mark is text of a here-document or a multi-line string: printing it is the message
        echoes = [ln for ln in code if not ln.startswith(mark)] + [os.path.basename(test)] * (mark in test)
        stem = os.path.splitext(os.path.basename(test))[0]  # a runner names the module without its suffix
        echoes += [stem] * (mark in stem and stem != mark)
        env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
        env.update(HOME=home, TMPDIR=tmp)
        try:  # unmask before the call: the test's child process inherits the mask
            if prev is not None:
                signal.pthread_sigmask(signal.SIG_SETMASK, prev)
            result = _execute(cmd, wt, env, None if base else fid, echoes=echoes)
        finally:
            if prev is not None:
                signal.pthread_sigmask(signal.SIG_BLOCK, sigs)
    except (target.Refuse, OSError) as e:
        if isinstance(e, target.Refuse) and e.reason in ("bad-test-path", "no-test-at-head"):
            raise
        result = {"outcome": "error", "exit": None}  # a git or OS failure after the gate
    finally:
        # masked here (see above): a pending signal is delivered at the unmask, after the cleanup
        try:
            for w in (wt, wth):
                _remove(w)  # first: git drops the record of a missing worktree
                target.git_bytes(["worktree", "remove", "--force", w], repo, check=False)
            _remove(home)
            _remove(tmp)
        finally:
            if prev is not None:
                signal.pthread_sigmask(signal.SIG_SETMASK, prev)
    out_dir = os.path.join(run_dir, "repro")
    os.makedirs(out_dir, exist_ok=True)
    os.chmod(out_dir, 0o700)
    record = dict({k: result[k] for k in ("outcome", "exit")}, mode="base" if base else "run")  # the tail is target output: it is not kept
    target.write_private(os.path.join(out_dir, fid + ".json"), json.dumps(record, sort_keys=True))
    return dict(result, status="ok", id=fid)


def main(argv: List[str], stdin: Optional[object] = None) -> int:
    old = {}
    try:
        if argv[:1] != ["run"] or "--" not in argv:
            raise target.Refuse("usage", USAGE)
        i = argv.index("--")
        flag = argv[1:i].count("--base")
        opts = [a for a in argv[1:i] if a != "--base"]
        if flag > 1 or len(opts) != 6 or opts[0::2] != ["--run", "--id", "--test"] or i == len(argv) - 1:
            raise target.Refuse("usage", USAGE)
        old = target.catch_stop()
        out = run(opts[1], opts[3], opts[5], argv[i + 1:], b"" if flag else (stdin or sys.stdin.buffer).read(), bool(flag))
        rc = 0
    except target.Refuse as r:
        out, rc = {"status": "refuse", "reason": r.reason}, 1
    except (KeyboardInterrupt, SystemExit):  # target.stop: cleanup has run; the skill reads stdout, so say why there is no result
        out, rc = {"status": "refuse", "reason": "interrupted"}, 143
    except (OSError, KeyError, ValueError, TypeError) as e:
        out, rc = {"status": "refuse", "reason": "internal-error", "detail": type(e).__name__}, 1
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    print(json.dumps({k: v for k, v in out.items() if k in ("status", "reason", "detail", "id", "outcome", "exit")},
                     sort_keys=True))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
