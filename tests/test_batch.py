"""Batched verification (review-code-buj): run lock, verify batches, verdicts --batch, status."""
import json
import os
import subprocess
import sys
import unittest

import paths  # noqa: F401

import gitfix  # noqa: E402
import report  # noqa: E402
import test_report as tr  # noqa: E402


class Locking(tr.Lanes):
    def spawn(self, lane, text):
        e = gitfix.env()
        e["TMPDIR"] = self.tmp
        p = subprocess.Popen([sys.executable, os.path.join(tr.SCRIPTS, "report.py"), "ingest", "--run", self.run_dir,
                              "--lane", lane], cwd=self.repo, env=e, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
        p.stdin.write(text.encode())
        p.stdin.close()
        return p

    def test_two_processes_ingesting_different_lanes_keep_both(self):
        for rnd in range(6):  # the race is a window, so repeat it
            a = self.spawn("defects", tr.lines(tr.mc(2), {"inspected": ["src/calc.py"]}))
            b = self.spawn("standards", tr.lines(tr.mc(4, "lean"), {"inspected": ["src/calc.py"]}))
            outs = [(p.wait(), p.stdout.read().decode(), p.stderr.read().decode()) for p in (a, b)]
            for p in (a, b):
                p.stdout.close()
                p.stderr.close()
            self.assertEqual([o[0] for o in outs], [0, 0], (rnd, outs))
            with open(os.path.join(self.run_dir, "candidates.json"), encoding="utf-8") as fh:
                self.assertEqual(sorted(json.load(fh)["lanes"]), ["defects", "standards"], rnd)
            self.assertFalse([n for n in os.listdir(self.run_dir) if ".tmp" in n])


BIG = "def f(a):\n" + "".join("    v%d = a - %d\n    pass\n    pass\n" % (i, i) for i in range(1, 62))
OTHER = "def g(a):\n" + "".join("    w%d = a + %d\n" % (i, i) for i in range(1, 4))


def big(n):
    """Candidate n (1..61) of src/big.py: three lines apart, so none merge."""
    return dict(tr.CAND, path="src/big.py", line=3 * n - 1, quote="v%d = a - %d" % (n, n), title="t%d" % n)


class BigRun(tr.Base):
    base_files = {"src/big.py": "def f(a):\n    return a\n"}
    feat_files = {"src/big.py": BIG, "src/other.py": OTHER}

    def calls(self):
        with open(os.path.join(self.run_dir, "candidates.json"), encoding="utf-8") as fh:
            return json.load(fh)["verify_calls"]


class Batches(BigRun):
    def test_sixty_ids_on_one_path_make_twelve_calls_of_five(self):
        out = self.ingest(*[big(n) for n in range(1, 61)])
        calls = self.calls()
        self.assertEqual([len(c["ids"]) for c in calls], [5] * 12)
        self.assertEqual([c["batch"] for c in calls], list(range(1, 13)))
        self.assertEqual([i for c in calls for i in c["ids"]], out["ids"])  # queue order kept
        hand = out["handoff"]
        for c in calls:
            self.assertEqual(c["agent"], "review-code:verifier")
            self.assertEqual(c["prompt"], "Verify. Handoffs:\n" + "\n".join(
                os.path.join(hand, i + ".md") for i in c["ids"]))
            self.assertTrue(all(os.path.isfile(os.path.join(hand, i + ".md")) for i in c["ids"]))

    def test_one_shard_shares_calls_across_paths(self):  # review-code-25q
        other = dict(tr.CAND, path="src/other.py", line=2, quote="w1 = a + 1")
        out = self.ingest(big(1), big(2), other, big(3))
        self.assertEqual([len(c["ids"]) for c in self.calls()], [4])

    def test_every_candidate_is_verified_on_every_tier(self):  # gh#73: no cap cuts the queue, whatever the tier
        for tier, n in (("lean", 11), ("quick", 11), ("standard", 26), ("deep", 61)):
            tr.write_plan(self.run_dir, tier=tier)
            out = self.ingest(*[big(i) for i in range(1, n + 1)])
            self.assertEqual(len(out["ids"]), n, tier)
            self.assertNotIn("capped", out)
            calls = self.calls()
            self.assertEqual(sum(len(c["ids"]) for c in calls), len(out["ids"]), tier)
            self.assertEqual(max(len(c["ids"]) for c in calls), 5)
            self.rep("discard")

    def test_a_call_lists_one_paths_ids_together(self):
        paths = {"F-a": "b.py", "F-b": "a.py", "F-c": "b.py", "F-d": "a.py"}
        calls = report._batches([dict(id=i, axis="defects", path=p, shard=None) for i, p in paths.items()], "/h")
        self.assertEqual([c["ids"] for c in calls], [["F-b", "F-d", "F-a", "F-c"]])

    def test_shards_and_agents_never_share_a_call(self):
        calls = report._batches([dict(id="F-a", axis="defects", path="p", shard=1), dict(id="F-b", axis="defects", path="p", shard=2),
                                 dict(id="F-c", axis="spec", path="p", shard=1), dict(id="F-d", axis="defects", path="q", shard=1)], "/h")
        self.assertEqual([(c["agent"], c["ids"]) for c in calls], [("review-code:verifier", ["F-a", "F-d"]),
                         ("review-code:verifier", ["F-b"]), ("review-code:spec-verifier", ["F-c"])])

    def test_spec_ids_use_the_spec_verifier(self):
        calls = report._batches([dict(id="F-a", axis="defects", path="p", shard=None),
                                 dict(id="F-b", axis="spec", path="p", shard=None),
                                 dict(id="F-c", axis="defects", path="p", shard=2)], "/h")
        self.assertEqual([(c["agent"], c["ids"]) for c in calls], [
            ("review-code:verifier", ["F-a"]), ("review-code:spec-verifier", ["F-b"]), ("review-code:verifier", ["F-c"])])


class Verdicts(BigRun):
    def setUp(self):
        super().setUp()
        self.ids = self.ingest(*[big(n) for n in range(1, 8)])["ids"]  # batch 1: five ids, batch 2: two
        self.by = {i: n for n in range(1, 8) for i in [tr.fid("src/big.py", "bug", "v%d = a - %d" % (n, n))]}
        self.first, self.second = (c["ids"] for c in self.calls())

    def line(self, i, kind="confirmed", cite=True):
        n = self.by[i]
        ev = [{"path": "src/big.py", "line": 3 * n - 1, "quote": "v%d = a - %d" % (n, n)}] if cite else []
        return {"id": i, "verdict": kind, "evidence": ev, "reason": "r"}

    def batch(self, k, *objs, rc=0):
        r, out = self.rep("verdicts", tr.lines(*objs), extra=["--batch", str(k)])
        self.assertEqual(r, rc, out)
        return json.loads(out)

    def stored(self):
        with open(os.path.join(self.run_dir, "verdicts.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_batches_accumulate_into_one_verdicts_file(self):
        self.batch(1, *[self.line(i) for i in self.first])
        out = self.batch(2, *[self.line(i, "unverifiable", False) for i in self.second])
        self.assertEqual((out["confirmed"], out["foreign"]), (sorted(self.first), 0))
        self.assertEqual(sorted(self.stored()), sorted(self.ids))
        self.assertTrue(os.path.isfile(os.path.join(self.run_dir, "replies", "verify", "1.txt")))

    def test_a_batch_call_names_its_ids_and_keeps_unstored_ids_out_of_unverifiable(self):  # gh#21
        one = self.batch(1, *[self.line(i) for i in self.first[:4]], self.line(self.first[4], "unverifiable", False))
        self.assertEqual((one["batch_ids"], one["unverifiable"], one["no_verdict"]),
                         (sorted(self.first), [self.first[4]], sorted(self.second)))  # batch 2 is not stored yet
        two = self.batch(2, self.line(self.second[0]))
        self.assertEqual(two["batch_ids"], sorted(self.second))
        self.assertNotEqual(one["batch_ids"], two["batch_ids"])
        self.assertEqual((two["no_verdict"], two["unverifiable"]), ([self.second[1]], [self.first[4]]))  # its line never arrived
        for k in ("confirmed", "refuted", "unverifiable", "repaired", "foreign", "status"):
            self.assertIn(k, two)

    def test_the_cumulative_lists_are_named_in_stdout(self):  # gh#21
        out = self.batch(1, *[self.line(i) for i in self.first])
        self.assertEqual(out["cumulative"], ["confirmed", "refuted", "unverifiable"])

    def test_a_serial_reply_names_every_queued_id(self):  # gh#21
        out = self.verdicts(self.line(self.first[0]))
        self.assertEqual(out["batch_ids"], sorted(self.ids))
        self.assertEqual(out["no_verdict"], sorted(set(self.ids) - {self.first[0]}))

    def test_foreign_id_is_counted_and_never_applied(self):
        out = self.batch(1, *[self.line(i) for i in self.first], self.line(self.second[0], "refuted"))
        self.assertEqual((out["foreign"], out["refuted"]), (1, []))
        self.assertNotIn(self.second[0], self.stored())

    def test_resending_a_batch_replaces_it(self):
        self.batch(1, *[self.line(i) for i in self.first])
        self.batch(1, self.line(self.first[0], "unverifiable", False))
        self.assertEqual(list(self.stored()), [self.first[0]])

    def test_batched_refuted_needs_a_cite_but_serial_keeps_todays_rule(self):
        out = self.batch(1, self.line(self.first[0], "refuted", False), self.line(self.first[1], "refuted"))
        self.assertEqual(out["refuted"], [self.first[1]])
        self.assertEqual(self.stored()[self.first[0]]["verdict"], "unverifiable")
        out = self.verdicts(self.line(self.first[0], "refuted", False))
        self.assertEqual(out["refuted"], [self.first[0]])

    def reasons(self, out):
        return [(d["id"], d["disposition"], d["reason"]) for d in out["dispositions"]]

    def test_a_refutation_cited_in_another_file_stands(self):  # gh#27: the code elsewhere already covers it
        other = {"path": "src/other.py", "line": 2, "quote": "w1 = a + 1"}
        elsewhere = dict(self.line(self.first[0], "refuted"), evidence=[other])
        out = self.batch(1, elsewhere, self.line(self.first[1], "refuted"))
        self.assertEqual(out["refuted"], sorted(self.first[:2]))
        self.assertEqual(self.stored()[self.first[0]]["verdict"], "refuted")
        self.assertEqual(self.reasons(out), [(self.first[0], "accepted", None), (self.first[1], "accepted", None)])

    def test_a_single_cite_without_its_outer_list_counts(self):
        bare = lambda i, v: dict(self.line(i, v), evidence=self.line(i, v)["evidence"][0])
        out = self.batch(1, bare(self.first[0], "confirmed"), bare(self.first[1], "refuted"))
        self.assertEqual((out["confirmed"], out["refuted"]), ([self.first[0]], [self.first[1]]))

    def test_a_single_cite_in_another_file_without_its_outer_list_counts(self):  # review-code-e36a
        other = {"path": "src/other.py", "line": 2, "quote": "w1 = a + 1"}
        out = self.batch(1, dict(self.line(self.first[0]), evidence=other))
        self.assertEqual((out["confirmed"], self.stored()[self.first[0]]["cites"]), ([self.first[0]], [other]))

    def test_one_refutation_that_lists_its_cite_twice_stands(self):  # review-code-fl3y
        ln = self.line(self.first[0], "refuted")
        out = self.batch(1, dict(ln, evidence=ln["evidence"] * 2))
        self.assertEqual((out["refuted"], self.reasons(out)), ([self.first[0]], [(self.first[0], "accepted", None)]))

    def test_marked_verdict_lines_are_read(self):  # review-code-cod4
        a, b = (tr.lines(self.line(i)).strip() for i in self.first[:2])
        out = self.batch(1, "- " + a, "2. `%s`" % b)
        self.assertEqual(out["confirmed"], sorted(self.first[:2]))

    def test_a_quoted_marked_verdict_never_beats_the_own_line(self):  # review-code-cod4: "+" is how a diff under review is quoted
        quoted = tr.lines(self.line(self.first[0], "refuted")).strip()
        for mark in ("+", "- ", "> "):
            with self.subTest(mark=mark):
                out = self.batch(1, mark + quoted, self.line(self.first[0]))
                self.assertEqual((out["confirmed"], out["refuted"]), ([self.first[0]], []))

    def test_a_batched_refutation_with_no_valid_cite_is_a_visible_downgrade(self):  # gh#27
        out = self.batch(1, self.line(self.first[0], "refuted", False))
        self.assertEqual((out["refuted"], self.stored()[self.first[0]]["verdict"]), ([], "unverifiable"))
        self.assertEqual(self.stored()[self.first[0]]["downgraded"], "no-cite")
        self.assertEqual(self.reasons(out), [(self.first[0], "downgraded", "no-cite")])

    def test_a_repaired_refutation_is_downgraded_with_reason_repaired(self):  # gh#27
        i = self.first[0]
        raw = ('[["id","%s"],["verdict","refuted"],["reason","code reads "x" here"],["evidence",[[["path","src/big.py"],'
               '["line",2],["quote","v1 = a - 1"]]]]]' % i)
        out = self.batch(1, raw)
        self.assertEqual((out["refuted"], out["repaired"]), ([], 1))
        self.assertEqual(self.stored()[i]["verdict"], "unverifiable")
        self.assertEqual(self.stored()[i]["downgraded"], "repaired")
        self.assertEqual(self.reasons(out), [(i, "downgraded", "repaired")])

    def test_a_shared_cite_downgrades_both_ids_with_reason_shared_cite(self):  # gh#27
        shared = [{"path": "src/big.py", "line": 2, "quote": "v1 = a - 1"}]
        a, b = (dict(self.line(i, "refuted"), evidence=shared) for i in self.first[:2])
        out = self.batch(1, a, b)
        self.assertEqual(self.reasons(out), [(self.first[0], "downgraded", "shared-cite"),
                                             (self.first[1], "downgraded", "shared-cite")])
        self.assertEqual([self.stored()[i]["downgraded"] for i in self.first[:2]], ["shared-cite"] * 2)

    def test_the_verifier_prompts_state_the_refutation_and_quote_rules(self):  # gh#27
        for name in ("verifier", "spec-verifier"):
            with open(os.path.join(paths.AGENTS, name + ".md"), encoding="utf-8") as fh:
                text = " ".join(fh.read().split())
            for need in ("any file", "shared", "repaired"):
                self.assertIn(need, text, name)

    def test_batched_refuted_cite_cannot_serve_two_ids(self):  # review-code-8dt
        shared = [{"path": "src/big.py", "line": 2, "quote": "v1 = a - 1"}]
        a, b = (dict(self.line(i, "refuted"), evidence=shared) for i in self.first[:2])
        out = self.batch(1, a, b, self.line(self.first[2], "refuted"))
        self.assertEqual(out["refuted"], [self.first[2]])
        self.assertEqual([self.stored()[i]["verdict"] for i in self.first[:2]], ["unverifiable"] * 2)

    def test_verdicts_without_batch_refuse_in_a_parallel_plan(self):  # review-code-3k5
        self.batch(1, *[self.line(i) for i in self.first])
        with open(os.path.join(self.run_dir, "plan.json"), "w") as fh:
            json.dump({"mode": "parallel", "calls": [{"lane": "defects"}]}, fh)
        r, out = self.rep("verdicts", tr.lines(self.line(self.second[0])))
        self.assertEqual((r, json.loads(out)["reason"]), (1, "batch-required"))
        self.assertEqual(sorted(self.stored()), sorted(self.first))  # the stored batches survive

    def test_unknown_batch_refuses_and_stores_nothing(self):
        self.assertEqual(self.batch(9, self.line(self.first[0]), rc=1)["reason"], "bad-batch")
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "replies")))

    def test_serial_call_replaces_every_stored_batch(self):
        self.batch(1, *[self.line(i) for i in self.first])
        self.verdicts(self.line(self.second[0]))
        self.assertEqual(list(self.stored()), [self.second[0]])

    def test_ingest_and_discard_clear_the_stored_replies(self):
        self.batch(1, *[self.line(i) for i in self.first])
        r, out = self.rep("ingest", tr.lines(big(1)))  # review-code-edk: a lane reply after verification started refuses
        self.assertEqual((r, json.loads(out)["reason"]), (1, "late-reply"))
        self.rep("discard")
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "replies")))
        self.batch(1, self.line(self.ingest(big(1))["ids"][0]))
        self.rep("discard")
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "replies")))


class Status(Verdicts):
    def snapshot(self):
        out = {}
        for d, _, fs in os.walk(self.run_dir):
            for f in fs:
                if "tree" not in d:
                    with open(os.path.join(d, f), "rb") as fh:
                        out[os.path.join(d, f)] = fh.read()
        return out

    def test_status_lists_ids_calls_and_what_is_missing_without_writing(self):
        before = self.snapshot()
        st = self.status()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((st["ids"], st["spec_ids"], st["confirmed"], st["lane_calls"], st["stalled"]), (self.ids, [], [], [], {}))
        self.assertEqual([c["ids"] for c in st["verify_calls"]], [self.first, self.second])
        self.assertTrue(st["verify_calls"][0]["prompt"].startswith("Verify. Handoffs:\n/"))
        self.assertEqual(st["lane_state"], {"defects": "complete"})
        self.batch(1, *[self.line(i) for i in self.first])
        st = self.status()
        self.assertEqual(([c["batch"] for c in st["verify_calls"]], st["confirmed"]), ([2], sorted(self.first)))
        self.verdicts(self.line(self.second[0]))  # a serial reply covers every batch
        self.assertEqual(self.status()["verify_calls"], [])

    def test_status_before_ingest_lists_the_planned_calls_and_refuses_without_a_plan(self):
        os.remove(os.path.join(self.run_dir, "candidates.json"))
        st = self.status()
        self.assertEqual(([(c["lane"], c["agent"]) for c in st["lane_calls"]], st["blocked"], st["verify_calls"]),
                         ([("defects", "review-code:finder")], "coverage-open", []))
        os.remove(os.path.join(self.run_dir, "plan.json"))
        r, out = self.rep("status")
        self.assertEqual((r, json.loads(out)["reason"]), (1, "no-candidates"))

    def test_a_planned_lane_never_ingested_holds_the_report_back(self):
        with open(os.path.join(self.run_dir, "plan.json"), "w") as fh:
            json.dump({"calls": [{"lane": "defects", "shard": None}, {"lane": "standards", "shard": None},
                                 {"lane": "defects", "shard": 2}]}, fh)
        r, out = self.rep("render")
        got = json.loads(out)
        self.assertEqual((r, got["reason"], [(c["lane"], c["shard"]) for c in got["lane_calls"]]),
                         (1, "coverage-incomplete", [("standards", None), ("defects", 2)]))


for _name in [n for n in dir(Verdicts) if n.startswith("test_") and n not in Status.__dict__]:
    setattr(Status, _name, None)  # Status reuses Verdicts' setUp and helpers only; its own tests are the ones above


class CleanGate(tr.Lanes):  # review-code-0c4
    def plan(self, *lanes):
        with open(os.path.join(self.run_dir, "plan.json"), "w") as fh:
            json.dump({"calls": [{"lane": n, "shard": None} for n in lanes]}, fh)

    def held(self, *lanes):
        r, out = self.rep("render")
        got = json.loads(out)
        self.assertEqual((r, got["reason"], [c["lane"] for c in got["lane_calls"]]), (1, "coverage-incomplete", list(lanes)))

    def test_defects_or_spec_lane_not_ingested_gives_no_report(self):
        for planned in (("defects", "standards"), ("defects", "spec")):
            self.rep("discard")
            self.plan(*planned)
            self.lane(planned[1], {"inspected": ["src/calc.py"]})
            self.held(planned[0])

    def test_incomplete_defects_lane_gives_no_report(self):
        self.proven = False
        self.plan("defects")
        self.lane("defects")
        self.held("defects")

    def test_complete_lanes_read_clean(self):
        self.plan("defects", "standards")
        self.lane("defects", {"inspected": ["src/calc.py"]})
        self.lane("standards", {"inspected": ["src/calc.py"]})
        self.assertEqual(self.doc()["verdict"], "No blocking findings")

    def test_an_incomplete_standards_lane_gives_no_report(self):  # gh#71
        self.plan("defects", "standards")
        self.lane("defects", {"inspected": ["src/calc.py"]})
        self.proven = False
        self.lane("standards")
        self.held("standards")


if __name__ == "__main__":
    unittest.main()
