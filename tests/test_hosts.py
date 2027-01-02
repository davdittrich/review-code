"""The host seam (gh#103): `plan.py --host` names the agents, the wave size, the models and the lost guarantees."""
import json
import os
import unittest
from unittest import mock

import paths  # noqa: F401

import test_fix as tf  # noqa: E402  (module imports: their test classes are not collected twice)
import test_plan as tp  # noqa: E402
import gitfix  # noqa: E402
from gitfix import lines  # noqa: E402

SKILL_DIR = os.path.join(paths.SCRIPTS, "..")
# host: how that host names the role's agent
NAMES = {"claude": "review-code:%s", "agy": "review-code-%s", "codex": "default", "pi": "review-code-%s", "qwen": "%s",
         "qwen-builtin": "general-purpose"}
CARRIES_TEXT = ("claude", "qwen")  # the other hosts' agents get the instruction file in the prompt
MODEL = "the host's default model"


def named(host, role):
    return NAMES[host] % role if "%s" in NAMES[host] else NAMES[host]


def private_home(case):
    """The settings file is read from HOME: keep the real one out of every run."""
    patch = mock.patch.dict(os.environ, {"HOME": case.tmp})
    patch.start()
    case.addCleanup(patch.stop)


class EveryUser(tf.Base):
    def setUp(self):
        super().setUp()
        private_home(self)

    def check_prompt(self, host, role, prompt, rest):
        first = "" if host in CARRIES_TEXT else "Instructions: "
        self.assertTrue(prompt.startswith(first or rest), (host, prompt))
        if first:
            head, _, tail = prompt.partition("\n")
            path = head[len(first):-len(". Read this file first and follow it.")]
            self.assertEqual(os.path.basename(path), role + ".md", head)
            self.assertTrue(os.path.isabs(path) and os.path.isfile(path), path)
            prompt = tail
        self.assertTrue(prompt.startswith(rest), (host, prompt))

    def test_each_host_names_its_agents_and_prompts_everywhere(self):
        for host in sorted(NAMES):
            with self.subTest(host=host):
                run = self.pin()
                rc, out = self.tool("plan.py", ["plan", "--run", run, "--host", host])
                self.assertEqual(rc, 0, out)
                out = json.loads(out)
                self.assertEqual([c["agent"] for c in out["calls"]], [named(host, "finder"), named(host, "standards")])
                self.check_prompt(host, "finder", out["calls"][0]["prompt"], "Defects lane. Input: ")
                self.check_prompt(host, "standards", out["calls"][1]["prompt"], "Standards lane. Input: ")
                self.assertEqual((out["verifier"]["agent"], out["spec_verifier"]["agent"]),
                                 (named(host, "verifier"), named(host, "spec-verifier")))
                (fid,) = self.ingest(run, tf.CAND)
                gitfix.finish(self, run)
                (call,) = json.loads(self.tool("report.py", ["status", "--run", run])[1])["verify_calls"]
                self.assertEqual(call["agent"], named(host, "verifier"))
                self.check_prompt(host, "verifier", call["prompt"], "Verify. Handoffs:\n")
                rc, out = self.tool("report.py", ["verdicts", "--run", run, "--batch", "1"],
                                    lines({"id": fid, "verdict": "confirmed", "evidence": [tf.CITE], "reason": "r"}))
                self.assertEqual(rc, 0, out)
                rc, preview, plan = self.plan(run)
                self.assertEqual(rc, 0, preview)
                self.assertEqual("host default" in preview, host != "claude", preview)
                self.assertEqual(self.baseline(run, plan["digest"])[0], 0)
                rc, text, got = self.begin(run)
                self.assertEqual((rc, got["status"]), (0, "ok"), text)
                self.assertEqual(got["agent"], named(host, "fixer"))
                self.check_prompt(host, "fixer", got["prompt"], got["brief"])
                if host == "claude":
                    self.assertEqual(got["prompt"], got["brief"])
                    self.assertIsNotNone(got["model"])
                else:
                    self.assertEqual((got["model"], got["effort"]), (None, None))


class OffClaude(tp.Fixture):
    def setUp(self):
        super().setUp()
        private_home(self)

    def lanes(self, *args, **kw):
        rc, out = self.plan("plan", "--run", self.run_dir, *args, **kw)
        self.assertEqual(rc, 0, out)
        return out, self.plan_json()

    def settings(self, text):
        d = os.path.join(self.tmp, ".config", "review-code")
        os.makedirs(d)
        with open(os.path.join(d, "settings"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_other_hosts_default_to_the_session_model(self):
        out, p = self.lanes("--host", "codex", env={"CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1"})
        for c in p["calls"] + [p["verifier"], p["spec_verifier"]]:
            self.assertEqual((c["model"], c["effort"]), (None, None), c)
        self.assertEqual(out["lost_guarantees"], [
            "verifier not on a different tier: finders and verifier both run on " + MODEL,
            "verifier not on a different tier: the Standards lane and the verifier both run on " + MODEL,
            "no turn ceiling: this host does not enforce the lanes' turn limits",
            "no tool limits: lanes run as this host's built-in agent, so an injected instruction can use every tool it has"])
        self.assertEqual((out["wave_size"], p["caps"]["wave_size"], p["max_turns"], p["host"]), (6, 6, {}, "codex"))
        text = "\n".join(out["preview"])
        self.assertNotIn("main thread", text)
        self.assertIn("Call defects: host default, about ", text)
        self.assertIn("Turn ceilings: none", text)

    def test_each_host_has_its_wave_size(self):
        for host, width in (("agy", 4), ("pi", 4), ("qwen", 4), ("qwen-builtin", 4), ("claude", 8)):
            self.assertEqual(self.lanes("--host", host)[0]["wave_size"], width, host)
        self.assertNotIn("host", self.plan_json())  # claude: plan.json as without --host

    def test_the_settings_file_is_read_off_claude_only(self):
        finder, verifier = "strata/nemochonk-gsq-rco-iq2_s", "qwen4-35b-a3b-ud-q4_k_xl(openai)"
        self.settings("finder_model=%s\nfinder_effort=high\nverifier_model=%s\n" % (finder, verifier))
        out, p = self.lanes("--host", "pi")
        self.assertEqual((p["calls"][0]["model"], p["verifier"]["model"]), (finder, verifier))
        self.assertIn("Call defects: %s/high, about " % finder, "\n".join(out["preview"]))
        _, p = self.lanes("--host", "pi", stdin="verifier_model=other/model\nfinder_model=${user_config.finder_model}\n")
        self.assertEqual((p["calls"][0]["model"], p["verifier"]["model"]), (finder, "other/model"))
        _, p = self.lanes()
        self.assertEqual((p["calls"][0]["model"], p["verifier"]["model"]), ("sonnet", "opus"))

    def test_no_sota_is_listed_as_skipped_off_claude(self):
        row = {"what": "sota", "why": "--no-sota"}
        self.assertIn(row, self.lanes("--host", "pi", "--tier", "deep", "--no-sota")[1]["skipped"])
        self.assertNotIn(row, self.lanes("--host", "pi", "--no-sota")[1]["skipped"])  # standard has no SOTA lane

    def test_an_unknown_host_is_a_usage_error(self):
        for args in (["--host", "cursor"], ["--host"], ["--host", "pi", "--host", "pi"]):
            self.assertEqual(self.plan("plan", "--run", self.run_dir, *args)[1]["reason"], "usage", args)


class Reference(unittest.TestCase):
    def test_hosts_md_covers_every_host_and_skill_md_names_it(self):
        with open(os.path.join(SKILL_DIR, "references", "hosts.md"), encoding="utf-8") as fh:
            text = fh.read()
        for host in NAMES:
            if host != "claude":
                self.assertIn("`%s`" % host, text)
        with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as fh:
            skill = fh.read()
        # the host check is the first action of the procedure, on a condition a model can check
        first = skill.split("## Procedure", 1)[1].split("\n1. Target.", 1)[0]
        self.assertIn("tool named `Agent`", first)
        self.assertIn("references/hosts.md", first)
        self.assertNotIn("Agent tool", skill)  # one host's tool name: no such sentence may decide serial mode


if __name__ == "__main__":
    unittest.main()
