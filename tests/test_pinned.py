"""The pinned tree, the checkout difference and the review basis (gh#48), through the run-directory contract."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import paths  # noqa: F401

import gitfix  # noqa: E402
import ledger  # noqa: E402
import report  # noqa: E402
import target  # noqa: E402
import test_fix as tfix  # noqa: E402
import test_post as tpost  # noqa: E402  (module imports: their test classes are not collected twice)
import test_target as tt  # noqa: E402

cli = gitfix.cli


def load(run, name="target.json"):
    with open(os.path.join(run, name), encoding="utf-8") as fh:
        return json.load(fh)


def difference(run):
    """{path: tag} from the difference file target.json names."""
    tj = load(run)
    with open(tj["difference"], encoding="utf-8") as fh:
        d = json.load(fh)
    return {e["path"]: e["tag"] for e in d["paths"]}


def raw(repo, *args):
    return subprocess.run(["git"] + list(args), cwd=repo, env=gitfix.env(), stdout=subprocess.PIPE, check=True).stdout


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def snapshot(repo):
    """HEAD, every ref, the index file and the working tree, as bytes."""
    gd = raw(repo, "rev-parse", "--absolute-git-dir").decode().strip()
    index = os.path.join(repo, raw(repo, "rev-parse", "--git-path", "index").decode().strip())
    out = {"HEAD": read(os.path.join(gd, "HEAD")), "refs": raw(repo, "for-each-ref", "--format=%(refname) %(objectname)"),
           "index": read(index) if os.path.exists(index) else None}
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            p = os.path.join(root, f)
            out["wt:" + os.path.relpath(p, repo)] = os.readlink(p) if os.path.islink(p) else read(p)
    return out


def write(repo, rel, data):
    p = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())


class PRDifference(tt.PRWorld):
    """The checkout sits on main; the PR head is not checked out."""

    def test_synced_checkout_records_exactly_the_differing_paths(self):
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tj = load(out["run"])
        self.assertEqual(difference(out["run"]), {"src/cfg.py": "modified", "src/" + tt.CANARY_NAME + ".py": "absent-in-checkout",
                                                  "src/other.py": "untracked"})  # main moved on past the PR's base
        self.assertEqual(tj["pinned_tree"], self.git("rev-parse", self.pr + "^{tree}"))
        self.assertEqual((tj["pinned_head"], tj["checkout_head"], tj["difference_count"]),
                         (self.pr, self.git("rev-parse", "HEAD"), 3))
        self.assertEqual(os.path.dirname(tj["difference"]), out["run"])  # the list lives in the run directory

    def test_local_work_joins_the_difference_and_ignored_files_do_not(self):
        write(self.repo, "local.txt", "mine\n")
        write(self.repo, "debug.log", "noise\n")
        write(self.repo, ".git/info/exclude", "*.log\n")
        write(self.repo, "src/" + tt.CANARY_NAME + ".py", "x = 1\n")  # untracked here, at the PR head: present, so not absent
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        self.assertEqual(difference(out["run"]), {"src/cfg.py": "modified", "local.txt": "untracked",
                                                  "src/other.py": "untracked",  # tracked here, absent at the PR head
                                                  "src/" + tt.CANARY_NAME + ".py": "modified"})


class InPlace(tt.Base):
    """staged a.py, unstaged b.py, deleted c.py, untracked u.py, ignored x.log."""

    def setUp(self):
        super().setUp()
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n", "b.py": "b = 1\n", "c.py": "c = 1\n", "d.py": "d = 1\n",
                                  ".gitignore": "*.log\n"}, "base")
        write(self.repo, "a.py", "a = 2\n")
        self.git("add", "a.py")
        write(self.repo, "b.py", "b = 2\n")
        os.remove(os.path.join(self.repo, "c.py"))
        write(self.repo, "u.py", "u = 1\n")
        write(self.repo, "x.log", "log\n")

    def pin(self, *args):
        rc, out = tt.call(list(args), self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        return out["run"], load(out["run"])

    def blob(self, tree, path):
        return raw(self.repo, "cat-file", "blob", "%s:%s" % (tree, path))

    def test_staged_pins_the_index_and_records_worktree_edits(self):
        run, tj = self.pin("--staged")
        self.assertEqual(difference(run), {"b.py": "modified", "c.py": "absent-in-checkout", "u.py": "untracked"})
        self.assertEqual((self.blob(tj["pinned_tree"], "a.py"), self.blob(tj["pinned_tree"], "b.py")), (b"a = 2\n", b"b = 1\n"))
        self.assertIsNone(tj["pinned_head"])
        self.assertEqual(tj["checkout_head"], self.git("rev-parse", "HEAD"))

    def test_every_other_in_place_kind_pins_the_whole_checkout(self):
        for args in (["--unstaged"], [], ["b.py"], ["--repo"]):
            with self.subTest(args=args):
                run, tj = self.pin(*args)
                self.assertEqual(difference(run), {})
                names = raw(self.repo, "ls-tree", "--name-only", tj["pinned_tree"]).decode().split("\n")
                self.assertEqual(sorted(n for n in names if n), [".gitignore", "a.py", "b.py", "d.py", "u.py"])
                self.assertEqual([self.blob(tj["pinned_tree"], n) for n in ("a.py", "b.py", "u.py")],
                                 [b"a = 2\n", b"b = 2\n", b"u = 1\n"])

    def test_every_reviewed_file_is_in_the_pinned_tree(self):
        for args in (["--staged"], ["--unstaged"], [], ["b.py"], ["--repo"]):
            with self.subTest(args=args):
                run, tj = self.pin(*args)
                names = set(raw(self.repo, "ls-tree", "-r", "--name-only", tj["pinned_tree"]).decode().split("\n"))
                self.assertLessEqual(set(tj["included"]) - {"c.py"}, names)  # c.py is reviewed as a deletion

    def test_a_hidden_swap_of_a_file_for_a_link_inside_the_checkout_is_modified(self):
        os.symlink("a.py", os.path.join(self.repo, "kept.py"))
        self.git("add", "kept.py")
        self.git("commit", "-q", "-m", "a tracked link")  # takes the staged a.py too
        os.remove(os.path.join(self.repo, "d.py"))
        for flag in ("--assume-unchanged", "--skip-worktree"):
            self.git("update-index", flag, "d.py")
            if not os.path.lexists(os.path.join(self.repo, "d.py")):
                os.symlink("a.py", os.path.join(self.repo, "d.py"))
            for args in (["HEAD^!"], ["--staged"], ["--unstaged"]):
                with self.subTest(flag=flag, args=args):
                    if args == ["--staged"]:
                        write(self.repo, "a.py", "a = 3\n")
                        self.git("add", "a.py")
                    run, tj = self.pin(*args)
                    diff = difference(run)
                    self.assertEqual(diff.get("d.py"), None if args == ["--unstaged"] else "modified")
                    self.assertNotIn("kept.py", diff)
                    if args == ["--unstaged"]:  # the link itself is pinned
                        self.assertEqual(self.blob(tj["pinned_tree"], "d.py"), b"a.py")
            self.git("update-index", flag.replace("--", "--no-"), "d.py")

    def test_pinning_in_place_leaves_the_checkout_byte_identical(self):
        t = os.stat(os.path.join(self.repo, "d.py")).st_mtime
        os.utime(os.path.join(self.repo, "d.py"), (t + 7, t + 7))  # stat-dirty, same bytes: a refresh would rewrite the index
        before = snapshot(self.repo)
        for args in (["--staged"], ["--unstaged"], [], ["b.py"], ["--repo"]):
            with self.subTest(args=args):
                self.pin(*args)
                self.assertEqual(snapshot(self.repo), before)


class Conflict(tt.Base):
    """A merge stopped on a conflict in m.py; s.py is staged on top."""

    def setUp(self):
        super().setUp()
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"m.py": "m = 0\n", "s.py": "s = 0\n"}, "base")
        self.git("checkout", "-q", "-b", "side")
        gitfix.commit(self.repo, {"m.py": "m = 1\n"}, "side")
        self.git("checkout", "-q", "main")
        gitfix.commit(self.repo, {"m.py": "m = 2\n"}, "main")
        subprocess.run(["git", "merge", "-q", "side"], cwd=self.repo, env=gitfix.env(), stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        write(self.repo, "s.py", "s = 1\n")
        self.git("add", "s.py")

    def test_a_conflicted_file_that_is_gone_from_disk_is_no_difference(self):  # the pinned tree lacks it too
        os.remove(os.path.join(self.repo, "m.py"))
        for args, want in (([], {}), (["--unstaged"], {}), (["--staged"], {})):
            with self.subTest(args=args):
                rc, out = tt.call(args, self.repo, self.tmp)
                self.assertEqual((rc, out["status"]), (0, "ok"), out)
                self.assertEqual(difference(out["run"]), want)

    def test_an_unmerged_path_stays_out_of_a_staged_pin_and_in_the_difference(self):
        rc, out = tt.call(["--staged"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tj = load(out["run"])
        self.assertEqual(raw(self.repo, "cat-file", "blob", tj["pinned_tree"] + ":s.py"), b"s = 1\n")
        self.assertNotIn(b"m.py", raw(self.repo, "ls-tree", "--name-only", tj["pinned_tree"]))
        self.assertEqual(difference(out["run"]), {"m.py": "modified"})

    def test_a_conflicted_file_over_the_size_cap_does_not_refuse_the_review(self):
        write(self.repo, "m.py", "m = 3\n" + "#" * target.MAX_FILE)
        write(self.repo, "s.py", "s = 2\n")
        for args in ([], ["--unstaged"]):
            with self.subTest(args=args):
                rc, out = tt.call(args, self.repo, self.tmp)
                self.assertEqual((rc, out["status"]), (0, "ok"), out)
                self.assertEqual(difference(out["run"])["m.py"], "modified")

    def test_a_worktree_pin_takes_the_conflicted_file_as_it_is_on_disk(self):
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tree = load(out["run"])["pinned_tree"]
        self.assertIn(b"<<<<<<<", raw(self.repo, "cat-file", "blob", tree + ":m.py"))
        self.assertEqual(difference(out["run"]), {})


class RangeDifference(tt.Base):
    """The checkout on main reviews main..feat; feat leaves b.py and c.py alone."""

    def test_uncommitted_and_staged_edits_to_an_unchanged_file_are_modified(self):
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "a = 0\n", "b.py": "b = 0\n", "c.py": "c = 0\n"}, "base")
        self.git("checkout", "-q", "-b", "feat")
        gitfix.commit(self.repo, {"a.py": "a = 1\n"}, "feat")
        self.git("checkout", "-q", "main")
        self.git("remote", "add", "origin", self.repo)  # gh#49: its default-branch tip is this main, so it is synced
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")  # the remote behind it
        write(self.repo, "b.py", "b = 1\n")
        write(self.repo, "c.py", "c = 1\n")
        self.git("add", "c.py")
        write(self.repo, "c.py", "c = 0\n")  # staged only: the working file is back to the pinned bytes
        rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        self.assertEqual(difference(out["run"]), {"a.py": "modified", "b.py": "modified"})


    def test_a_path_behind_a_link_of_the_worktree_that_lanes_read_is_skipped(self):  # the head is in a second worktree
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n", "dir/file.py": "x = 1\n"}, "base")
        self.git("remote", "add", "origin", self.repo)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        wt, out_dir = os.path.join(self.tmp, "wt"), os.path.join(self.tmp, "out")
        self.git("worktree", "add", "-q", "-b", "feat", wt)
        write(out_dir, "file.py", "OUTSIDE = 1\n")
        shutil.rmtree(os.path.join(wt, "dir"))
        os.symlink(out_dir, os.path.join(wt, "dir"))
        gitfix.commit(wt, {"a.py": "a = 2\n"}, "edit")
        gitfix.run(["git", "add", "-A"], wt)
        gitfix.run(["git", "commit", "-q", "-m", "link"], wt)
        rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        self.assertEqual(load(out["run"])["root"], wt)
        self.assertEqual(cli("ledger.py", ["build", "--run", out["run"]], self.repo, self.tmp)[0], 0)
        with open(os.path.join(out["run"], "ledger.json"), encoding="utf-8") as fh:
            self.assertIn({"path": "dir/file.py", "reason": "symlink"}, json.load(fh)["tree"]["skipped"])


class Filters(tt.Base):
    """A clean filter that leaves a marker when it runs."""

    def setUp(self):
        super().setUp()
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        self.marker = os.path.join(self.tmp, "filter-ran")
        self.git("config", "filter.spy.clean", "touch '%s'; tr a-z A-Z" % self.marker)
        self.git("config", "filter.spy.smudge", "cat")
        gitfix.commit(self.repo, {".gitattributes": "*.dat filter=spy text\n", "lib.dat": "abc\n", "keep.py": "k = 1\n",
                                  "old.dat": "def\n", "big.dat": "g" * 40 + "\n"}, "base")  # stored: DEF, GGG..
        for n in ("old.dat", "big.dat"):  # older than the index, so git's racy check never rereads them
            os.utime(os.path.join(self.repo, n), (1_600_000_000, 1_600_000_000))
        self.git("update-index", "-q", "--refresh")
        write(self.repo, "lib.dat", b"edited bytes\r\n")
        write(self.repo, "new.dat", b"fresh\n")
        t = os.stat(os.path.join(self.repo, "keep.py")).st_mtime
        os.utime(os.path.join(self.repo, "keep.py"), (t + 7, t + 7))
        if os.path.exists(self.marker):
            os.remove(self.marker)

    def test_worktree_pin_stores_raw_bytes_and_runs_no_filter(self):
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tree = load(out["run"])["pinned_tree"]
        self.assertEqual(raw(self.repo, "cat-file", "blob", tree + ":lib.dat"), b"edited bytes\r\n")
        self.assertEqual(raw(self.repo, "cat-file", "blob", tree + ":new.dat"), b"fresh\n")
        self.assertFalse(os.path.exists(self.marker), "a clean filter ran")

    def test_an_unedited_filtered_file_enters_the_pinned_tree_as_it_is_on_disk(self):
        for args in (["--unstaged"], [], ["keep.py"], ["--repo"]):
            with self.subTest(args=args), mock.patch.object(target, "MAX_FILE", 30):  # big.dat is over it
                rc, out = tt.call(args, self.repo, self.tmp)
                self.assertEqual((rc, out["status"]), (0, "ok"), out)
                tree = load(out["run"])["pinned_tree"]
                self.assertEqual(raw(self.repo, "cat-file", "blob", tree + ":old.dat"), b"def\n")  # not the stored DEF
                self.assertEqual(difference(out["run"]), {"big.dat": "modified"})  # too large to hash: it differs


def _c_utf8():
    try:
        out = subprocess.run(["locale", "-a"], stdout=subprocess.PIPE, check=True).stdout.decode("ascii", "replace")
    except (OSError, subprocess.CalledProcessError):
        return False
    return any(n.lower().replace("-", "") == "c.utf8" for n in out.split())


def spied_runs(repo):
    """argv/env of every git subprocess target._env(repo) starts, with a fresh filter cache."""
    calls = []
    real = subprocess.run

    def spy(argv, *a, **kw):
        calls.append((argv, kw.get("env") or {}))
        return real(argv, *a, **kw)
    with mock.patch.dict(target._NO_FILTERS, clear=True), mock.patch.object(target.subprocess, "run", spy):
        target._env(repo)
    return calls


class AmbiguousRef(tt.Base):
    """The ambiguous-ref decision reads git's message, which gettext translates (review-code-ed7m)."""

    def test_the_decision_does_not_depend_on_the_message_language(self):
        repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(repo, {"a": "a\n"}, "base")
        real = subprocess.run
        seen = []

        def spy(argv, *a, **kw):
            env = kw.get("env") or {}
            seen.append((argv, env))
            if "--verify" in argv:  # a translated git: English only when the call forces the C locale
                msg = b"fatal: ambiguous argument\n" if env.get("LC_ALL") == "C" else b"fatal: mehrdeutiges Argument\n"
                return subprocess.CompletedProcess(argv, 128, b"", msg)
            return real(argv, *a, **kw)
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8"}), mock.patch.dict(target._NO_FILTERS, clear=True), \
                mock.patch.object(target.subprocess, "run", spy):
            with self.assertRaises(target.Refuse) as cm:
                target._commit_id("x", repo)
        self.assertEqual(cm.exception.reason, "ambiguous-ref")
        cfg = [e for argv, e in seen if "config" in argv]  # the filter config read keeps the caller's locale
        self.assertTrue(cfg and all(e.get("LC_ALL") == "de_DE.UTF-8" for e in cfg), cfg)


class FilterRead(tt.Base):
    """Locale-free pin of review-code-215w: the filter config is listed, never matched by a regex (git's `.` skips an
    invalid byte in a UTF-8 locale)."""

    def test_the_config_read_lists_and_does_not_match_a_regex(self):
        repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        argvs = [argv for argv, _ in spied_runs(repo) if "config" in argv]
        self.assertEqual(len(argvs), 1, argvs)
        self.assertIn("--list", argvs[0])
        self.assertNotIn("--get-regexp", argvs[0])


@unittest.skipUnless(_c_utf8(), "no C.UTF-8 locale in `locale -a`: git falls back to C there, where the regex `.` "
                                "matches the 0xff byte, so this test cannot tell the old --get-regexp read from --list "
                                "(FilterRead discriminates without a locale)")
class FilterNames(tt.Base):
    """A driver whose name holds a non-UTF-8 byte, a dot or an uppercase letter is blanked too (review-code-215w): in a
    UTF-8 locale git's config regex `.` never matched the 0xff byte, so that driver ran."""

    def test_no_driver_runs_whatever_its_name(self):
        for name in (b"d\xffx", b"Up.Dot"):
            for kind, tail in (("clean", "cat"), ("smudge", "cat"), ("process", "exit 1")):
                with self.subTest(name=name, kind=kind), mock.patch.dict(os.environ, {"LC_ALL": "C.UTF-8"}):
                    tmp = tempfile.mkdtemp(dir=self.tmp)
                    repo = gitfix.make_repo(os.path.join(tmp, "repo"))
                    gitfix.commit(repo, {".gitattributes": b"*.dat filter=" + name + b"\n", "a.dat": "a\n", "b.dat": "b\n"},
                                  "base")
                    gitfix.commit(repo, {"a.dat": "a 2\n"}, "two")
                    write(repo, "a.dat", b"staged\n")
                    gitfix.run(["git", "add", "a.dat"], repo)  # before the driver exists: --staged has a change
                    marker = os.path.join(tmp, "ran")
                    subprocess.run([b"git", b"config", b"filter." + name + b"." + kind.encode(),
                                    ("touch '%s'; %s" % (marker, tail)).encode()], cwd=repo, env=gitfix.env(), check=True)
                    write(repo, "a.dat", b"edited\n")
                    t = os.stat(os.path.join(repo, "b.dat")).st_mtime
                    os.utime(os.path.join(repo, "b.dat"), (t + 7, t + 7))  # stat-dirty: git rereads it through the filter
                    for args in ([], ["--unstaged"], ["--staged"], ["--repo"], ["a.dat"], ["HEAD~1"]):
                        rc, out = tt.call(args, repo, tmp)
                        self.assertEqual((rc, out["status"]), (0, "ok"), (args, out))
                        self.assertFalse(os.path.exists(marker), "a %s driver ran on %s" % (kind, args))
                    os.remove(os.path.join(repo, "b.dat"))
                    with gitfix.isolated(tmp):
                        target._run(["checkout", "--", "b.dat"], repo)  # the smudge path: git writes a working file
                    self.assertFalse(os.path.exists(marker), "a %s driver ran on checkout" % kind)


class NoFilterInAnyScript(tfix.Base):
    """Clean-only, smudge-only and process-only spy drivers, configured after the commits, on stat-dirty files: no
    script runs one (rooc), the in-place apply, the head checkout and the restore from HEAD included."""
    base_files = dict(tfix.BASE, **{".gitattributes": "*.c filter=c\n*.s filter=s\n*.p filter=p\n",
                                    "x.c": "c\n", "x.s": "s\n", "x.p": "p\n"})
    feat_files = {"src/calc.py": tfix.FEAT, "x.c": "c 2\n", "x.s": "s 2\n", "x.p": "p 2\n"}

    def setUp(self):
        super().setUp()
        self.marks = {k: os.path.join(self.tmp, "ran-" + k) for k in ("clean", "smudge", "process", "late")}
        for drv, key, tail in (("c", "clean", "cat"), ("s", "smudge", "cat"), ("p", "process", "exit 1")):
            self.git("config", "filter.%s.%s" % (drv, key), "touch '%s'; %s" % (self.marks[key], tail))
        for n in ("x.c", "x.s", "x.p"):
            t = os.stat(os.path.join(self.repo, n)).st_mtime
            os.utime(os.path.join(self.repo, n), (t + 7, t + 7))

    def check(self, step):
        self.assertEqual([k for k, m in sorted(self.marks.items()) if os.path.exists(m)], [], step)

    def test_no_script_runs_a_filter(self):
        run, fid = self.ready()  # target.py on main..feat, ledger build and trust, report ingest and verdicts
        self.check("target, ledger, report")
        late = ("import subprocess; subprocess.run(['git', 'config', 'filter.late.clean', %r]); "
                "open('.git/info/attributes', 'a').write('x.c filter=late\\n')" % ("touch '%s'; cat" % self.marks["late"]))
        words = [sys.executable, "-B", "-c", "import sys; sys.path.insert(0, 'src'); import calc; open('x.s', 'w').write('t\\n'); "
                 + late]
        self.go(run, words)  # the tests change x.s, which fix.py restores from HEAD, and define a filter fix.py must not run
        self.check("fix plan and baseline")
        seal = self.begin(run)[2]["seal"]
        self.edit("src/calc.py", tfix.QUOTE, "return a + b")
        self.assertEqual(self.finish(run, seal)[2]["outcome"], "fixed")
        self.report(run)
        self.assertEqual(cli("report.py", ["render", "--run", run], self.repo, self.tmp)[0], 0)
        self.check("fix begin, finish and report, report render")
        src = "import sys\nprint('REPRO-F-0123456789')\nsys.exit(1)\n"
        rc, out, err = cli("repro.py", ["run", "--run", run, "--id", "F-0123456789", "--test", "t.py", "--",
                                        sys.executable, "t.py"], self.repo, self.tmp, src.encode())
        self.assertEqual(json.loads(out)["outcome"], "reproduced", out + err)
        self.check("repro on the head")
        write(self.repo, "x.c", "c 3\n")
        run = self.pin("--unstaged")
        rc, out, err = cli("repro.py", ["run", "--run", run, "--id", "F-0123456789", "--test", "t.py", "--",
                                        sys.executable, "t.py"], self.repo, self.tmp, src.encode())
        self.assertEqual(json.loads(out)["outcome"], "reproduced", out + err)
        self.check("target in place and repro with its apply")


class LineBreaks(tt.Base):
    def test_a_repository_path_with_lf_pins_raw_bytes(self):
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "re\npo"))  # the run directory sits under it too
        os.symlink("a.py", os.path.join(self.repo, "ln"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n", "b.py": "b = 1\n"}, "base")
        self.git("add", "ln")
        self.git("commit", "-q", "-m", "link")
        write(self.repo, "a.py", "a = 2\n")
        write(self.repo, "n\nl\r", "n = 1\n")
        write(self.repo, 'q"b\\s', "q = 1\n")
        os.remove(os.path.join(self.repo, "ln"))
        os.symlink("b.py", os.path.join(self.repo, "ln"))
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tree = load(out["run"])["pinned_tree"]
        self.assertEqual([raw(self.repo, "cat-file", "blob", tree + ":" + n) for n in ("a.py", "n\nl\r", 'q"b\\s', "ln")],
                         [b"a = 2\n", b"n = 1\n", b"q = 1\n", b"b.py"])


class FileMode(tt.Base):
    def test_without_core_filemode_the_index_mode_wins_and_new_files_are_not_executable(self):
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        write(self.repo, "x.sh", "x\n")
        os.chmod(os.path.join(self.repo, "x.sh"), 0o755)
        gitfix.commit(self.repo, {"p.txt": "p\n"}, "base")
        self.git("add", "x.sh")
        self.git("commit", "-q", "-m", "x")
        self.git("config", "core.fileMode", "false")
        for n, m in (("x.sh", 0o644), ("p.txt", 0o755)):
            write(self.repo, n, "edited\n")
            os.chmod(os.path.join(self.repo, n), m)
        write(self.repo, "u.sh", "u\n")
        os.chmod(os.path.join(self.repo, "u.sh"), 0o755)
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tree = load(out["run"])["pinned_tree"]
        modes = {n: raw(self.repo, "ls-tree", tree, n).split(b" ")[0] for n in ("x.sh", "p.txt", "u.sh")}
        self.assertEqual(modes, {"x.sh": b"100755", "p.txt": b"100644", "u.sh": b"100644"})
        self.assertEqual(raw(self.repo, "cat-file", "blob", tree + ":x.sh"), b"edited\n")


    def test_an_unedited_filtered_executable_keeps_its_index_mode(self):  # review-code-4dw7
        """The raw diff lists only edits, so an unedited filtered file's mode must come from the index."""
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        self.git("config", "filter.up.clean", "tr a-z A-Z")
        self.git("config", "filter.up.smudge", "cat")
        gitfix.commit(self.repo, {".gitattributes": "*.dat filter=up\n", "a.py": "a = 1\n"}, "base")
        write(self.repo, "run.dat", "abc\n")
        os.chmod(os.path.join(self.repo, "run.dat"), 0o755)
        self.git("add", "run.dat")
        self.git("commit", "-q", "-m", "x")
        self.git("config", "core.fileMode", "false")
        os.utime(os.path.join(self.repo, "run.dat"), (1_600_000_000, 1_600_000_000))  # older than the index: never reread
        self.git("update-index", "-q", "--refresh")
        write(self.repo, "a.py", "a = 2\n")
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tree = load(out["run"])["pinned_tree"]
        self.assertEqual(raw(self.repo, "ls-tree", tree, "run.dat").split(b" ")[0], b"100755")
        self.assertEqual(raw(self.repo, "cat-file", "blob", tree + ":run.dat"), b"abc\n")  # on disk, not the stored ABC


class RacyIndex(tt.Base):
    def test_an_edit_racily_clean_against_the_index_enters_the_pinned_tree(self):
        """Same size, mtime and inode as its index entry, which is as new as the index file: only git's racy check,
        keyed on the index file's mtime, finds the edit, so the index copy must keep that mtime (jd4i)."""
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        self.git("config", "core.trustctime", "false")  # rewriting the file moves ctime, which would flag it anyway
        a, t = os.path.join(self.repo, "a.py"), 1_600_000_000_123_456_789
        write(self.repo, "a.py", "a = 1\n")
        os.utime(a, ns=(t, t))
        gitfix.commit(self.repo, {"b.py": "b = 1\n"}, "base")
        self.git("add", "a.py")
        self.git("commit", "-q", "-m", "a")
        write(self.repo, "a.py", "a = 2\n")  # in place: the inode stays
        os.utime(a, ns=(t, t))
        os.utime(os.path.join(self.repo, ".git", "index"), ns=(t, t))  # last: no git call may rewrite the index after it
        rc, out = tt.call(["--unstaged"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        self.assertEqual(raw(self.repo, "cat-file", "blob", load(out["run"])["pinned_tree"] + ":a.py"), b"a = 2\n")


class Symlinks(tt.Base):
    def test_an_edited_symlink_enters_the_tree_as_a_link(self):
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        os.symlink("a.py", os.path.join(self.repo, "ln"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n", "b.py": "b = 1\n"}, "base")
        self.git("add", "ln")
        self.git("commit", "-q", "-m", "link")
        os.remove(os.path.join(self.repo, "ln"))
        os.symlink("b.py", os.path.join(self.repo, "ln"))
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        tree = load(out["run"])["pinned_tree"]
        self.assertEqual(raw(self.repo, "ls-tree", tree, "ln").split(b" ")[0], b"120000")
        self.assertEqual(raw(self.repo, "cat-file", "blob", tree + ":ln"), b"b.py")

    def test_a_tracked_link_to_the_top_folder_stays_inside(self):
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n", "plugins/b.py": "b = 1\n"}, "base")
        os.symlink("..", os.path.join(self.repo, "plugins", "self"))
        self.git("add", "plugins/self")
        self.git("commit", "-q", "-m", "link")
        write(self.repo, "a.py", "a = 2\n")
        rc, out = tt.call(["--unstaged"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        self.assertEqual(difference(out["run"]), {})

    def test_a_tracked_folder_replaced_by_a_link_gives_no_outside_text(self):  # each reader of the checkout: pin, symbols, git grep
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "def marker_symbol():\n    return 1\n", "dir/file.py": "def inner():\n    pass\n",
                                  "dir/reg.txt": "r\n", "svc/one.py": "x = 1\n", "svc/two.py": "x = 1\n"}, "base")
        out_dir = os.path.join(self.tmp, "out")
        write(out_dir, "file.py", "def OUTSIDE_NAME(): pass\n# marker_symbol OUTSIDE_LINE\n")
        write(out_dir, "reg.txt", "svc/one.py OUTSIDE_LINE svc/two.py\n")
        shutil.rmtree(os.path.join(self.repo, "dir"))
        os.symlink(out_dir, os.path.join(self.repo, "dir"))
        write(self.repo, "a.py", "def marker_symbol():\n    return 2\n")
        write(self.repo, "svc/three.py", "x = 1\n")
        for args in (["."], [], ["--unstaged"]):
            with self.subTest(args=args):
                rc, out = tt.call(args, self.repo, self.tmp)
                self.assertEqual((rc, out["status"]), (0, "ok"), out)
                self.assertNotIn(b"dir/file.py", raw(self.repo, "ls-tree", "-r", "--name-only", load(out["run"])["pinned_tree"]))
                rc, text, err = cli("ledger.py", ["build", "--run", out["run"]], self.repo, self.tmp)
                self.assertEqual(rc, 0, text + err)
                for root, _, names in os.walk(out["run"]):
                    for n in names:
                        self.assertNotIn(b"OUTSIDE", read(os.path.join(root, n)), os.path.join(root, n))

    def test_no_git_state_lets_the_file_behind_a_linked_folder_in(self):  # git tags these paths modified or U, not deleted
        for state in ("deleted", "assume-unchanged", "skip-worktree", "delete-conflict", "content-conflict", "hidden, no filter"):
            self.repo = gitfix.make_repo(os.path.join(self.tmp, state))
            gitfix.commit(self.repo, {"a.py": "a = 1\n", "dir/file.py": "x = 1\n", "f.py": "f = 1\n", ".gitattributes": "dir/*.py filter=up\n"}, "base")
            gitfix.commit(self.repo, {"b.py": "b = 1\n"}, "more")
            if state.endswith("conflict"):
                self.git("checkout", "-q", "-b", "side")
                gitfix.commit(self.repo, {"dir/file.py": "x = 2\n"}, "side")
                self.git("checkout", "-q", "-")
                if state == "delete-conflict":
                    self.git("rm", "-q", "dir/file.py")
                    self.git("commit", "-q", "-m", "gone")
                else:
                    gitfix.commit(self.repo, {"dir/file.py": "x = 3\n"}, "main")
                with self.assertRaises(Exception):
                    self.git("merge", "-q", "side")
            elif state != "deleted":
                if "no filter" not in state:
                    self.git("config", "filter.up.clean", "cat")
                self.git("update-index", "--skip-worktree" if "no filter" in state else "--" + state, "dir/file.py", "f.py")
            shutil.rmtree(os.path.join(self.repo, "dir"))
            out_dir = os.path.join(self.tmp, state + "-out")
            write(out_dir, "file.py", "OUTSIDE = 1\n")
            os.symlink(out_dir, os.path.join(self.repo, "dir"))
            os.remove(os.path.join(self.repo, "f.py"))
            os.symlink(os.path.join(out_dir, "file.py"), os.path.join(self.repo, "f.py"))
            write(self.repo, "a.py", "a = 2\n")
            for args in (["."], [], ["--unstaged"], ["a.py"], ["HEAD~1..HEAD"]):
                with self.subTest(state=state, args=args):
                    rc, out = tt.call(args, self.repo, self.tmp)
                    self.assertEqual((rc, out["status"]), (0, "ok"), out)
                    tree = load(out["run"])["pinned_tree"]
                    self.assertNotIn(b"OUTSIDE", b"".join(raw(self.repo, "cat-file", "blob", e.split()[2].decode()) for e in
                                                          raw(self.repo, "ls-tree", "-r", tree).splitlines() if b"160000" not in e))
                    self.assertNotIn(b"OUTSIDE", read(os.path.join(out["run"], "change.diff")))
                    listed = read(os.path.join(out["run"], "difference.txt")).split(b"\n")  # else a lane reads it at the root
                    self.assertLessEqual({b"dir/file.py", b"f.py"}, set(listed))
                    if state == "deleted" and not args:
                        self.assertEqual(cli("ledger.py", ["build", "--run", out["run"]], self.repo, self.tmp)[0], 0)
                        with open(os.path.join(out["run"], "ledger.json"), encoding="utf-8") as fh:
                            self.assertIn({"path": "dir/file.py", "reason": "symlink"}, json.load(fh)["tree"]["skipped"])


def starts(path):
    """argv of every git process start recorded in a GIT_TRACE2_EVENT file."""
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:  # a non-UTF-8 file name sits raw in the trace
        return [e["argv"] for e in map(json.loads, fh) if e.get("event") == "start" and os.path.basename(e["argv"][0]) == "git"]


class StartsNonUtf8(tt.Base):
    """review-code-s2qi: a git process that names a non-UTF-8 file sits raw in the trace; reading it must not raise."""

    def test_a_trace_holding_a_non_utf8_file_name_is_read(self):
        repo = gitfix.make_repo(os.path.join(self.tmp, "r"))
        name = b"bad\xff.py"
        try:
            with open(os.path.join(os.fsencode(repo), name), "w"):
                pass
        except OSError as e:  # APFS and some mounts refuse the name: nothing to test there
            self.skipTest("the system refuses a non-UTF-8 file name: %s" % e)
        log = os.path.join(self.tmp, "trace.json")
        gitfix.run(["git", "add", "--", name], repo, dict(gitfix._env(), GIT_TRACE2_EVENT=log))
        self.assertIn(os.fsdecode(name), [a for argv in starts(log) for a in argv])


class ProcessCount(tt.Base):
    def count(self, n, filtered=0):
        """n edited files; with filtered, a configured driver and that many unedited files it filters."""
        repo = gitfix.make_repo(os.path.join(self.tmp, "r%d-%d" % (n, filtered)))
        if filtered:
            gitfix.run(["git", "config", "filter.up.clean", "tr a-z A-Z"], repo)
        files = dict({"m%02d.py" % i: "v = 0\n" for i in range(n)}, **{"f%02d.dat" % i: "f\n" for i in range(filtered)})
        gitfix.commit(repo, dict(files, **{".gitattributes": "*.dat filter=up\n"} if filtered else {}), "base")
        for i in range(n):
            write(repo, "m%02d.py" % i, "v = 1\n")
        log = os.path.join(self.tmp, "trace%d-%d.json" % (n, filtered))
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            rc, out = tt.call([], repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        return starts(log)

    def test_pin_and_difference_run_a_fixed_number_of_git_processes(self):
        three, thirty = self.count(3), self.count(30)
        self.assertEqual(len(three), len(thirty))
        for argv in (three, thirty):
            self.assertEqual(sum(1 for a in argv if "hash-object" in a and "--stdin-paths" in a and "--no-filters" in a), 1)
            self.assertEqual(sum(1 for a in argv if "update-index" in a and "--index-info" in a), 1)
            self.assertEqual(sum(1 for a in argv if "ls-files" in a and "--others" in a), 1)
            self.assertEqual(sum(1 for a in argv if "diff" in a and "--raw" in a), 1)
            self.assertEqual(sum(1 for a in argv if "config" in a and "core.fileMode" in a), 1)
            self.assertEqual([a for a in argv if "check-attr" in a], [])  # no driver configured: no attribute read

    def untracked(self, n):
        repo = gitfix.make_repo(os.path.join(self.tmp, "u%d" % n))
        gitfix.commit(repo, {"t.py": "t = 0\n"}, "base")
        for i in range(n):
            write(repo, "u%02d.py" % i, "u = %d\n" % i)
        log = os.path.join(self.tmp, "trace-u%d.json" % n)
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            rc, out = tt.call(["--unstaged"], repo, self.tmp)
        self.assertEqual((rc, out["status"], out["untracked_count"]), (0, "ok", n), out)
        with open(os.path.join(out["run"], "change.diff"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().count("new file mode"), n)
        return starts(log)

    def test_untracked_files_reach_the_change_diff_in_a_fixed_number_of_git_processes(self):
        three, thirty = self.untracked(3), self.untracked(30)
        self.assertEqual(len(three), len(thirty))
        self.assertEqual([a for a in three + thirty if "--no-index" in a], [])

    def test_a_path_target_lists_untracked_files_once(self):
        repo = gitfix.make_repo(os.path.join(self.tmp, "p"))
        gitfix.commit(repo, {"d/a.py": "a = 0\n", "da.py": "x = 0\n"}, "base")
        for n in ("d/new.py", "dz.py", "top.py"):
            write(repo, n, "n = 1\n")
        log = os.path.join(self.tmp, "trace-path.json")
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            rc, out = tt.call(["d"], repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        self.assertEqual(sum(1 for a in starts(log) if "ls-files" in a and "--others" in a), 1)
        tj = load(out["run"])
        self.assertEqual((tj["included"], tj["untracked"]), (["d/a.py", "d/new.py"], ["d/new.py"]))  # not dz.py
        names = set(raw(repo, "ls-tree", "-r", "--name-only", tj["pinned_tree"]).decode().split("\n"))
        self.assertLessEqual({"d/new.py", "dz.py", "top.py"}, names)  # the pin still takes the whole checkout
        rc, out = tt.call([".."], os.path.join(repo, "d"), self.tmp)  # a path target naming the top: its spec is "."
        self.assertEqual((out["kind"], load(out["run"])["untracked"]), ("path", ["d/new.py", "dz.py", "top.py"]))

    def test_unedited_filtered_files_cost_a_fixed_number_of_git_processes(self):
        three, thirty = self.count(3, 3), self.count(3, 30)
        self.assertEqual(len(three), len(thirty))
        for argv in (three, thirty):
            self.assertEqual(sum(1 for a in argv if "check-attr" in a and "--stdin" in a), 1)
            self.assertEqual(sum(1 for a in argv if "hash-object" in a and "--stdin-paths" in a), 1)


class UntrackedDiff(tt.Base):
    def test_untracked_sections_match_git_diff_no_index(self):
        """The one diff of pinned blobs prints each kept untracked file as `git diff --no-index /dev/null` does."""
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"t.py": "t = 0\n"}, "base")
        write(self.repo, "t.py", "t = 1\n")
        files = {"exe.sh": "#!/bin/sh\n", "empty.txt": "", "nonl.txt": "no newline", "crlf.txt": "a\r\nb\r\n",
                 "sp ace.py": "s = 1\n", 't\tq".py': "q = 1\n", "sub/dir/deep.py": "d = 1\n", "a.b": "x\n", "a/c.py": "y\n",
                 "lock/package-lock.json": "{}\n"}  # the lockfile is excluded: it must not appear
        for n, d in files.items():
            write(self.repo, n, d)
        os.chmod(os.path.join(self.repo, "exe.sh"), 0o755)
        os.symlink("t.py", os.path.join(self.repo, "link"))
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        with open(os.path.join(out["run"], "change.diff"), "rb") as fh:
            got = fh.read()
        want = b"".join(subprocess.run(["git", "diff", "--no-index", "--text"] + target._DIFF_FLAGS + ["--", "/dev/null", n],
                                       cwd=self.repo, env=gitfix.env(), stdout=subprocess.PIPE).stdout
                        for n in sorted(set(files) - {"lock/package-lock.json"} | {"link"}))
        self.assertEqual(got[got.index(b"diff --git", 1):], want)
        self.assertFalse(os.path.exists(os.path.join(out["run"], "untracked.index.tmp")))


class LargeRepo(tt.Base):
    """10k tracked files, a 3-file change, packed: the pin reads no blob outside the difference."""

    def setUp(self):
        super().setUp()
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "big"))
        out = []
        for ref, files in (("main", {"f/%05d.txt" % i: "v%d\n" % i for i in range(10000)}),
                           ("feat", {"f/%05d.txt" % i: "changed %d\n" % i for i in (1, 500, 9999)})):
            out.append("commit refs/heads/%s\ncommitter F <f@x> 0 +0000\ndata 1\nc\n" % ref)
            if ref == "feat":
                out.append("from refs/heads/main\n")
            out += ["M 100644 inline %s\ndata %d\n%s\n" % (p, len(d), d) for p, d in files.items()]
        subprocess.run(["git", "fast-import", "--quiet"], cwd=self.repo, env=gitfix.env(), input="".join(out).encode(), check=True)
        self.git("reset", "-q", "--hard", "main")
        self.git("repack", "-adq")
        self.git("prune-packed")
        self.git("remote", "add", "origin", self.repo)  # gh#49: its default-branch tip is this main, so it is synced
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")  # the remote behind it

    def blob_offsets(self):
        pack = [f for f in os.listdir(os.path.join(self.repo, ".git", "objects", "pack")) if f.endswith(".idx")][0]
        rows = raw(self.repo, "verify-pack", "-v", os.path.join(".git", "objects", "pack", pack)).decode().split("\n")
        return {int(r.split()[4]): r.split()[0] for r in rows if len(r.split()) >= 5 and r.split()[1] == "blob"}

    def test_a_three_file_change_records_three_paths_and_reads_no_other_blob(self):
        log = os.path.join(self.tmp, "pack-access")
        with mock.patch.dict(os.environ, {"GIT_TRACE_PACK_ACCESS": log}):
            rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        diff = difference(out["run"])
        self.assertEqual(diff, {"f/%05d.txt" % i: "modified" for i in (1, 500, 9999)})
        allowed = {raw(self.repo, "rev-parse", "%s:%s" % (rev, p)).decode().strip() for rev in ("main", "feat") for p in diff}
        offsets = self.blob_offsets()
        with open(log, encoding="utf-8") as fh:
            read = {offsets[int(ln.split()[-1])] for ln in fh if ln.split() and int(ln.split()[-1]) in offsets}
        self.assertTrue(read, "the trace recorded no blob access")
        self.assertLessEqual(read, allowed)


class LaneInputs(tt.Base):
    def test_lane_inputs_point_to_the_difference_file_and_list_none_of_its_paths(self):
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n", "zz_other.py": "o = 1\n"}, "base")
        write(self.repo, "a.py", "a = 2\n")
        self.git("add", "a.py")
        write(self.repo, "zz_other.py", "o = 2\n")
        rc, out = tt.call(["--staged"], self.repo, self.tmp)
        self.assertEqual(rc, 0, out)
        run = out["run"]
        rc, out, err = cli("ledger.py", ["build", "--run", run], self.repo, self.tmp)
        self.assertEqual(rc, 0, out + err)
        path = load(run)["difference_list"]
        inputs = os.path.join(run, "inputs")
        for name in ("defects.md", "standards.md", "spec.md", "spec-find.md"):
            with self.subTest(name=name), open(os.path.join(inputs, name), encoding="utf-8") as fh:
                text = fh.read()
                self.assertIn("checkout_difference: %s\n" % path, text)
                self.assertNotIn("zz_other.py", gitfix.mask(text, run, self.tmp))
        led = load(run, "ledger.json")["target"]
        self.assertEqual({k: led[k] for k in ("pinned_tree", "pinned_head", "checkout_head", "difference", "difference_count")},
                         {k: load(run)[k] for k in ("pinned_tree", "pinned_head", "checkout_head", "difference", "difference_count")})
        cli("ledger.py", ["trust", "set", "own", "--run", run], self.repo, self.tmp)
        rc, out, _ = cli("ledger.py", ["context", "--run", run], self.repo, self.tmp)
        ctx = json.loads(out)
        self.assertEqual(ctx["difference"], 1)
        self.assertIn("checkout difference: 1 path, listed in " + path, ctx["notes"])


class Basis(tpost.Base):
    """The plan step's tool list, then the report and the posted body."""

    def plan(self, *tools):
        rc, out, err = cli("plan.py", ["plan", "--run", self.run_dir] + [a for t in tools for a in ("--tool", t)],
                           self.repo, self.tmp)
        self.assertEqual((rc, err), (0, ""), out)
        return json.loads(out)

    def batched(self, script, args, *rest):
        """cli, where the verdicts of a run with a plan wait for its other lane and name their batch."""
        if args[0] == "verdicts":
            gitfix.finish(self, self.run_dir)
            args = args + ["--batch", "1"]
        return cli(script, args, *rest)

    def test_a_tool_not_passed_is_a_lost_capability_in_plan_report_and_post(self):
        out = self.plan("lean-ctx")
        with mock.patch.object(tpost, "cli", self.batched):
            self.review(5)
        self.assertEqual(out["lost_capabilities"], ["codegraph: callers and blast radius"])
        self.assertEqual(load(self.run_dir, "plan.json")["tools"], ["lean-ctx"])
        rc, text, _ = cli("report.py", ["render", "--run", self.run_dir], self.repo, self.tmp)
        head = load(self.run_dir)["head_sha"]
        self.assertIn("basis: pinned head %s, checkout difference 0 paths" % head, text)
        self.assertIn("lost capability: codegraph: callers and blast radius", text)
        doc = json.loads(cli("report.py", ["render", "--run", self.run_dir, "--format", "json"], self.repo, self.tmp)[1])
        self.assertEqual(doc["basis"], {"pinned_head": head, "pinned_tree": load(self.run_dir)["pinned_tree"], "difference": 0,
                                        "lost_capabilities": ["codegraph: callers and blast radius"]})
        rc, _, res = self.build()
        self.assertEqual(rc, 0, res)
        body = self.payload()[1]["body"]
        self.assertIn("**Pinned:** head %s, checkout difference 0 paths; lost capability: codegraph: callers and blast radius"
                      % head, body.split("\n"))

    def test_every_lost_capability_can_be_posted(self):
        out = self.plan()
        with mock.patch.object(tpost, "cli", self.batched):
            self.review(5)
        rc, _, res = self.build()
        self.assertEqual(rc, 0, res)
        self.assertIn("; lost capability: ".join([""] + out["lost_capabilities"]), self.payload()[1]["body"])

    def test_both_tools_passed_lose_nothing(self):
        self.assertEqual(self.plan("codegraph", "lean-ctx")["lost_capabilities"], [])

    def test_ledger_records_the_tool_set_plan_json_holds(self):  # gh#47 item 10
        for tools in (("lean-ctx",), ("codegraph", "lean-ctx"), ()):
            with self.subTest(tools=tools):
                self.plan(*tools)
                self.assertEqual(load(self.run_dir, "ledger.json")["tools"], load(self.run_dir, "plan.json")["tools"])
                self.assertEqual(load(self.run_dir, "ledger.json")["tools"], sorted(tools))

    def test_no_tool_passed_loses_both(self):
        self.assertEqual(self.plan()["lost_capabilities"], ["codegraph: callers and blast radius",
                                                             "lean-ctx: search, raw reads and archive recovery"])

    def test_an_unknown_tool_is_a_usage_error(self):
        rc, out, _ = cli("plan.py", ["plan", "--run", self.run_dir, "--tool", "grep"], self.repo, self.tmp)
        self.assertEqual((rc, json.loads(out)["reason"]), (1, "usage"))


class PinnedListingArgMax(tt.Base):
    """review-code-wgk8: ledger._pinned_listing named every difference path on one ls-tree command line, so a difference past
    ARG_MAX of path bytes killed the build. It runs the shared chunking helper: one process per budget of path bytes."""

    def setUp(self):
        super().setUp()
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n", "d/b.py": "b = 1\n"}, "base")
        self.tree = raw(self.repo, "rev-parse", "HEAD^{tree}").decode().strip()

    def listing(self, paths):
        log = os.path.join(self.tmp, "trace%d.json" % len(os.listdir(self.tmp)))
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            got = ledger._pinned_listing(self.repo, self.tree, paths)
        return got, [x for x in starts(log) if "ls-tree" in x]

    def test_a_small_difference_costs_one_ls_tree(self):
        got, procs = self.listing(["a.py", "d/b.py", "gone.py"])
        self.assertEqual(sorted(got), ["a.py", "d/b.py"])
        self.assertEqual(len(procs), 1)

    def test_a_difference_past_arg_max_is_listed_in_chunks_not_refused(self):
        many = ["d%04d/%s" % (k, "x" * 3990) for k in range(os.sysconf("SC_ARG_MAX") // 4000 + 2)]
        got, procs = self.listing(["a.py"] + many + ["d/b.py"])
        self.assertEqual(sorted(got), ["a.py", "d/b.py"])
        self.assertTrue(1 < len(procs) < 2 * len(many) * 4000 // ledger.ARGV_BYTES)

    def test_a_pruned_tree_refuses_pin_pruned(self):
        with self.assertRaises(target.Refuse) as cm:
            ledger._pinned_listing(self.repo, "0" * 40, ["a.py"])
        self.assertEqual(cm.exception.reason, "pin-pruned")


class LsRecords(unittest.TestCase):
    """PR60 D2: one parser of ls-tree records feeds regular_blobs, _pinned_listing and _Pinned.every."""
    OID = "a" * 40
    LONG = (b"100644 blob " + OID.encode() + b"      12\tsrc/a.py\0" + b"100755 blob " + OID.encode() + b"       3\tb\xff.sh\0"
            + b"120000 blob " + OID.encode() + b"       4\tlink\0" + b"160000 commit " + OID.encode() + b"       -\tsub\0")

    def test_long_records_give_mode_oid_name_size_and_skip_malformed(self):
        got = ledger.ls_records(self.LONG + b"junk\0no-tab 1 2\0", True)
        self.assertEqual(got, [("100644", self.OID, "src/a.py", b"12"), ("100755", self.OID, "b\udcff.sh", b"3"),
                               ("120000", self.OID, "link", b"4"), ("160000", self.OID, "sub", b"-")])

    def test_short_records_need_three_fields(self):
        short = b"100644 blob " + self.OID.encode() + b"\tx.py\0"
        self.assertEqual(ledger.ls_records(short), [("100644", self.OID, "x.py", b"")])
        self.assertEqual(ledger.ls_records(self.LONG), [])  # four fields: not a short record

    def test_regular_blobs_keeps_modes_100644_and_100755_only(self):
        with mock.patch.object(ledger, "ls_tree", return_value=self.LONG):
            self.assertEqual(ledger.regular_blobs("t", ["x"], "r"),
                             {"src/a.py": (12, self.OID), "b\udcff.sh": (3, self.OID)})

    def test_pinned_listing_takes_every_row(self):
        short = b"100644 blob " + self.OID.encode() + b"\tx.py\0" + b"120000 blob " + self.OID.encode() + b"\tl\0"
        with mock.patch.object(ledger, "ls_tree", return_value=short):
            self.assertEqual(ledger._pinned_listing("r", "t", ["x"]),
                             {"x.py": ("100644", self.OID), "l": ("120000", self.OID)})


class MissingBlob(tt.Base):
    """review-code-mjwq: `ls-tree -l` prints a size of BAD for a regular entry whose blob is missing; int() of it raised
    ValueError, which main turns into internal-error. Both size parsers refuse bad-ref instead."""

    def setUp(self):
        super().setUp()
        self.repo = gitfix.make_repo(os.path.join(self.tmp, "repo"))
        gitfix.commit(self.repo, {"a.py": "a = 1\n"}, "base")
        gone = subprocess.run(["git", "hash-object", "--stdin"], cwd=self.repo, env=gitfix.env(), input=b"gone\n",
                              stdout=subprocess.PIPE, check=True).stdout.decode().strip()  # never written: the blob is missing
        self.tree = subprocess.run(["git", "mktree", "--missing"], cwd=self.repo, env=gitfix.env(), stdout=subprocess.PIPE, check=True,
                                   input=b"100644 blob %s\tgone.py\n" % gone.encode()).stdout.decode().strip()
        self.assertIn(b" BAD\t", raw(self.repo, "ls-tree", "-l", self.tree))

    def test_regular_blobs_refuses_bad_ref(self):
        with self.assertRaises(target.Refuse) as cm:
            ledger.regular_blobs(self.tree, ["gone.py"], self.repo)
        self.assertEqual(cm.exception.reason, "bad-ref")

    def test_pinned_every_refuses_bad_ref(self):
        import report
        pin = object.__new__(report._Pinned)
        pin.top, pin.tree, pin._every = self.repo, self.tree, None
        with self.assertRaises(target.Refuse) as cm:
            pin.every()
        self.assertEqual(cm.exception.reason, "bad-ref")


class PinnedBlobRead(tt.Base):
    """PR60 N8: report._Pinned reads its cited blobs through ledger._blobs, which caps each read at MAX_FILE."""

    def test_a_cited_blob_over_the_cap_has_no_rows_and_a_small_one_has_its_lines(self):
        repo = gitfix.make_repo(os.path.join(self.tmp, "r"))
        gitfix.commit(repo, {"big.py": "x = 1\n" * 50, "ok.py": "y = 2\n"}, "base")
        run = os.path.join(self.tmp, "run")
        os.makedirs(run)
        with open(os.path.join(run, "target.json"), "w", encoding="utf-8") as fh:
            json.dump({"repo": repo, "pinned_tree": self.git("rev-parse", "HEAD^{tree}", cwd=repo)}, fh)
        with mock.patch.object(target, "MAX_FILE", 100):
            pinned = report._Pinned(run, ["big.py", "ok.py"], ["big.py", "ok.py"])
        self.assertEqual(pinned.rows, {"big.py": None, "ok.py": ["y = 2"]})

    def test_the_shared_blob_read_caps_a_blob_over_max_file_by_itself(self):
        # review-code-n4lk.1: _Pinned's size prefilter keeps an oversize blob out of the read above, so this calls
        # ledger._blobs with no prefilter in the path; a missing id is skipped, so the exact dict proves the cap
        repo = gitfix.make_repo(os.path.join(self.tmp, "r"))
        big, small = ("x = 1\n" * 50).encode(), b"y = 2\n"
        ids = [subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo, input=b, env=gitfix.env(), check=True,
                              stdout=subprocess.PIPE).stdout.decode().strip() for b in (big, small)]
        with mock.patch.object(target, "MAX_FILE", 100):
            self.assertEqual(ledger._blobs(repo, ids), {ids[0]: None, ids[1]: small})


class IndexTreeNoRecords(tt.Base):
    """PR60 N7: an empty record set runs no update-index and still writes the (empty) tree."""

    EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

    def test_no_records_run_no_update_index_and_write_the_empty_tree(self):
        repo = gitfix.make_repo(os.path.join(self.tmp, "r"))
        log = os.path.join(self.tmp, "trace.json")
        env = {"GIT_INDEX_FILE": os.path.join(self.tmp, "x.index")}
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            tree = target._write_index_tree(repo, env, b"")
        argv = starts(log)
        self.assertEqual([a for a in argv if "update-index" in a], [])
        self.assertEqual(sum(1 for a in argv if "write-tree" in a), 1)
        self.assertEqual(tree, self.EMPTY_TREE)


if __name__ == "__main__":
    unittest.main()
