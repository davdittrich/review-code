"""The synced-checkout gate (gh#49): a head that is not checked out is reviewed only from the main checkout on the
live upstream default-branch tip, through the run-directory contract."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

import paths  # noqa: F401

import gitfix  # noqa: E402
import test_pinned as tp  # noqa: E402
import target  # noqa: E402
import test_target as tt  # noqa: E402


class Partial:
    """A real blobless clone, and a presence check that never fetches whatever the git version."""

    def partial(self, bare):
        gitfix.run(["git", "config", "uploadpack.allowFilter", "true"], bare)
        shutil.rmtree(self.repo)
        gitfix.run(["git", "clone", "-q", "--filter=blob:none", "file://" + bare, self.repo], self.tmp)
        self.git("config", "maintenance.auto", "false")

    def cat(self, obj, **env):
        return subprocess.call(["git", "cat-file", "-e", obj], cwd=self.repo, env=dict(os.environ, **env),
                               stderr=subprocess.DEVNULL) == 0

    def here(self, obj):
        return self.cat(obj, GIT_ALLOW_PROTOCOL="none")  # no transport, so no lazy fetch

    def unfetched(self, obj, act):
        """`act` leaves `obj` absent, and the same clone does fetch it once lazy fetch is allowed."""
        self.assertFalse(self.here(obj))
        self.cat(obj, GIT_NO_LAZY_FETCH="1")
        if self.here(obj):
            self.skipTest("this git ignores GIT_NO_LAZY_FETCH")
        act()
        self.assertFalse(self.here(obj), "the gate fetched " + obj)
        self.assertTrue(self.cat(obj))
        self.assertTrue(self.here(obj))


class Gate(Partial, tt.PRWorld):
    """The clone sits on main at the live tip of its bare 'GitHub'; PR #7 is not checked out."""

    def refused(self, reason, args=("7",), gh=None, cwd=None):
        before = tp.snapshot(self.repo)
        runs = self.run_dirs()
        rc, out = tt.call(list(args), cwd or self.repo, self.tmp, gh=gh or self.gh())
        self.assertEqual((rc, out["status"], out["reason"]), (1, "refuse", reason), out)
        self.assertEqual(tp.snapshot(self.repo), before)  # HEAD, refs, index and working tree untouched
        self.assertEqual(self.run_dirs(), runs)
        self.assertFalse(self.has_pr_objects(), "the PR was fetched before the gate refused")
        return out["detail"]

    def passes(self, args=("7",), gh=None):
        rc, out = tt.call(list(args), self.repo, self.tmp, gh=gh or self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        return out

    def test_on_another_branch(self):
        self.git("checkout", "-q", "-b", "other")
        detail = self.refused("checkout-not-synced")
        self.assertIn("other", detail)
        self.assertIn("0 behind and 0 ahead", detail)

    def test_behind_the_remote_tip(self):
        self.git("reset", "-q", "--hard", "HEAD~1")  # the tip object stays in the repository
        self.assertIn("main, 1 behind and 0 ahead", self.refused("checkout-not-synced"))

    def test_behind_a_tip_the_repository_lacks(self):
        src = os.path.join(self.tmp, "src")
        gitfix.commit(src, {"src/later.py": "z = 1\n"}, "remote moves on again")
        gitfix.run(["git", "push", "-q", self.bare, "main"], src)
        self.assertIn("main, behind by an unknown count (this repository lacks the tip)",
                      self.refused("checkout-not-synced"))  # the review never fetches to count

    def test_an_unborn_head_never_claims_the_tip_is_missing(self):
        self.git("checkout", "-q", "--orphan", "fresh")
        detail = self.refused("checkout-not-synced")
        self.assertIn("fresh, behind by an unknown count", detail)
        self.assertNotIn("lacks", detail)

    def test_ahead_of_the_remote_tip(self):
        gitfix.commit(self.repo, {"local.py": "l = 1\n"}, "local only")
        self.assertIn("main, 0 behind and 1 ahead", self.refused("checkout-not-synced"))

    def test_in_a_linked_worktree(self):
        self.git("checkout", "-q", "-b", "parking")
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", wt, "main")
        detail = self.refused("checkout-not-synced", cwd=wt)
        self.assertIn("linked worktree", detail)
        self.assertIn("main, 0 behind and 0 ahead", detail)

    def test_a_main_checkout_whose_path_holds_a_line_separator_is_not_linked(self):  # review-code-21my
        for i, ch in enumerate("\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"):
            moved = os.path.join(self.tmp, "re%d%spo" % (i, ch))
            os.rename(self.repo, moved)
            rc, out = tt.call(["7"], moved, self.tmp, gh=self.gh())
            self.assertEqual((rc, out["status"]), (0, "ok"), (ch, out))
            os.rename(moved, self.repo)

    def test_a_main_checkout_whose_path_holds_a_non_utf8_byte_is_not_linked(self):  # review-code-6i9x
        moved = os.path.join(os.fsencode(self.tmp), b"re\xffpo")
        os.rename(self.repo, moved)
        rc, out = tt.call(["7"], os.fsdecode(moved), self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        os.rename(moved, self.repo)

    def test_a_main_checkout_whose_path_holds_a_newline_is_not_linked(self):  # review-code-kzvu
        moved = os.path.join(self.tmp, "re\npo")
        os.rename(self.repo, moved)
        rc, out = tt.call(["7"], moved, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        os.rename(moved, self.repo)

    def test_a_linked_worktree_whose_path_holds_a_newline_is_still_linked(self):  # review-code-kzvu
        self.git("checkout", "-q", "-b", "parking")
        wt = os.path.join(self.tmp, "w\nt")
        self.git("worktree", "add", "-q", wt, "main")
        self.assertIn("linked worktree", self.refused("checkout-not-synced", cwd=wt))

    def test_a_remote_url_holding_a_unicode_line_separator_stays_one_remote(self):  # review-code-vz3k
        self.git("remote", "add", "decoy", "https://example.com/x remote.up.url https://github.com/z/q")
        self.refused("no-upstream-remote", gh=self.gh(url="https://github.com/z/q/pull/7"))

    def test_a_default_branch_whose_name_holds_a_next_line_char_is_read_whole(self):  # review-code-vz3k
        name = "ma\u0085in"
        gitfix.run(["git", "branch", name, "main"], self.bare)
        gitfix.run(["git", "symbolic-ref", "HEAD", "refs/heads/" + name], self.bare)
        self.git("checkout", "-q", "-b", name)
        self.passes()

    def test_a_checked_out_default_branch_holding_a_non_utf8_byte_is_synced(self):  # review-code-fuxn follow-up
        name = os.fsdecode(b"ma\xffin")
        gitfix.run(["git", "branch", name, "main"], self.bare)
        gitfix.run(["git", "symbolic-ref", "HEAD", "refs/heads/" + name], self.bare)
        self.git("checkout", "-q", "-b", name)
        self.passes()

    def test_a_remote_name_holding_a_non_utf8_byte_is_the_ls_remote_operand(self):  # review-code-g7my
        self.git("remote", "rename", "origin", os.fsdecode(b"o\xffo"))
        self.passes()

    def test_a_checked_out_default_branch_ending_in_a_next_line_char_is_synced(self):  # review-code-fuxn
        name = "main\u0085"
        gitfix.run(["git", "branch", name, "main"], self.bare)
        gitfix.run(["git", "symbolic-ref", "HEAD", "refs/heads/" + name], self.bare)
        self.git("checkout", "-q", "-b", name)
        self.passes()

    def test_synced_checkout_with_uncommitted_changes_passes(self):
        tp.write(self.repo, "src/cfg.py", "def load():\n    return 9\n")
        tp.write(self.repo, "untracked.py", "u = 1\n")
        self.passes()

    def test_unreachable_remote(self):
        self.git("config", "url." + os.path.join(self.tmp, "nope.git") + ".insteadOf", self.URL)
        self.git("config", "--unset", "url." + self.bare + ".insteadOf")
        self.refused("remote-unreachable")

    def test_base_repository_with_no_local_remote(self):
        self.refused("no-upstream-remote", gh=self.gh(url="https://github.com/other/repo/pull/7"))

    def test_a_checked_out_pr_head_is_not_gated(self):
        self.git("fetch", "-q", "--refmap=", "origin", "+refs/pull/7/head:refs/pr7")
        self.git("checkout", "-q", "--detach", "refs/pr7")
        self.git("update-ref", "-d", "refs/pr7")
        self.passes()

    def test_open_pull_request_advice_runs_in_a_detached_worktree_at_the_pinned_head(self):
        self.git("checkout", "-q", "-b", "other")
        detail = self.refused("checkout-not-synced")
        self.assertIn("detached worktree at " + self.pr, detail)
        self.assertIn("(fetch it first: git fetch origin refs/pull/7/head)", detail)
        self.git("fetch", "-q", "origin", "refs/pull/7/head")
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", "--detach", wt, self.pr)
        rc, out = tt.call(["7"], wt, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)

    def test_the_advised_fetch_is_quoted_for_a_shell(self):
        name = "\u00e9$(>pwned)"  # a legal remote name; JSON quotes would run the substitution and spell \u00e9
        self.git("remote", "rename", "origin", name)
        self.git("checkout", "-q", "-b", "other")
        detail = self.refused("checkout-not-synced")
        command = detail[detail.index("git fetch "):detail.rindex(")")]
        subprocess.run(["sh", "-c", command], cwd=self.repo, stderr=subprocess.PIPE, check=False)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "pwned")), command)
        self.assertTrue(self.has_pr_objects(), command)

    def test_merged_pull_request_from_another_branch_advice_fetches_the_merge_commit(self):
        merged = self.land("merge", branch="feat", sync=False)
        self.git("checkout", "-q", "-b", "other")
        detail = self.refused("checkout-not-synced", gh=self.gh(state="MERGED", mergeCommit={"oid": merged}, baseRefName="feat"))
        self.assertIn("detached worktree at " + merged, detail)
        self.assertIn("(fetch it first: git fetch origin " + merged + ")", detail)

    def test_merged_pull_request_advice_omits_the_fetch_when_the_merge_commit_is_present(self):
        merged = self.land("merge", branch="feat", sync=False)
        self.git("fetch", "-q", "origin", "feat")
        self.git("checkout", "-q", "-b", "other")
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh(state="MERGED", mergeCommit={"oid": merged}, baseRefName="feat"))
        self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
        self.assertIn("detached worktree at " + merged, out["detail"])
        self.assertNotIn("git fetch", out["detail"])

    def test_the_gate_fetches_nothing_into_a_partial_clone(self):
        self.partial(self.bare)
        self.git("remote", "set-url", "origin", self.URL)
        self.git("config", "url." + self.bare + ".insteadOf", self.URL)
        src = os.path.join(self.tmp, "src")
        gitfix.commit(src, {"src/later.py": "z = 1\n"}, "remote moves on again")
        gitfix.run(["git", "push", "-q", self.bare, "main"], src)
        tip = gitfix.run(["git", "rev-parse", "HEAD"], src).strip()

        def act():
            rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
            self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
            self.assertIn("this repository lacks the tip", out["detail"])
        self.unfetched(tip, act)

    def test_the_presence_check_never_lazy_fetches_a_missing_commit(self):  # a partial clone would fetch it, then name no fetch
        with mock.patch.object(target, "_run", wraps=target._run) as run:
            target._have("0" * 40, self.repo)
        cat = [c for c in run.call_args_list if c.args and c.args[0][:1] == ["cat-file"]]
        self.assertEqual([c.kwargs.get("env") for c in cat], [{"GIT_NO_LAZY_FETCH": "1"}])

    def alias(self, url, host="github.com"):
        self.git("remote", "set-url", "origin", url)
        self.git("config", "url." + self.bare + ".insteadOf", url)

        def ssh(tool, args, cwd, *a, **k):  # `ssh -G` with one alias in the user's config
            return 0, ("user git\nhostname %s\n" % (host if args[-1] == "work" else args[-1])).encode(), b""
        return mock.patch.object(target, "cli_run", side_effect=ssh)

    def test_an_scp_like_ssh_alias_of_the_forge_host_is_the_upstream_remote(self):
        with self.alias("git@work:o/r.git"):
            self.passes()

    def test_an_ssh_url_alias_of_the_forge_host_is_the_upstream_remote(self):
        with self.alias("ssh://work/o/r.git"):
            self.passes()

    def test_an_ssh_alias_of_another_host_is_refused(self):
        with self.alias("git@work:o/r.git", "gitlab.com"):
            self.refused("no-upstream-remote")

    def test_only_the_first_url_names_the_repository_git_fetches(self):
        def urls(*u):
            self.git("config", "--unset-all", "remote.origin.url")
            for x in u:
                self.git("config", "--add", "remote.origin.url", x)

        for first, second, ok in (("https://work/o/r.git", "git@work:o/r.git", False), ("https://work/o/r.git", self.URL, False),
                                  ("git@work:o/r.git", "https://work/o/r.git", True)):
            urls(first)
            with self.subTest(first=first, second=second), self.alias(first):
                urls(first, second)
                self.passes() if ok else self.refused("no-upstream-remote")

    def test_a_non_ssh_url_is_never_an_alias(self):
        for url in ("git://work/o/r.git", "ftp://work/o/r.git", "file://work/o/r.git", "https://work/o/r.git"):
            with self.subTest(url=url), self.alias(url):
                self.refused("no-upstream-remote")


class Fork(Partial, tt.PRWorld):
    """The PR's base repository o/r is a fork of u/r; the clone has both as remotes."""

    UP = "https://github.com/u/r.git"

    def setUp(self):
        super().setUp()
        self.up = os.path.join(self.tmp, "up.git")
        gitfix.run(["git", "init", "-q", "--bare", "-b", "main", self.up], self.tmp)
        gitfix.run(["git", "push", "-q", self.up, self.main + ":refs/heads/main"], self.repo)  # the fork is one ahead
        self.git("remote", "add", "upstream", self.UP)
        self.git("config", "url." + self.up + ".insteadOf", self.UP)
        self.fork_gh = mock.Mock(side_effect=lambda args, cwd: (
            {"isFork": True, "parent": {"name": "r", "owner": {"login": "u"}}} if args[0] == "repo" else self.payload()))

    def test_fork_with_extra_commits_containing_the_upstream_tip_passes(self):
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.fork_gh)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)

    def test_fork_lacking_the_upstream_tip_refuses(self):
        src = os.path.join(self.tmp, "src")
        gitfix.run(["git", "fetch", "-q", self.up, "main"], src)
        gitfix.run(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], src)
        gitfix.commit(src, {"up.py": "u = 1\n"}, "upstream moves on")
        gitfix.run(["git", "push", "-q", self.up, "HEAD:refs/heads/main"], src)
        before = tp.snapshot(self.repo)
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.fork_gh)
        self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
        self.assertEqual(tp.snapshot(self.repo), before)

    def test_a_fork_default_branch_lacking_the_upstream_tip_refuses_though_local_head_has_it(self):
        src = os.path.join(self.tmp, "src")
        gitfix.run(["git", "fetch", "-q", self.bare, "main"], src)
        gitfix.run(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], src)
        gitfix.commit(src, {"up.py": "u = 1\n"}, "upstream moves on")
        gitfix.run(["git", "push", "-q", self.up, "HEAD:refs/heads/main"], src)  # the fork's own main stays behind it
        self.git("fetch", "-q", self.up, "main")
        self.git("merge", "-q", "--ff-only", "FETCH_HEAD")  # local HEAD now contains the upstream tip
        before = tp.snapshot(self.repo)
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.fork_gh)
        self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
        self.assertIn("fork", out["detail"])
        self.assertIn("detached worktree at " + self.pr, out["detail"])
        self.assertIn("(fetch it first: git fetch origin refs/pull/7/head)", out["detail"])
        self.assertEqual(tp.snapshot(self.repo), before)

    def partial_fork(self):
        self.partial(self.bare)
        self.git("remote", "add", "upstream", self.UP)
        for name, url, path in (("origin", self.URL, self.bare), ("upstream", self.UP, self.up)):
            self.git("remote", "set-url", name, url)
            self.git("config", "url." + path + ".insteadOf", url)

    def test_the_gate_fetches_no_fork_tip_into_a_partial_clone(self):  # local HEAD has the upstream tip, the fork's lacks it
        self.partial_fork()
        src = os.path.join(self.tmp, "src")
        gitfix.run(["git", "fetch", "-q", self.up, "main"], src)
        gitfix.run(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], src)
        gitfix.commit(src, {"up.py": "u = 1\n"}, "upstream moves on")
        gitfix.run(["git", "push", "-q", self.up, "HEAD:refs/heads/main"], src)
        self.git("fetch", "-q", self.up, "main")
        self.git("merge", "-q", "--no-edit", "FETCH_HEAD")
        gitfix.run(["git", "checkout", "-q", "main"], src)
        gitfix.commit(src, {"own.py": "f = 1\n"}, "the fork moves on alone")
        gitfix.run(["git", "push", "-q", self.bare, "main"], src)
        ftip = gitfix.run(["git", "rev-parse", "HEAD"], src).strip()

        def act():
            rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.fork_gh)
            self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
            self.assertIn("which this repository lacks", out["detail"])
        self.unfetched(ftip, act)

    def test_the_gate_fetches_nothing_into_a_partial_clone(self):
        self.partial_fork()
        src = os.path.join(self.tmp, "src")
        gitfix.run(["git", "fetch", "-q", self.up, "main"], src)
        gitfix.run(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], src)
        gitfix.commit(src, {"up.py": "u = 1\n"}, "upstream moves on")
        gitfix.run(["git", "push", "-q", self.up, "HEAD:refs/heads/main"], src)
        gitfix.run(["git", "push", "-q", self.bare, "HEAD:refs/heads/has-it"], src)  # the promisor could serve it
        tip = gitfix.run(["git", "rev-parse", "HEAD"], src).strip()

        def act():
            rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.fork_gh)
            self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
        self.unfetched(tip, act)

    def test_an_unreachable_fork_refuses_remote_unreachable(self):
        self.git("config", "--unset", "url." + self.bare + ".insteadOf")
        self.git("config", "url." + os.path.join(self.tmp, "gone.git") + ".insteadOf", self.URL)  # only the fork's URL moves
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.fork_gh)
        self.assertEqual((rc, out["reason"]), (1, "remote-unreachable"), out)

    def test_fork_whose_parent_has_no_local_remote_refuses(self):
        self.git("remote", "remove", "upstream")
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.fork_gh)
        self.assertEqual((rc, out["reason"]), (1, "no-upstream-remote"), out)


class RefKinds(Partial, tt.Base):
    """A clone of a local bare repository: origin/HEAD names the upstream, feat is checked out."""

    def setUp(self):
        super().setUp()
        bare = os.path.join(self.tmp, "bare.git")
        gitfix.run(["git", "init", "-q", "--bare", "-b", "main", bare], self.tmp)
        src = gitfix.make_repo(os.path.join(self.tmp, "src"))
        self.base = gitfix.commit(src, {"a.py": "a = 0\n"}, "base")
        gitfix.run(["git", "push", "-q", bare, "main"], src)
        self.repo = os.path.join(self.tmp, "clone")
        gitfix.run(["git", "clone", "-q", bare, self.repo], self.tmp)
        self.git("checkout", "-q", "-b", "feat")
        self.feat = gitfix.commit(self.repo, {"a.py": "a = 1\n", "b.py": "b = 1\n"}, "feat")

    def test_an_origin_head_naming_a_non_utf8_byte_or_ending_in_next_line_is_the_base(self):  # review-code-iw9p
        self.git("branch", "-q", "-D", "main")  # no main or master to fall back on, and no origin/main the strip() hits
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        for name in (os.fsdecode(b"ma\xffin"), "main\u0085"):
            with self.subTest(name=name):
                gitfix.run(["git", "update-ref", "refs/remotes/origin/" + name, self.base], self.repo)
                gitfix.run(["git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/" + name], self.repo)
                rc, out = tt.call([], self.repo, self.tmp)  # replace or strip() lost the name: no default, no target
                self.assertEqual((rc, out.get("kind"), out.get("base_sha")), (0, "branch", self.base), out)
                gitfix.run(["git", "update-ref", "-d", "refs/remotes/origin/" + name], self.repo)

    def test_a_feature_branch_no_argument_run_and_staged_target_are_not_gated(self):
        self.git("remote", "set-url", "origin", os.path.join(self.tmp, "nope.git"))  # any network read would fail
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out["status"], out["kind"]), (0, "ok", "branch"), out)
        tp.write(self.repo, "a.py", "a = 2\n")
        self.git("add", "a.py")
        rc, out = tt.call(["--staged"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"], out["kind"]), (0, "ok", "staged"), out)

    def test_a_head_branch_ending_in_a_next_line_char_is_not_the_default_branch(self):  # review-code-fuxn
        self.git("checkout", "-q", "-b", "main\u0085")  # .strip() turned it into "main", the default
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out.get("kind")), (0, "branch"), out)

    def test_a_branch_head_not_checked_out_is_gated(self):
        self.git("checkout", "-q", "main")
        gitfix.commit(self.repo, {"m.py": "m = 1\n"}, "main moves on")  # side..main must be a real range
        self.git("push", "-q", "origin", "main")
        rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)  # main is at the live tip
        self.git("checkout", "-q", "feat")
        self.git("branch", "-q", "side", self.base)
        rc, out = tt.call(["side..main"], self.repo, self.tmp)  # head main is not HEAD, and HEAD is on feat
        self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
        self.assertIn("feat", out["detail"])
        main = self.git("rev-parse", "main")
        again = "%s..%s" % (self.base, main)
        self.assertIn("detached worktree at " + main + " with the target " + again, out["detail"])
        self.assertNotIn("git fetch", out["detail"])
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", "--detach", wt, main)
        rc, out = tt.call([again], wt, self.tmp)
        self.assertEqual((rc, out["status"], out.get("base_sha")), (0, "ok", self.base), out)

    def test_a_commit_target_not_checked_out_advises_a_worktree_at_its_commit(self):
        rc, out = tt.call(["HEAD~1^!"], self.repo, self.tmp)
        self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
        self.assertIn("detached worktree at " + self.base + " with the target " + self.base + "^!", out["detail"])
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", "--detach", wt, self.base)
        rc, out = tt.call([self.base + "^!"], wt, self.tmp)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)

    def test_a_refused_range_or_commit_fetches_no_blob_into_a_partial_clone(self):  # the diff must come after the gate
        bare = os.path.join(self.tmp, "bare.git")
        self.git("push", "-q", "origin", "feat")
        blob = self.git("rev-parse", "feat:b.py")
        for target_arg in ("main..origin/feat", "origin/feat^!"):
            with self.subTest(target_arg):
                self.partial(bare)
                self.git("checkout", "-q", "-b", "work")

                def act():
                    rc, out = tt.call([target_arg], self.repo, self.tmp)
                    self.assertEqual((rc, out["reason"]), (1, "checkout-not-synced"), out)
                self.unfetched(blob, act)

    def test_unreachable_origin_refuses_a_gated_head(self):
        self.git("checkout", "-q", "main")
        self.git("remote", "set-url", "origin", os.path.join(self.tmp, "nope.git"))
        rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["reason"]), (1, "remote-unreachable"), out)

    def test_origin_without_origin_head_refuses_a_gated_head(self):
        self.git("checkout", "-q", "main")
        self.git("remote", "set-head", "origin", "-d")  # gh#49: the upstream is the remote behind origin/HEAD
        rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["reason"]), (1, "no-upstream-remote"), out)

    def test_origin_head_without_an_origin_url_never_reads_a_path_named_origin(self):
        self.git("checkout", "-q", "main")
        self.git("remote", "remove", "origin")
        gitfix.run(["git", "clone", "-q", "--bare", self.repo, os.path.join(self.repo, "origin")], self.tmp)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")  # a path could forge the tip
        rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["reason"]), (1, "no-upstream-remote"), out)

    def test_no_origin_refuses_a_gated_head(self):
        self.git("checkout", "-q", "main")
        self.git("remote", "remove", "origin")
        rc, out = tt.call(["main..feat"], self.repo, self.tmp)
        self.assertEqual((rc, out["reason"]), (1, "no-upstream-remote"), out)


class GateProcessCount(tt.PRWorld):
    def count(self, n):
        src = os.path.join(self.tmp, "src")
        gitfix.run(["git", "fetch", "-q", self.bare, "refs/pull/7/head"], src)
        gitfix.run(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], src)
        gitfix.commit(src, {"g%02d_%d.py" % (i, n): "v = 1\n" for i in range(n)}, "pr %d" % n)
        gitfix.run(["git", "push", "-q", "--force", self.bare, "HEAD:refs/pull/7/head"], src)
        head = gitfix.run(["git", "rev-parse", "HEAD"], src).strip()
        log = os.path.join(self.tmp, "gate%d.json" % n)
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh(headRefOid=head))
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        return tp.starts(log)

    def test_the_gate_adds_one_ls_remote_and_no_per_file_process(self):
        three = self.count(3)
        self.setUp()  # a fresh world: the 30-file run inherits no objects of the 3-file run
        thirty = self.count(30)
        self.assertEqual(len(three), len(thirty))
        for argv in (three, thirty):
            self.assertEqual(sum(1 for a in argv if "ls-remote" in a), 1)


class GateRemoteIsOperand(tt.PRWorld):
    def test_the_gates_ls_remote_ends_options_before_the_remote_name(self):  # review-code-j2os
        log = os.path.join(self.tmp, "ls.json")
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        (argv,) = [a for a in tp.starts(log) if "ls-remote" in a]
        self.assertEqual(argv[argv.index("ls-remote"):], ["ls-remote", "--symref", "--", "origin", "HEAD"])


class NetStdin(tt.Base):
    """review-code-rio1: no caller passes stdin on the network path, so the private seam is the only route to it; the
    argument is still honoured there, never dropped."""

    def test_the_net_path_hands_its_stdin_to_git(self):
        repo = gitfix.make_repo(os.path.join(self.tmp, "r"))
        for net in (False, True):
            rc, out, _ = tt.target._run(["hash-object", "--stdin"], repo, stdin=b"abc\n", net=net)
            self.assertEqual((rc, out.strip()), (0, b"8baef1b4abc478178b004d62031cf7fe6db6f903"), net)

    def test_a_timed_out_net_call_closes_the_stdin_pipe_it_made(self):  # review-code-5m2d
        repo = gitfix.make_repo(os.path.join(self.tmp, "r"))
        tt.target._env(repo)  # the filter read runs first, unspied
        made = []

        class Spy(subprocess.Popen):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                made.append(self)

            def communicate(self, *a, **kw):
                raise subprocess.TimeoutExpired("git", 1)

        with mock.patch.object(tt.target.subprocess, "Popen", Spy):
            rc, out, _ = tt.target._run(["hash-object", "--stdin"], repo, stdin=b"abc\n", net=True)
        self.assertEqual((rc, out), (-9, b""))
        self.assertEqual([p.stdin.closed for p in made], [True])


class FetchMaintenance(tt.PRWorld):
    def test_the_objects_fetch_starts_no_auto_maintenance_in_the_users_repository(self):
        self.git("config", "--unset", "maintenance.auto")  # the user's default: fetch would run maintenance --auto
        log = os.path.join(self.tmp, "fetch.json")
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": log}):
            rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        with open(log, encoding="utf-8") as fh:  # child_start: a detached maintenance logs its own start too late
            kids = [e["argv"] for e in map(json.loads, fh) if e.get("event") == "child_start"]
        self.assertTrue(any("fetch" in a for a in tp.starts(log)))
        self.assertEqual([a for a in kids if "maintenance" in a or "gc" in a], [])


HANG_SSH = """#!%s
import json, os, subprocess, sys, time
with open(%r, "a") as fh:  # what a prompt would need: the caller's session (its terminal) and askpass
    fh.write(json.dumps({"sid": os.getsid(0), "askpass": os.environ.get("SSH_ASKPASS_REQUIRE")}) + "\\n")
kid = subprocess.Popen(["sleep", "1000"], start_new_session=%s)  # a grandchild holding git's stdout and stderr
with open(%r, "a") as fh:
    fh.write("%%d\\n" %% kid.pid)
time.sleep(1000)  # a blackholed host: the connection never completes
"""


class Blackhole(tt.PRWorld):
    """origin's host swallows packets: the fake ssh first on PATH never answers, and no real network is used."""

    ESCAPE = False  # the grandchild stays in the process group

    def setUp(self):
        super().setUp()
        bin_dir = os.path.join(self.tmp, "bin")
        os.mkdir(bin_dir)
        self.log = os.path.join(self.tmp, "ssh.log")
        ssh = os.path.join(bin_dir, "ssh")
        with open(ssh, "w", encoding="utf-8") as fh:
            fh.write(HANG_SSH % (sys.executable, self.log, self.ESCAPE, self.log + ".kids"))
        os.chmod(ssh, 0o755)
        env = dict((k, v) for k, v in os.environ.items() if k not in ("GIT_SSH", "GIT_SSH_COMMAND"))
        env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        timeout = mock.patch.object(tt.target, "NET_TIMEOUT", 1)
        timeout.start()
        self.addCleanup(timeout.stop)
        self.addCleanup(self.reap)

    def reap(self):
        if os.path.exists(self.log + ".kids"):
            with open(self.log + ".kids", encoding="utf-8") as fh:
                for pid in fh.read().split():
                    try:
                        os.kill(int(pid), 9)
                    except ProcessLookupError:
                        pass

    def blackhole(self):
        self.git("config", "--unset", "url." + self.bare + ".insteadOf")
        self.git("config", "url.ssh://blackhole.invalid/o/r.git.insteadOf", self.URL)

    def calls(self):
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_the_gate_refuses_remote_unreachable_without_a_prompt(self):
        self.blackhole()
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["reason"]), (1, "remote-unreachable"), out)
        self.assertEqual([(c["sid"] == os.getsid(0), c["askpass"]) for c in self.calls()], [(False, "never")])

    def test_the_objects_fetch_refuses_when_it_is_the_first_contact(self):
        self.git("fetch", "-q", "--refmap=", "origin", "+refs/pull/7/head:refs/pr7")
        self.git("checkout", "-q", "--detach", "refs/pr7")  # a checked-out head: no gate, so no ls-remote
        self.git("update-ref", "-d", "refs/pr7")
        self.blackhole()
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["reason"]), (1, "fetch-failed"), out)
        self.assertEqual([(c["sid"] == os.getsid(0), c["askpass"]) for c in self.calls()], [(False, "never")])


FAKE_GLAB = """#!%s
import json, sys
with open(%r, "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
print(json.dumps(%r if sys.argv[1] == "mr" else {"path_with_namespace": "g/r", "forked_from_project": None}))
"""


class SelfHostedMR(tt.PRWorld):
    """A merge request on a self-hosted GitLab with a web port; a fake glab first on PATH answers and records argv.
    Not covered: a live glab's own host matching, auth and the real `forked_from_project` shape."""

    URL = "https://gitlab.example:8443/g/r.git"
    MR = "https://gitlab.example:8443/g/r/-/merge_requests/5"

    def test_fork_detection_asks_the_merge_requests_own_host(self):
        gitfix.run(["git", "update-ref", "refs/merge-requests/5/head", self.pr], self.bare)
        bin_dir, log = os.path.join(self.tmp, "bin"), os.path.join(self.tmp, "glab.log")
        os.mkdir(bin_dir)
        mr = {"iid": 5, "state": "opened", "draft": False, "target_branch": "main", "web_url": self.MR,
              "diff_refs": {"base_sha": self.main, "head_sha": self.pr, "start_sha": self.main}}
        with open(os.path.join(bin_dir, "glab"), "w", encoding="utf-8") as fh:
            fh.write(FAKE_GLAB % (sys.executable, log, mr))
        os.chmod(os.path.join(bin_dir, "glab"), 0o755)
        with mock.patch.dict(os.environ, {"PATH": bin_dir + os.pathsep + os.environ.get("PATH", "")}):
            rc, out = tt.call([self.MR], self.repo, self.tmp, glab=tt.target.glab_json)
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        with open(log, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh]
        self.assertEqual([c for c in calls if c[0] == "api"],
                         [["api", "--hostname=gitlab.example:8443", "projects/g%2Fr"]])


class Docs(unittest.TestCase):
    def test_skill_names_each_gate_reason_as_the_users_fix(self):
        with open(os.path.join(os.path.dirname(paths.SCRIPTS), "SKILL.md"), encoding="utf-8") as fh:
            flat = " ".join(fh.read().split())
        self.assertIn("User fixes: `checkout-not-synced`", flat)  # never the model: the review never syncs the checkout
        self.assertIn("sync, or use the detached worktree, each as `detail` says", flat)
        for reason in ("`no-upstream-remote`", "`remote-unreachable`"):
            self.assertIn(reason, flat)

    def test_untrusted_input_does_not_claim_filter_drivers_run(self):  # review-code-2rkq: test_pinned.Filters shows none runs
        with open(os.path.join(os.path.dirname(paths.SCRIPTS), "references", "untrusted-input.md"), encoding="utf-8") as fh:
            flat = " ".join(fh.read().split())
        self.assertNotIn("filter drivers (git-lfs) still run", flat)
        self.assertIn("no configured filter driver (git-lfs included) runs", flat)


class BlackholeEscaped(Blackhole):
    """The grandchild leaves the group (setsid, an ssh ControlPersist master): killing the group cannot close the
    pipes it holds."""

    ESCAPE = True


SERVING_SSH = """#!%s
import os, subprocess, sys
kid = subprocess.Popen(["sleep", "1000"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, start_new_session=True)
with open(%r, "a") as fh:  # an ssh ControlPersist master: it outlives the call and keeps only stderr open
    fh.write("%%d\\n" %% kid.pid)
os.execvp("sh", ["sh", "-c", sys.argv[-1].replace("git-upload-pack", "git upload-pack", 1)])  # serves the bare repository
"""


class StderrHeldOpen(tt.PRWorld):
    """review-code-j8uh: ssh answers at once but a grandchild keeps git's stderr open; no real network is used."""

    def setUp(self):
        super().setUp()
        bin_dir = os.path.join(self.tmp, "bin")
        os.mkdir(bin_dir)
        self.kids = os.path.join(self.tmp, "kids")
        ssh = os.path.join(bin_dir, "ssh")
        with open(ssh, "w", encoding="utf-8") as fh:
            fh.write(SERVING_SSH % (sys.executable, self.kids))
        os.chmod(ssh, 0o755)
        env = dict((k, v) for k, v in os.environ.items() if k not in ("GIT_SSH", "GIT_SSH_COMMAND"))
        env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        timeout = mock.patch.object(tt.target, "NET_TIMEOUT", 15)  # far above a local ls-remote, far below the 300 s default
        timeout.start()
        self.addCleanup(timeout.stop)
        self.addCleanup(self.reap)
        self.git("config", "--unset", "url." + self.bare + ".insteadOf")
        self.git("config", "url.ssh://served.invalid" + self.bare + ".insteadOf", self.URL)

    def reap(self):
        if os.path.exists(self.kids):
            with open(self.kids, encoding="utf-8") as fh:
                for pid in fh.read().split():
                    try:
                        os.kill(int(pid), 9)
                    except ProcessLookupError:
                        pass

    def test_a_served_gate_and_fetch_pass_whoever_holds_stderr_open(self):
        rc, out = tt.call(["7"], self.repo, self.tmp, gh=self.gh())
        self.assertEqual((rc, out["status"]), (0, "ok"), out)
        self.assertTrue(self.has_pr_objects())
        with open(self.kids, encoding="utf-8") as fh:
            self.assertEqual(len(fh.read().split()), 2)  # the gate's ls-remote and the objects fetch, each served


class NonUtf8GitDir(tt.Base):
    """A repository whose separate git directory name holds byte 0xff: `rev-parse --git-path` returns it absolute."""

    def setUp(self):
        super().setUp()
        self.gd = os.path.join(self.tmp, os.fsdecode(b"gd\xff"))
        self.repo = os.path.join(self.tmp, "work")
        os.makedirs(self.repo)
        gitfix.run(["git", "init", "-q", "-b", "main", "--separate-git-dir", self.gd, self.repo], self.tmp)
        gitfix.commit(self.repo, {"a.py": "a = 0\n", "b.py": "b = 0\n"}, "base")
        tp.write(self.repo, "a.py", "a = 1\n")

    def test_the_run_directory_is_made_inside_the_real_git_dir(self):  # review-code-v9fi, target.new_run_dir
        rc, out = tt.call([], self.repo, self.tmp)
        self.assertEqual((rc, out.get("kind")), (0, "worktree"), out)
        self.assertEqual(len(os.listdir(os.path.join(self.gd, "review-code"))), 1)
        self.assertEqual([n for n in os.listdir(self.tmp) if "�" in n], [])
        tree = gitfix.run(["git", "ls-tree", "--name-only", tt.load(out["run"])["pinned_tree"]], self.repo)
        self.assertEqual(tree.split(), ["a.py", "b.py"])  # without the copied index b.py, unchanged, drops out

    def test_the_index_is_read_from_the_real_git_dir(self):  # review-code-v9fi, target.integrity
        self.assertIsNotNone(target.integrity(self.repo)["index"])


if __name__ == "__main__":
    unittest.main()
