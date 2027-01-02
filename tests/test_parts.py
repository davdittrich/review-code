"""Parts of a lane: what its agents have not read comes back as continuation calls, and no report exists until none is open."""
import json
import os
import unittest

import paths  # noqa: F401

import coverage  # noqa: E402
import gitfix  # noqa: E402
import test_report as tr  # noqa: E402  (module import: its test classes are not collected twice)
from gitfix import cli, lines, numbered  # noqa: E402

A = "import os\n\n\ndef load(path):\n    return open(path).read()\n"
B = "def one():\n    return 1\n\n\ndef two():\n    return 2\n"


def bug(path, line, quote, title="t"):
    return {"path": path, "line": line, "severity": "required", "category": "bug", "title": title, "trigger": "x", "quote": quote}


class Base(tr.Base):
    """One run with its real plan. setUp finishes every lane but `lane`."""
    pin_args = ["--repo"]
    base_files, feat_files = {"a.py": A}, {"b.py": B}
    lane, agents = "defects", 0

    def setUp(self):
        super().setUp()
        self.plan()
        for c in self.calls():
            if c["lane"] != self.lane:
                self.reply(c, self.text(c), inspected=[])

    def plan(self):
        rc, out, err = cli("plan.py", ["plan", "--run", self.run_dir], self.repo, self.tmp)
        self.assertEqual((rc, err), (0, ""), out)

    def calls(self):
        return self.status()["lane_calls"]

    def text(self, call):
        """The text that the agent of `call` is told to read."""
        key = call["lane"] + ("@%d" % call["shard"] if call["shard"] is not None else "")
        if call["part"] is None:
            home = os.path.join(self.run_dir, "shards", str(call["shard"])) if call["shard"] is not None else self.run_dir
            with open(os.path.join(home, coverage.SPEC if call["lane"] == "spec" else "change.diff"), encoding="utf-8", newline="") as fh:
                text = fh.read()
            rows = [] if text else coverage.scope(self.run_dir, key)
            return text or coverage.render(rows, [[1, len(rows)]])
        with open(os.path.join(self.run_dir, "parts", "%s+%d.txt" % (key, call["part"])), encoding="utf-8", newline="") as fh:
            text = fh.read()
        self.assertIn(json.dumps(fh.name), call["prompt"])
        return text

    def where(self, call):
        return [x for k in ("lane", "shard", "part") if call[k] is not None for x in ("--" + k, str(call[k]))]

    def ingest_raw(self, extra, *objs):
        return cli("report.py", ["ingest", "--run", self.run_dir] + extra, self.repo, self.tmp, lines(*objs))

    def reply(self, call, read=None, *found, inspected=("a.py", "b.py"), numbers=(1, None), agent=None, more=()):
        """Ingest the reply of a new agent; `read` is the text whose lines `numbers` its transcript returned (None: no transcript)."""
        extra = self.where(call)
        if read is not None:
            Base.agents += 1
            agent = agent or "a%016x" % Base.agents
            gitfix.transcript(gitfix.config(self.tmp), agent, call["agent"], *([numbered(read, *numbers)] if read else []))
            extra += ["--stdin", "--agent", agent]
        rc, out, err = self.ingest_raw(extra, *found, *more, {"inspected": list(inspected)})
        self.assertEqual((rc, err), (0, ""), out)
        return json.loads(out)

    def lost(self, call):
        rc, out, err = self.ingest_raw(self.where(call) + ["--no-reply"])
        self.assertEqual((rc, err), (0, ""), out)

    def spans(self, key="defects"):
        return tr.tp.load(self.run_dir, "candidates.json")["coverage"][key]["spans"]

    def refused(self, sub="render", stdin="", extra=()):
        rc, out, err = cli("report.py", [sub, "--run", self.run_dir] + list(extra), self.repo, self.tmp, stdin)
        got = json.loads(out)
        self.assertEqual((rc, err, got["status"], got["reason"]), (1, "", "refuse", "coverage-incomplete"), out)
        return got

    def rendered(self, fmt="json"):
        rc, out, err = cli("report.py", ["render", "--run", self.run_dir, "--format", fmt], self.repo, self.tmp)
        self.assertEqual((rc, err), (0, ""), out)
        return json.loads(out) if fmt != "text" else out


class Repo(Base):
    def first(self, *found, **kw):
        """The planned Defects reply: it names both files, and its transcript shows only a.py (its header and 5 rows)."""
        (c,) = self.calls()
        self.assertEqual((c["lane"], c["shard"], c["part"]), ("defects", None, None))
        return self.reply(c, self.text(c), *found, **dict({"numbers": (1, 6)}, **kw))

    def test_issue_reproduction_repo(self):
        out = self.first()
        self.assertEqual(out["lanes"], {"defects": "incomplete", "standards": "complete"})
        (c,) = self.calls()
        self.assertEqual((c["lane"], c["part"]), ("defects", 1))
        self.assertEqual(self.text(c), '=== "b.py"\n' + "".join("%d\t%s\n" % x for x in enumerate(B.split("\n")[:-1], 1)))
        self.assertEqual(self.refused()["lane_calls"], [c])

    def test_status_lists_continuation_and_lane_completes(self):
        planned = self.calls()[0]
        self.first()
        st = self.status()
        (c,) = st["lane_calls"]
        self.assertEqual({k: c[k] for k in ("lane", "shard", "part", "agent", "model", "effort")},
                         {"lane": "defects", "shard": None, "part": 1, "agent": planned["agent"], "model": planned["model"], "effort": planned["effort"]})
        self.assertTrue(c["prompt"].startswith(planned["prompt"] + "\nPart 1: this call has its own scope file, "))
        with open(os.path.join(self.run_dir, "inputs", "defects.md"), encoding="utf-8") as fh:
            for text in (c["prompt"], fh.read()):  # one text says how to read a scope file and its rows
                self.assertEqual((text.count(coverage.READ), text.count(coverage.ROW % "`line`")), (1, 1), text)
        self.assertEqual((st["blocked"], st["verify_calls"], st["lane_state"]["defects"]), ("coverage-open", [], "incomplete"))
        self.assertIsInstance(st["wave_size"], int)
        self.assertEqual(self.reply(c, self.text(c))["lanes"]["defects"], "complete")
        self.assertEqual((self.calls(), self.status()["blocked"]), ([], None))
        self.assertEqual(self.rendered()["verdict"], "No blocking findings")

    def test_findings_of_all_parts_stay(self):
        self.first(bug("a.py", 5, "return open(path).read()"))
        (c,) = self.calls()
        out = self.reply(c, self.text(c), bug("b.py", 2, "return 1"), bug("b.py", 6, "return 2"))
        self.assertEqual(len(out["ids"]), 3)
        self.assertEqual({x["path"] for x in tr.tp.load(self.run_dir, "candidates.json")["candidates"]}, {"a.py", "b.py"})

    def test_a_lane_the_plan_does_not_call_is_refused(self):  # CR-5
        self.first()
        path = os.path.join(self.run_dir, "candidates.json")
        with open(path, "rb") as fh:
            before = fh.read()
        rc, out, _ = self.ingest_raw(["--lane", "sota"], {"inspected": []})
        self.assertEqual((rc, json.loads(out)["reason"]), (1, "bad-shard"), out)
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_no_verify_calls_while_open(self):  # R13
        out = self.first(bug("a.py", 5, "return open(path).read()"))
        self.assertEqual(self.status()["verify_calls"], [])
        self.refused("verdicts", lines({"id": out["ids"][0], "verdict": "refuted", "evidence": [], "reason": "r"}), ["--batch", "1"])
        (c,) = self.calls()
        self.reply(c, self.text(c))
        (v,) = self.status()["verify_calls"]
        self.assertEqual(v["ids"], out["ids"])
        self.assertLessEqual({"agent", "model", "effort", "prompt"}, set(v))  # the shape of a lane call

    def test_reingest_changes_nothing(self):
        (c,) = self.calls()
        for _ in range(2):  # the second time as a retry of the same agent
            out = self.reply(c, self.text(c), bug("a.py", 5, "return open(path).read()"), numbers=(1, 6), agent="a" * 17)
        self.assertEqual((len(out["ids"]), out["merged"]), (1, 0))
        self.assertEqual([x["part"] for x in self.calls()], [1])
        self.assertEqual(self.spans(), [["b.py", 1, 6]])

    def test_a_retry_keeps_the_findings_of_the_first_try(self):  # F6
        (c,) = self.calls()
        text = self.text(c)
        self.reply(c, text, bug("a.py", 5, "return open(path).read()"), numbers=(1, 6))
        again = dict(bug("a.py", 5, "return open(path).read()"), severity="noted")  # the same finding: one row, as first sent
        out = self.reply(c, text, again, bug("b.py", 2, "return 1"), numbers=(7, 13))
        self.assertEqual((out["lanes"]["defects"], out["merged"]), ("complete", 0))
        self.assertEqual(sorted((x["path"], x["severity"]) for x in tr.tp.load(self.run_dir, "candidates.json")["candidates"]), [("a.py", "required"), ("b.py", "required")])
        self.assertEqual(self.calls(), [])

    def test_continuation_has_its_own_tries(self):
        self.first()
        (c,) = self.calls()
        bad = {"path": "b.py", "line": 2}
        self.reply(c, self.text(c), bad)
        st = self.status()
        self.assertEqual({k: v["attempts"] for k, v in st["attempts"].items()}, {"defects": 1, "defects+1": 1, "standards": 1})
        self.assertEqual((st["rejected"], st["blocked"]), ({"defects+1": 1}, "lane-retry-open"))
        self.reply(c, self.text(c), bug("b.py", 2, "return 1"))
        st = self.status()
        self.assertEqual((st["attempts"]["defects+1"]["attempts"], st["rejected"], st["blocked"]), (2, {}, None))

    def test_interrupted_run_resumes_from_status(self):
        """Nothing but the run directory is needed to go on: `status` gives the same open calls again, from any process."""
        self.first()
        before = self.status()
        self.assertEqual(self.status(), before)
        self.finish()
        self.assertEqual(self.rendered()["verdict"], "No blocking findings")

    def test_status_lists_the_planned_calls_before_the_first_ingest(self):
        self.rep("discard")
        st = self.status()
        self.assertEqual([(c["lane"], c["part"]) for c in st["lane_calls"]], [("defects", None), ("standards", None)])
        self.assertEqual((st["blocked"], st["verify_calls"]), ("coverage-open", []))

    def test_render_refuses_until_covered(self):
        for fmt in ("text", "json", "sarif"):
            self.refused(extra=["--format", fmt])
        self.first()
        for fmt in ("text", "json", "sarif"):
            self.refused(extra=["--format", fmt])
        self.assertEqual([n for n in os.listdir(self.run_dir) if n.startswith("report.")], [])
        self.finish()
        self.rendered("text")

    def test_post_and_fix_refuse_until_covered(self):
        self.first()
        self.assertEqual(cli("ledger.py", ["trust", "set", "own", "--run", self.run_dir], self.repo, self.tmp)[0], 0)
        path = os.path.join(self.run_dir, "target.json")
        real = tr.tp.load(self.run_dir)
        for script, sub, over in (("fix.py", "plan", {}), ("post.py", "build", {"kind": "pr", "url": "https://github.com/o/r/pull/7", "number": 7})):
            with self.subTest(script):
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(dict(real, **over), fh)
                rc, out, _ = cli(script, [sub, "--run", self.run_dir], self.repo, self.tmp, "true\n")
                got = json.loads(out)
                self.assertEqual((rc, got["status"], got["reason"]), (1, "refuse", "coverage-incomplete"), out)
                self.assertIn("status", got["detail"])

    def test_the_agent_of_another_call_proves_nothing(self):  # R6
        (c,) = self.calls()
        self.reply(dict(c, agent="review-code:standards"), self.text(c), inspected=["a.py"])
        self.assertEqual(self.spans(), [["b.py", 1, 6]])  # its claim is all that counts
        (c,) = self.calls()
        used = "a" * 17
        self.reply(c, self.text(c), agent=used, numbers=(1, 3), inspected=[])
        (c,) = self.calls()
        rc, out, _ = self.ingest_raw(self.where(c) + ["--stdin", "--agent", used], {"inspected": ["b.py"]})
        self.assertEqual((rc, json.loads(out)["reason"]), (1, "agent-reused"))

    def test_a_transcript_wins_over_the_claim(self):  # R6, R8
        (c,) = self.calls()
        self.reply(c, self.text(c), inspected=[])
        self.assertEqual((self.calls(), self.rendered()["coverage"]), ([], {"claimed": [], "files": 2}))

    def test_words_are_no_reply(self):
        (c,) = self.calls()
        rc, out, _ = cli("report.py", ["ingest", "--run", self.run_dir, "--stdin", "--agent", "a1"], self.repo, self.tmp, "I ran out of turns.\n")
        self.assertEqual((rc, json.loads(out)["reason"]), (1, "empty-capture"))
        self.assertEqual(self.calls(), [c])

    def test_no_reply_covers_nothing(self):  # R12
        (c,) = self.calls()
        self.lost(c)
        self.assertEqual(self.spans(), [["a.py", 1, 5], ["b.py", 1, 6]])
        st = self.status()
        self.assertEqual((st["lane_state"]["defects"], [x["part"] for x in st["lane_calls"]]), ("incomplete", [1]))
        self.reply(st["lane_calls"][0], self.text(st["lane_calls"][0]), bug("a.py", 5, "return open(path).read()"))
        self.lost(st["lane_calls"][0])  # a retry that brought nothing takes nothing away
        self.assertEqual((self.calls(), len(self.status()["ids"])), ([], 1))
        self.reply(st["lane_calls"][0], self.text(st["lane_calls"][0]), {"path": "a.py", "line": 2})
        self.lost(st["lane_calls"][0])
        self.assertEqual(self.status()["rejected"], {"defects+1": 1})

    def test_four_calls_without_reply_still_list_a_call(self):  # F1: `stalled` is a notice, and the run goes on from its listed call
        for n in range(len(coverage.SIZES) + 2):
            st = self.status()
            (c,) = st["lane_calls"]
            self.assertEqual((c["part"], "defects" in st["stalled"]), (n or None, n >= len(coverage.SIZES)))
            self.lost(c)
        st = self.status()
        self.assertEqual(st["stalled"], {"defects": {"rows": 11, "spans": [["a.py", 1, 5], ["b.py", 1, 6]], "spans_omitted": 0}})
        self.assertEqual((st["blocked"], st["verify_calls"]), ("coverage-open", []))
        got = self.refused()
        self.assertEqual((got["stalled"], got["lane_calls"]), (st["stalled"], st["lane_calls"]))
        (c,) = st["lane_calls"]
        self.reply(c, self.text(c))  # one row read: the wave after it holds every open row again
        st = self.status()
        self.assertEqual((st["stalled"], len(st["lane_calls"])), ({}, 10))
        self.finish()
        self.rendered()

    def test_a_late_reply_to_an_older_call_is_progress(self):  # F1
        (first,) = self.calls()
        for _ in range(len(coverage.SIZES)):
            (c,) = self.calls()
            self.lost(c)
        self.assertEqual(list(self.status()["stalled"]), ["defects"])
        self.reply(first, self.text(first), numbers=(1, 2), inspected=[])  # the row of the probe, whose agent has not replied yet
        st = self.status()
        self.assertEqual((len(st["lane_calls"]), st["stalled"]), (10, {}))

    def test_one_failed_call_of_a_wave_does_not_stall(self):  # F1
        for _ in range(len(coverage.SIZES) - 1):
            (c,) = self.calls()
            self.lost(c)
        (c,) = self.calls()
        self.reply(c, self.text(c))
        wave = self.calls()
        self.assertEqual(len(wave), 10)
        self.lost(wave[-1])
        for c in wave[:-1]:
            self.reply(c, self.text(c))
        st = self.status()
        self.assertEqual(([self.text(c) for c in st["lane_calls"]], st["stalled"]), ([self.text(wave[-1])], {}))
        self.lost(st["lane_calls"][0])
        self.assertEqual((list(self.status()["stalled"]), len(self.calls())), (["defects"], 1))

    def test_a_corrupt_candidates_file_is_refused_not_replaced(self):
        (c,) = self.calls()
        self.reply(c, self.text(c), numbers=(1, 3), inspected=[])
        (c,) = self.calls()
        path = os.path.join(self.run_dir, "candidates.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{")
        rc, out, _ = self.ingest_raw(self.where(c), {"inspected": []})
        self.assertEqual((rc, json.loads(out)["reason"]), (1, "bad-candidates"))
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{")

    def test_a_retry_without_a_summary_keeps_the_one_it_has(self):
        (c,) = self.calls()
        for x in ({"summary": "first"}, {"inspected": []}):
            self.reply(c, self.text(c), x)
        self.assertEqual([s["text"] for s in self.rendered()["summary"]], ["first"])

    def test_a_run_of_an_older_version_is_refused(self):  # R14
        self.first()
        self.assertEqual(cli("ledger.py", ["trust", "set", "own", "--run", self.run_dir], self.repo, self.tmp)[0], 0)
        path = os.path.join(self.run_dir, "candidates.json")
        doc = tr.tp.load(self.run_dir, "candidates.json")
        for v in doc["lanes"].values():
            del v["read"]
        doc["lane_state"] = {k: "complete" for k in doc["lane_state"]}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        for sub in ("render", "status", "verdicts"):
            got = self.refused(sub)
            self.assertIn("review again", got["detail"])
            self.assertNotIn("lane_calls", got)

    def test_part_must_be_a_listed_one(self):
        for n in ("1", "0", "-1"):
            rc, out, _ = self.ingest_raw(["--part", n], {"inspected": []})
            self.assertEqual((rc, json.loads(out)["reason"]), (1, "bad-part"))

    def test_discard_removes_the_parts(self):
        self.first()
        self.assertTrue(os.listdir(os.path.join(self.run_dir, "parts")))
        self.rep("discard")
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "parts")))


class Path(Base):
    pin_args = ["a.py", "b.py"]

    def test_issue_reproduction_path(self):
        (c,) = self.calls()
        self.reply(c, self.text(c), numbers=(1, 6))
        self.assertEqual(self.spans(), [["b.py", 1, 6]])
        self.refused()


class Shards(Base):
    """Files of about 330 KB and 150 KB: two shards."""
    base_files = {"a.py": "".join("a%d = '%s'\n" % (n, "x" * 100) for n in range(2900))}
    feat_files = {"b.py": "".join("b%d = '%s'\n" % (n, "y" * 40) for n in range(2900))}

    def test_shard_is_judged_by_its_own_files(self):
        one, two = self.calls()
        self.assertEqual((one["shard"], two["shard"]), (1, 2))
        self.reply(one, self.text(one), inspected=["a.py", "b.py"])
        out = self.reply(two, self.text(one), inspected=["a.py", "b.py"])  # it read and named the files of the other shard
        self.assertEqual((out["lanes"]["defects@1"], out["lanes"]["defects@2"]), ("complete", "incomplete"))
        (c,) = self.calls()
        self.assertEqual((c["lane"], c["shard"], c["part"], self.spans("defects@2")), ("defects", 2, 1, [["b.py", 1, 2900]]))
        self.refused()

    def test_round_without_progress_shrinks(self):
        """R11: the size follows the last wave, and never grows again."""
        one, two = self.calls()
        self.reply(one, self.text(one))
        self.lost(two)
        (probe,) = self.calls()  # no agent of the lane covered anything: one piece tries the next size
        self.reply(probe, self.text(probe))
        wave = self.calls()
        sizes = [len(self.text(c).encode()) for c in [probe] + wave]
        self.assertEqual((len(wave), all(3000 < n <= 25000 for n in sizes)), (6, True), sizes)
        for c in wave[1:]:
            self.reply(c, self.text(c))
        self.lost(wave[0])
        (again,) = self.calls()  # F1: one failed call beside calls that covered rows keeps the size
        self.assertEqual(self.text(again), self.text(wave[0]))
        self.lost(again)
        (probe,) = self.calls()
        self.reply(probe, self.text(probe))
        wave = self.calls()
        self.assertEqual((len(wave), all(n <= 3000 for n in [len(self.text(c).encode()) for c in wave])), (8, True))
        for c in wave:
            self.reply(c, self.text(c), numbers=(1, 20))
        self.assertTrue(all(1 < len(self.text(c).encode()) <= 3000 for c in self.calls()))
        self.finish()
        self.assertIsNone(self.status()["blocked"])

    def test_one_row_after_lost_calls_does_not_start_a_call_per_row(self):
        one, c = self.calls()
        self.reply(one, self.text(one))
        for _ in range(len(coverage.SIZES) - 1):
            self.lost(c)
            (c,) = self.calls()
        self.reply(c, self.text(c))
        wave = self.calls()
        sizes = [len(self.text(x).encode()) for x in wave]
        self.assertEqual((len(wave) < 70, max(sizes) <= 3000, min(sizes) > 100), (True, True, True), (len(wave), sizes[:3]))
        self.finish()


class Diff(Base):
    pin_args = ["main"]
    base_files = {"a.py": "x = 1\n", "b.py": "y = 1\n"}
    feat_files = {"a.py": "x = 2\n", "b.py": "y = 2\n"}

    def test_claim_without_read_is_open_on_diff(self):
        (c,) = self.calls()
        diff = self.text(c)
        self.reply(c, diff, numbers=(1, diff.split("\n").index("+x = 2") + 1))
        self.assertEqual(self.spans(), [["b.py", 1, 1, "removed"], ["b.py", 1, 1]])
        self.refused()
        self.finish()
        self.assertEqual(self.rendered()["coverage"], {"claimed": [], "files": 2})


class Renamed(Base):
    """A scope without rows: the diff holds no hunk."""
    pin_args = ["main"]
    feat_files = {"b.py": B}

    def pin(self, args):
        self.git("rm", "-q", "b.py")
        self.git("mv", "a.py", "c.py")
        self.git("commit", "-qm", "rename")
        return super().pin(args)

    def test_rename_only_diff_is_retried_after_no_reply(self):  # F2
        (c,) = self.calls()
        self.assertEqual(coverage.scope(self.run_dir, "defects"), [])
        for _ in range(2):
            self.lost(c)
            st = self.status()
            self.assertEqual((st["lane_calls"], st["stalled"], st["blocked"]), ([c], {"defects": {"rows": 0, "spans": [], "spans_omitted": 0}}, "coverage-open"))
        self.assertEqual(self.refused()["lane_calls"], [c])
        self.reply(c, self.text(c), inspected=["c.py"])
        st = self.status()
        self.assertEqual((st["lane_calls"], st["stalled"], st["blocked"]), ([], {}, None))
        self.rendered()

    def test_a_partial_retry_leaves_a_scope_without_rows_complete(self):  # F6: one complete try is enough
        (c,) = self.calls()
        self.reply(c, inspected=["c.py"])
        rc, out, _ = self.ingest_raw(self.where(c), bug("c.py", 5, "return open(path).read()"))
        self.assertEqual((rc, len(json.loads(out)["ids"]), self.calls()), (0, 1, []), out)


class Claimed(Base):
    """A host whose transcripts the skill cannot read, and serial mode: the replies come on stdin without an agent."""

    def test_claimed_run_stays_open_until_all_claimed(self):  # R7: a name counts for the rows of its own part
        (c,) = self.calls()
        self.reply(c, inspected=["a.py"])
        self.refused()
        (c,) = self.calls()
        self.reply(c, inspected=["a.py"])
        self.assertEqual(self.spans(), [["b.py", 1, 6]])
        (c,) = self.calls()
        self.reply(c, inspected=["b.py"])
        self.assertEqual(self.calls(), [])
        self.rendered()

    def test_claimed_coverage_floor(self):
        (c,) = self.calls()
        self.reply(c)
        doc = self.rendered()
        self.assertEqual((doc["verdict"], doc["coverage"]), ("Needs discussion", {"claimed": ["defects"], "files": 2}))
        text = self.rendered("text")
        self.assertIn("coverage claimed, not verified: defects (2 files)", text)
        self.assertNotIn("No blocking findings", text)
        self.assertNotIn("every line of", text)
        self.assertTrue(json.dumps(self.rendered("sarif")).count('"coverageClaimed": ["defects"]'))


class ClaimedPart(Base):
    base_files = {"a.py": "".join("a%d = '%s'\n" % (n, "x" * 40) for n in range(400))}
    feat_files = {"b.py": "".join("b%d = '%s'\n" % (n, "y" * 40) for n in range(400))}

    def test_a_name_counts_for_the_rows_of_its_own_part(self):  # R7
        (c,) = self.calls()
        self.lost(c)
        (c,) = self.calls()
        self.assertIn('=== "b.py"', self.text(c))  # the part holds a.py and the first rows of b.py
        self.reply(c)  # it names a.py and b.py
        ((name, first, last),) = self.spans()
        self.assertEqual((name, last), ("b.py", 400))
        self.assertGreater(first, 1)


SPEC_MD = """# Title

The loader must return bytes.

- It must close the file.
- It must log each call.

Thanks for the review.
"""


class Spec(Base):
    """The Spec lane owes two things: every row of inputs/spec.md read, and an answer for each text block of the author."""
    pin_args, lane = ["main"], "spec"

    def pin(self, args):
        run = super().pin(args)
        path = os.path.join(self.repo, "local-spec.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(SPEC_MD)
        rc, out, _ = cli("ledger.py", ["build", "--run", run, "--spec", "local-spec.md"], self.repo, self.tmp)
        self.assertEqual(rc, 0, out)
        return run

    def setUp(self):
        super().setUp()
        (self.call,) = self.calls()
        self.assertEqual(self.call["lane"], "spec")
        self.input = self.text(self.call)
        rows = self.input.split("\n")
        self.at = {w: next(n for n, r in enumerate(rows, 1) if w in r) for w in ("bytes", "close", "log", "Thanks")}
        self.blocks = coverage.blocks(self.run_dir)
        self.other = [b for b in self.blocks if not b[0] <= self.at["close"] <= b[1]]  # every block but "close the file"

    def answer(self, call, met=(), none=(), read=None, **kw):
        return self.reply(call, self.text(call) if read is None else read, {"answered": {"met": list(met), "no_requirement": list(none)}}, inspected=[], **kw)

    def open_spans(self):
        return [x[1:3] for x in self.spans("spec")]

    def test_answered_by_finding_declined_entry_or_range(self):
        found = dict(bug("b.py", 2, "return 1"), category="spec-wrong", spec_line=self.at["bytes"])
        rest = [b for b in self.other if not b[0] <= self.at["bytes"] <= b[1]]
        out = self.answer(self.call, [self.at["log"]], rest, more=[found, {"declined": [{"spec_line": self.at["close"], "why": "w"}]}])
        self.assertEqual((out["lanes"]["spec"], self.calls()), ("complete", []))

    def test_a_heading_needs_an_answer(self):
        title = self.input.split("\n").index("# Title") + 1
        self.answer(self.call, [b for b in self.blocks if b[0] != title])
        self.assertEqual(self.open_spans(), [[title] * 2])

    def test_two_findings_that_differ_in_spec_line_answer_both(self):  # CR-9
        found = [dict(bug("b.py", 2, "return 1"), category="spec-wrong", spec_line=self.at[w]) for w in ("bytes", "close")]
        rest = [b for b in self.other if not b[0] <= self.at["bytes"] <= b[1]]
        out = self.answer(self.call, rest, more=found)
        self.assertEqual((out["lanes"]["spec"], self.calls()), ("complete", []))

    def test_spec_unread_input_is_incomplete(self):
        last = len(self.input.split("\n")) - 1
        out = self.answer(self.call, self.blocks, numbers=(1, self.at["close"] - 1))  # every block answered, and half of them never read
        self.assertEqual((out["lanes"]["spec"], self.open_spans()), ("incomplete", [[self.at["close"], last]]))
        self.refused()
        (c,) = self.calls()
        self.answer(c, [1])  # read now, and the answer of the agent that had not read it does not count
        self.assertEqual(self.open_spans(), [[self.at["close"], self.at["log"]], [self.at["Thanks"]] * 2])
        (c,) = self.calls()
        self.assertEqual(self.answer(c, [[1, last]])["lanes"]["spec"], "complete")

    def test_spec_block_without_answer_is_incomplete(self):
        out = self.answer(self.call, self.other)
        self.assertEqual((out["lanes"]["spec"], self.open_spans()), ("incomplete", [[self.at["close"]] * 2]))
        self.refused()
        (c,) = self.calls()
        self.assertEqual(self.answer(c, none=[self.at["close"]])["lanes"]["spec"], "complete")
        self.assertEqual(self.rendered()["verdict"], "No blocking findings")

    def test_a_retry_keeps_the_answers_of_the_first_try(self):  # F6
        entry = {"declined": [{"spec_line": self.at["bytes"], "why": "w"}]}
        rest = [b for b in self.other if not b[0] <= self.at["bytes"] <= b[1]]
        self.answer(self.call, rest, more=[entry])
        out = self.answer(self.call, [self.at["close"]])
        self.assertEqual((out["lanes"]["spec"], self.calls()), ("complete", []))
        self.answer(self.call, more=[entry])
        self.assertEqual(self.rendered()["declined"], entry["declined"])

    def test_spec_continuation_keeps_line_numbers(self):
        self.answer(self.call, self.other)
        (c,) = self.calls()
        self.assertEqual((c["prompt"].count(coverage.READ), c["prompt"].count(coverage.ROW % "`spec_line`")), (1, 1), c["prompt"])
        self.assertEqual(self.input.count(coverage.READ), 1)
        rows = self.text(c).split("\n")
        nonce = rows[1][len("<<<UNTRUSTED-"):]
        self.assertEqual(rows[1:], ["<<<UNTRUSTED-" + nonce, '=== "inputs/spec.md"', "%d\t- It must close the file." % self.at["close"], nonce + ">>>", ""])
        self.assertNotIn(nonce, self.input)
        found = dict(bug("b.py", 2, "return 1"), category="spec-wrong", spec_line=self.at["close"])
        out = self.reply(c, self.text(c), found, inspected=[])
        self.assertEqual((len(out["spec_ids"]), out["lanes"]["spec"], self.calls()), (1, "complete", []))

    def test_spec_answer_ranges_outside_input_are_rejected(self):
        last = len(self.input.split("\n")) - 1
        for bad in ([1, last + 1], last + 1, 0, [5, 4], [0, 3], True, "7", [1, 2, 3], None, [[1, 2]]):
            with self.subTest(bad):
                self.rep("discard")
                out = self.answer(self.call, [bad], self.other)
                self.assertEqual(([(r["check"], r["lane"]) for r in out["rejected"]], out["dispositions"][0]["disposition"]), ([("answered-invalid", "spec")], "downgraded"))
                self.assertEqual(self.open_spans(), [[self.at["close"]] * 2])  # the good ranges of the line count
        for bad in ([[1, last]], "all", {"meet": [[1, last]]}, {"met": 7}):
            with self.subTest(bad):
                self.rep("discard")
                out = self.reply(self.call, self.input, {"answered": bad}, inspected=[])
                self.assertEqual((out["dispositions"][0]["disposition"], out["lanes"]["spec"]), ("rejected", "incomplete"))

    def test_a_claimed_spec_lane_is_judged_by_its_answers(self):  # R7
        self.reply(self.call, None, {"answered": {"met": self.other}}, inspected=["b.py"])
        self.assertEqual(self.open_spans(), [[self.at["close"]] * 2])
        (c,) = self.calls()
        self.reply(c, None, {"answered": {"met": [self.at["close"]]}}, inspected=["b.py"])
        doc = self.rendered()
        self.assertEqual((doc["coverage"]["claimed"], doc["verdict"]), (["spec"], "Needs discussion"))


class Excluded(Base):
    """R5: a file without text, and one that the intake leaves out, are named with the reason."""
    feat_files = {"b.py": B, "n.bin": b"\0\1", "package-lock.json": "{}\n"}

    def setUp(self):
        super().setUp()
        self.finish()

    def test_excluded_files_are_named(self):
        doc = self.rendered()
        self.assertEqual(sorted(x["path"] for x in doc["not_reviewed"]), ["n.bin", "package-lock.json"])
        self.assertTrue(all(x["reason"] for x in doc["not_reviewed"]))
        text = self.rendered("text")
        for x in doc["not_reviewed"]:
            self.assertIn("%s: %s" % (x["path"], x["reason"]), text)
        self.assertIn("coverage: every line of 2 files read", text)


if __name__ == "__main__":
    unittest.main()
