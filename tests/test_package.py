"""scripts/check-package.sh must fail on the defects it claims to catch (mutation probes on a copied tree)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gitfix  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "check-package.sh")
SOURCES = os.path.join("skills", "review-code", "agents")


GATE_TIMEOUT = 120  # seconds; the real gate takes about 1 s


@unittest.skipUnless(all(shutil.which(t) for t in ("git", "jq", "claude", "tar", "python3")), "package gate tools missing")
class GateMutations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # the gate runs on the committed HEAD, not the working tree: an uncommitted edit shows only after it is committed
        cls._base = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._base.cleanup)
        cls.pristine = os.path.join(cls._base.name, "tree")
        os.mkdir(cls.pristine)
        tar = subprocess.run(["git", "-C", ROOT, "archive", "--format=tar", "HEAD"], stdout=subprocess.PIPE, check=True)
        subprocess.run(["tar", "-x", "-C", cls.pristine], input=tar.stdout, check=True)
        # The mutation probes assert agent and hygiene FAIL ids, which no `claude` call decides. A stub that answers the
        # real calls' success shape (validate, add and install exit 0; details lists the skill) skips four node starts
        # per probe. The clean-tree test runs the real binary, and so does check-package.sh in CI.
        cls.stub = os.path.join(cls._base.name, "stub")
        os.mkdir(cls.stub)
        with open(os.path.join(cls.stub, "claude"), "w", encoding="utf-8") as fh:
            fh.write('#!/bin/sh\n[ "$2" = details ] && printf "  Skills (1)  review-code\\n  Agents (8)  x\\n"\nexit 0\n')
        os.chmod(os.path.join(cls.stub, "claude"), 0o755)

    def setUp(self):  # the tests only read the pristine tree; each mutates its own copy
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tree = os.path.join(self._td.name, "tree")
        shutil.copytree(self.pristine, self.tree, symlinks=True)

    def gate(self, real=False):
        # the real run skips claude's background network calls (2.4 s down to 1.0 s wall, same four commands and exit codes)
        env = dict(os.environ, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1") if real else \
            dict(os.environ, PATH=self.stub + os.pathsep + os.environ["PATH"])
        try:  # the real run calls the claude CLI: a stalled CLI must fail this test, not hang the suite
            p = subprocess.run(["sh", SCRIPT, self.tree], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=GATE_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.fail("the package gate did not finish in %d s" % GATE_TIMEOUT)
        return p.returncode, p.stdout.decode("utf-8")

    def test_a_hung_gate_fails_the_test_instead_of_hanging_the_suite(self):  # review-code-1b4g
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("sh", 1)) as run:
            with self.assertRaises(AssertionError):
                self.gate(real=True)
        self.assertIsNotNone(run.call_args.kwargs.get("timeout"))

    def test_gate_passes_on_clean_tree(self):
        self.tree = self.pristine  # read-only here: no copy
        rc, out = self.gate(real=True)
        self.assertEqual(rc, 0, out)

    def test_stubbed_gate_passes_on_clean_tree(self):  # the probes below mean something only if the stub alone fails nothing
        rc, out = self.gate()
        self.assertEqual(rc, 0, out)
        self.assertIn("0 FAIL", out)

    def test_gate_checks_every_agent_file(self):
        # WR-07: an added lane with Bash must not ship unchecked
        with open(os.path.join(self.tree, SOURCES, "extra.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nname: extra\ndescription: x\ntools: Read, Bash\n---\nbody\n")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-extra-tools", out)

    def mutate(self, rel, old, new):
        path = os.path.join(self.tree, rel)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(old, text)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new, 1))

    def mutate_agent(self, name, old, new):
        self.mutate(os.path.join(SOURCES, name + ".md"), old, new)

    def test_gate_reads_the_mcp_names_from_plan_tools(self):  # review-code-bvm2: a table change needs no gate edit
        self.mutate(os.path.join("skills", "review-code", "scripts", "plan.py"),
                    '"agent": ("mcp__lean-ctx__*",)', '"agent": ("mcp__lean-ctx__*", "mcp__extra__tool")')
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        for name in ("finder", "verifier", "standards", "spec", "spec-verifier", "spec-finder", "sota", "fixer"):
            fail = [l for l in out.splitlines() if l.startswith("FAIL - agent-%s-tools:" % name)]
            self.assertEqual(len(fail), 1, out)
            self.assertIn("mcp__extra__tool", fail[0])  # a broken plan.py fails every agent too, but names no tool

    def test_gate_rejects_filesystem_tool_on_sota(self):  # LANE-05: sota holds no native filesystem tool
        self.mutate_agent("sota", "tools: WebSearch, WebFetch", "tools: WebSearch, WebFetch, Read")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-sota-tools", out)

    def test_gate_rejects_unlisted_mcp_tool_on_finder(self):  # review-code-7u1: only the listed MCP names; a wider wildcard fails
        self.mutate_agent("finder", "mcp__lean-ctx__*", "mcp__*")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-finder-tools", out)

    def test_gate_rejects_web_tool_on_standards(self):
        self.mutate_agent("standards", "mcp__codegraph__codegraph_explore\n", "mcp__codegraph__codegraph_explore, WebFetch\n")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-standards-tools", out)

    def test_gate_requires_the_spec_verifier(self):
        os.remove(os.path.join(self.tree, SOURCES, "spec-verifier.md"))
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-spec-verifier-tools", out)

    def test_gate_lists_a_tracked_symlink(self):
        names = ("CLAUDE.md", ".beads", ".planning", ".claude/skills", "docs/.dolt")
        os.mkdir(os.path.join(self.tree, ".claude"))
        for name in names:
            os.symlink("README.md", os.path.join(self.tree, name))
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        (line,) = [x for x in out.splitlines() if x.startswith("FAIL - hygiene-tracked: tracked: ")]
        self.assertEqual(sorted(line.split()[4:]), sorted(names))

    def test_gate_lists_a_tracked_symlink_named_claude(self):
        os.symlink("docs", os.path.join(self.tree, ".claude"))
        self.assertIn("FAIL - hygiene-tracked: tracked: .claude", self.gate()[1])

    def test_an_unmerged_index_fails_the_export_instead_of_checking_head(self):
        def git(*a, data=None):
            return subprocess.run(["git", "-C", self.tree, *a], input=data, env=gitfix.env(), stdout=subprocess.PIPE, check=True).stdout
        git("init", "-q")
        git("add", "-A")
        git("commit", "-q", "-m", "x")
        blob = git("rev-parse", "HEAD:README.md").decode().strip()
        git("update-index", "--index-info", data="".join("%s %s %d\tREADME.md\n" % ("100644", blob, n) for n in (1, 2, 3)).encode())
        gate = shutil.copy(SCRIPT, os.path.join(self.tree, "scripts", "check-package.sh"))  # the working copy, like gate()
        p = subprocess.run(["sh", gate], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=dict(os.environ, PATH=self.stub + os.pathsep + os.environ["PATH"]), timeout=GATE_TIMEOUT)
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn(b"FAIL - export: git stash create failed", p.stdout)

    def test_gate_rejects_write_on_fixer(self):  # FIX-04: the fixer holds no native Write
        self.mutate_agent("fixer", "tools: Read, Edit, Grep, Glob", "tools: Read, Edit, Grep, Glob, Write")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-fixer-tools", out)

    def test_gate_rejects_bash_on_fixer(self):  # FIX-04: no native Bash on the fixer (lean-ctx's shell is a documented limit)
        self.mutate_agent("fixer", "tools: Read, Edit, Grep, Glob", "tools: Read, Edit, Grep, Glob, Bash")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-fixer-tools", out)

    def test_gate_requires_fixer(self):
        os.remove(os.path.join(self.tree, SOURCES, "fixer.md"))
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-fixer-tools", out)

    def test_gate_rejects_edit_on_finder(self):  # the fixer alone holds native Edit
        self.mutate_agent("finder", "mcp__codegraph__codegraph_explore\n", "mcp__codegraph__codegraph_explore, Edit\n")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-finder-tools", out)

    def assert_stubs_fail(self):
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - agent-stubs", out)

    def test_gate_rejects_a_shell_tool_on_an_agy_stub(self):
        self.mutate(os.path.join("agents", "finder.md"), "list_dir]", "list_dir, run_command]")
        self.assert_stubs_fail()

    def test_gate_rejects_a_write_tool_on_a_pi_stub(self):
        self.mutate(os.path.join("agents-pi", "sota.md"), "tools: read\n", "tools: read, write\n")
        self.assert_stubs_fail()

    def test_gate_rejects_an_extra_key_in_a_stub(self):
        self.mutate(os.path.join("agents-pi", "finder.md"), "tools:", "extensions: x\ntools:")
        self.assert_stubs_fail()

    def test_gate_requires_every_stub(self):
        os.remove(os.path.join(self.tree, "agents", "verifier.md"))
        self.assert_stubs_fail()

    def test_gate_rejects_an_unlisted_stub(self):
        os.mkdir(os.path.join(self.tree, "agents", "extra"))
        with open(os.path.join(self.tree, "agents", "extra", "agent.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nname: extra\ndescription: x\n---\nbody\n")
        self.assert_stubs_fail()

    def test_gate_rejects_a_manifest_agent_outside_the_checked_folder(self):
        self.mutate(os.path.join(".claude-plugin", "plugin.json"), '"agents": [', '"agents": ["./agents/finder.md",')
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - manifest-agents", out)

    def test_gate_rejects_beads_database_files(self):  # review-code-9kt
        rels = (".dolt/noms/x", "sub/.dolt/x", "state.db", "a/.beads-credential-key", ".beads-credential-key", ".lean-ctx/x")
        for rel in rels:  # all at once: the gate lists every banned file it finds, so one run proves each pattern
            path = os.path.join(self.tree, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x\n")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL - hygiene-tracked", out)
        hits = next(l for l in out.splitlines() if l.startswith("FAIL - hygiene-tracked")).split()
        for rel in rels:
            self.assertIn(rel, hits, rel)

    def test_gate_fails_when_listing_fails(self):
        # WR-06: a failing `find` must reach `bad hygiene-tracked`, not print ok
        fake = os.path.join(self._td.name, "bin")
        os.mkdir(fake)
        with open(os.path.join(fake, "find"), "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nexit 1\n")
        os.chmod(os.path.join(fake, "find"), 0o755)
        p = subprocess.run(["sh", SCRIPT, self.tree], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=dict(os.environ, PATH=fake + os.pathsep + self.stub + os.pathsep + os.environ["PATH"]))
        out = p.stdout.decode("utf-8")
        self.assertEqual(p.returncode, 1, out)
        self.assertNotIn("ok - hygiene-tracked", out)
        self.assertIn("FAIL - hygiene-tracked", out)


class OptimizedImport(unittest.TestCase):
    def test_modules_import_under_oo(self):  # review-code-cp5i.36: -OO strips docstrings, so __doc__ is None
        scripts = os.path.join(ROOT, "skills", "review-code", "scripts")
        for mod in ("ledger", "plan"):
            with self.subTest(mod=mod):
                r = subprocess.run([sys.executable, "-OO", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import " + mod, scripts],
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
