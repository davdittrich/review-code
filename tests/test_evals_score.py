"""evals/run.py: scoring, the baseline gate, fixture checks and rescoring. Free: never invokes claude."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN = os.path.join(ROOT, "evals", "run.py")
spec = importlib.util.spec_from_file_location("evals_run", RUN)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

CASE = {
    "prompt": "p", "base_files": {}, "change_files": {"a.py": "x\n" * 40},
    "defects": [{"id": "d1", "path": "a.py", "line": 10, "end_line": 12, "lane": "defects", "categories": ["bug"]},
                {"id": "d2", "path": "a.py", "line": 30, "lane": "standards"}],
    "decoys": [{"path": "a.py", "line": 20}], "accept": [{"path": "a.py", "line": 35}],
}


def f(line, sev="required", cat="bug", path="a.py", end=None):
    d = {"path": path, "line": line, "severity": sev, "category": cat}
    if end:
        d["end_line"] = end
    return d


def doc(*fs):
    return {"schema_version": 1, "findings": list(fs)}


class Score(unittest.TestCase):
    def test_tolerance_boundary(self):
        self.assertTrue(ev.score(doc(f(8)), CASE)["hit"]["d1"])
        self.assertTrue(ev.score(doc(f(14)), CASE)["hit"]["d1"])
        s = ev.score(doc(f(7)), CASE)
        self.assertFalse(s["hit"]["d1"])
        self.assertEqual(s["fp_other"], 1)
        self.assertFalse(ev.score(doc(f(15)), CASE)["hit"]["d1"])

    def test_range_overlap(self):
        self.assertTrue(ev.score(doc(f(1, end=8)), CASE)["hit"]["d1"])

    def test_category_must_match(self):
        s = ev.score(doc(f(10, cat="security")), CASE)
        self.assertFalse(s["hit"]["d1"])
        self.assertEqual(s["fp"], 1)
        self.assertTrue(ev.score(doc(f(30, cat="anything")), CASE)["hit"]["d2"])  # no categories listed

    def test_duplicates_collapse(self):
        s = ev.score(doc(f(10), f(11), f(12)), CASE)
        self.assertEqual((s["tp"], s["fp"]), (1, 0))

    def test_decoy_and_unseeded_fp(self):
        s = ev.score(doc(f(20), f(39)), CASE)
        self.assertEqual((s["fp_decoy"], s["fp_other"], s["tp"]), (1, 1, 0))
        self.assertEqual(ev.score(doc(f(10, path="b.py")), CASE)["fp"], 1)

    def test_accept_neutral(self):
        s = ev.score(doc(f(35)), CASE)
        self.assertEqual((s["tp"], s["fp"]), (0, 0))

    def test_nit_and_noted_ignored(self):
        s = ev.score(doc(f(10, sev="nit"), f(39, sev="noted")), CASE)
        self.assertEqual((s["tp"], s["fp"]), (0, 0))

    def test_empty_doc_and_error_run(self):
        s = ev.score(doc(), CASE)
        self.assertEqual((s["tp"], s["fp"]), (0, 0))
        self.assertIsNone(ev.score(None, CASE))
        self.assertIsNone(ev.score({"verdict": "x"}, CASE))

    def test_lane_filter_makes_other_lanes_neutral(self):
        s = ev.score(doc(f(10), f(30, cat="convention")), CASE, lane="standards")
        self.assertEqual(list(s["hit"]), ["d2"])
        self.assertEqual((s["tp"], s["fp"]), (1, 0))

    def test_also_location(self):
        case = dict(CASE, defects=[{"id": "d", "path": "a.py", "line": 5, "lane": "defects", "also": [{"path": "a.py", "line": 25}]}])
        self.assertTrue(ev.score(doc(f(26)), case)["hit"]["d"])

    def test_no_defect_case(self):
        case = dict(CASE, defects=[], decoys=[], accept=[])
        agg = ev.aggregate([ev.score(doc(), case), ev.score(doc(f(3)), case)])
        self.assertIsNone(agg["recall"])
        self.assertEqual(ev.gate(agg, case, None)[0], "RED")
        agg = ev.aggregate([ev.score(doc(), case)] * 2)
        self.assertEqual(ev.gate(agg, case, None)[0], "GREEN")

    def test_no_defect_case_in_lane_mode_is_never_above_amber(self):
        case = dict(CASE, defects=[], decoys=[], accept=[])
        clean = ev.aggregate([ev.score(doc(), case, "standards")] * 2)
        self.assertEqual(ev.gate(clean, case, None, "standards")[0], "AMBER")
        dirty = ev.aggregate([ev.score(doc(f(3)), case, "standards")])
        self.assertEqual(ev.gate(dirty, case, None, "standards")[0], "RED")

    def test_aggregate_pools_and_flags_errors(self):
        a = ev.aggregate([ev.score(doc(f(10), f(39)), CASE), None, ev.score(doc(f(30)), CASE)])
        self.assertEqual((a["n_runs"], a["errors"], a["hits"], a["n"]), (2, 1, 2, 4))
        self.assertEqual(a["defects"], {"d1": [1, 2], "d2": [1, 2]})
        self.assertAlmostEqual(a["precision"], 2 / 3)
        self.assertEqual(ev.gate(ev.aggregate([None]), CASE, None)[0], "ERROR")
        self.assertIsNone(ev.aggregate([ev.score(doc(), CASE)])["precision"])


class Gate(unittest.TestCase):
    def test_worked_numbers(self):
        p = [ev.gate_p(h, 3, 3, 3) for h in (0, 1, 2, 3)]
        self.assertAlmostEqual(p[0], 0.008)
        self.assertAlmostEqual(p[1], 0.104)
        self.assertAlmostEqual(p[2], 0.488)
        self.assertAlmostEqual(p[3], 1.0)
        self.assertEqual([ev.status_of(x) for x in p], ["RED", "AMBER", "GREEN", "GREEN"])

    def test_gate_against_baseline(self):
        case = dict(CASE, defects=[CASE["defects"][0]], decoys=[], accept=[])
        base = {"hits": 3, "n": 3, "defects": {"d1": [3, 3]}}
        red = ev.aggregate([ev.score(doc(), case)] * 3)
        self.assertEqual(ev.gate(red, case, base)[0], "RED")
        self.assertEqual(ev.gate(red, case, None)[0], "NEW")

    def test_cheap_never_above_amber(self):
        base = {"hits": 3, "n": 6, "defects": {"d1": [3, 3], "d2": [0, 3]}}
        agg = ev.aggregate([ev.score(doc(f(30)), CASE, "standards")])
        st, p = ev.gate(agg, CASE, base, "standards")
        self.assertEqual(st, "AMBER")
        self.assertIsNotNone(p)


class Cases(unittest.TestCase):
    def test_five_cases_valid_and_lint_clean(self):
        cases = ev.load_cases()
        self.assertEqual(set(cases), {"defects-py-seeded", "claim-walk-pr", "seam-deferral", "enum-fix-stale-test", "clean-diff-negative"})
        for n, c in cases.items():
            self.assertEqual(ev.check_case(c), [], n)
            self.assertEqual(ev.lint_case(n, c), [], n)
        self.assertEqual(cases["clean-diff-negative"]["defects"], [])

    def test_lint_cli(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ev.main(["lint"]), 0)
        self.assertIn("0 problem", out.getvalue())

    def test_non_string_change_message_is_a_schema_error_not_a_crash(self):
        self.assertEqual(ev.lint_case("a-b", CASE), [])
        for v in (1, None, ["x"]):
            self.assertEqual(ev.lint_case("a-b", dict(CASE, change_message=v)), ["change_message must be a string"])

    def test_lint_rejects_decoy_within_tolerance_of_a_defect(self):
        c = json.loads(json.dumps(CASE))
        for line in (10 - ev.TOL, 12 + ev.TOL):
            c["decoys"] = [{"path": "a.py", "line": line}]
            self.assertTrue(any("decoy" in e for e in ev.lint_case("x", c)), line)
        c["decoys"] = [{"path": "a.py", "line": 10 - ev.TOL - 1}]
        self.assertEqual(ev.lint_case("x", c), [])

    def test_lint_rejects_leak_and_bad_schema(self):
        c = json.loads(json.dumps(CASE))
        c["change_files"]["a.py"] = "x\n" * 8 + "# seeded bug\n" + "x\n" * 31
        self.assertTrue(any("leaking" in e for e in ev.lint_case("ok-name", c)))
        c = json.loads(json.dumps(CASE))
        c["defects"][0]["line"] = 99
        self.assertTrue(ev.check_case(c))
        c = json.loads(json.dumps(CASE))
        c["defects"][1]["lane"] = "nope"
        self.assertTrue(ev.check_case(c))
        self.assertTrue(ev.check_case(dict(CASE, extra=1)))


class Driver(unittest.TestCase):
    def test_import_has_no_side_effect_and_baseline_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = "import importlib.util as u; s = u.spec_from_file_location('r', %r); m = u.module_from_spec(s); s.loader.exec_module(m)" % RUN
            p = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual((p.returncode, p.stdout, p.stderr, os.listdir(tmp)), (0, b"", b"", []))
        with open(os.path.join(ROOT, "evals", "baseline.json"), encoding="utf-8") as fh:
            self.assertIn("version", json.load(fh))

    def test_extract_doc(self):
        text = 'noise {"a": 1} ```json\n' + json.dumps(doc(f(10))) + '\n``` tail'
        self.assertEqual(len(ev.extract_doc(text)["findings"]), 1)
        self.assertIsNone(ev.extract_doc("no json here"))

    def test_extract_doc_reads_the_report_file_named_by_a_status_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "report.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(doc(f(10)), fh)
            line = json.dumps({"status": "ok", "report": path, "verdict": "x", "findings": 1, "not_run": []})
            self.assertEqual(len(ev.extract_doc(line)["findings"]), 1)

    def test_a_long_report_can_be_rescored_after_its_repository_is_gone(self):
        def reply(repo, *_):
            path = os.path.join(repo, "report.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(doc(f(10)), fh)
            return json.dumps({"status": "ok", "report": path, "findings": 1}), None
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ev, "OUT", tmp), \
                mock.patch.object(ev, "copy_plugin"), mock.patch.object(ev, "build_repo"), mock.patch.object(ev, "run_claude", reply):
            live, _ = ev.run_cases(["c"], {"c": CASE}, 1, None, "s")
            self.assertIsNotNone(live["c"][0])
            self.assertEqual(ev.rescore(os.path.join(tmp, "s"), ["c"], {"c": CASE}, None), live)

    def test_rescore_canned_documents(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = ev.load_cases("defects-py-seeded")["defects-py-seeded"]
            d = os.path.join(tmp, "defects-py-seeded")
            os.makedirs(d)
            hit = {"path": "app/pager.py", "line": 3, "severity": "required", "category": "bug"}
            for i, text in enumerate(["```json\n" + json.dumps(doc(hit)) + "\n```", "garbled"]):
                with open(os.path.join(d, "run%d.json" % i), "w") as fh:
                    json.dump({"text": text}, fh)
            old, ev.BASELINE = ev.BASELINE, os.path.join(tmp, "no-baseline.json")  # a real --accept must not turn this red
            self.addCleanup(setattr, ev, "BASELINE", old)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = ev.main(["--rescore", tmp, "--case", "defects-py-seeded"])
            self.assertEqual(rc, 0, out.getvalue())
            self.assertIn("recall 1/3", out.getvalue())
            self.assertIn("errors=1", out.getvalue())
            self.assertIn("slice-off-by-one=1/1", out.getvalue())
            self.assertEqual(ev.score(ev.extract_doc("garbled"), case), None)

    def test_cheap_with_no_standards_case_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()) as err, mock.patch.object(ev, "run_cases") as paid:
            rc = ev.main(["--cheap", "--case", "enum-fix-stale-test", "--yes"])
        self.assertEqual((rc, paid.called), (2, False))
        self.assertIn("no case with a standards defect", err.getvalue())

    def test_noninteractive_needs_yes(self):
        with contextlib.redirect_stderr(io.StringIO()) as err, mock.patch.object(ev, "run_cases") as paid, \
                mock.patch.object(ev.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(sys, "stdin", io.StringIO()):
            rc = ev.main(["--case", "clean-diff-negative", "--runs", "1"])
        self.assertEqual((rc, paid.called), (2, False))
        self.assertIn("pass --yes", err.getvalue())


class RunClaude(unittest.TestCase):
    def test_the_skill_tool_is_allowed(self):
        done = mock.Mock(stdout=b'{"result": "x", "total_cost_usd": 0}', stderr=b"", returncode=0)
        with mock.patch.object(ev.subprocess, "run", return_value=done) as run:
            ev.run_claude("r", "p", {"prompt": "q"}, False)
        cmd = run.call_args[0][0]
        self.assertIn("Skill", cmd[cmd.index("--allowedTools") + 1:])

    def test_a_failed_call_that_printed_a_result_still_raises(self):
        done = mock.Mock(stdout=b'{"result": "limit reached"}', stderr=b"", returncode=1)
        with mock.patch.object(ev.subprocess, "run", return_value=done), self.assertRaisesRegex(RuntimeError, "limit reached"):
            ev.run_claude("r", "p", {"prompt": "q"}, False)

    def test_a_failed_call_names_its_reason_and_keeps_its_cost(self):
        usage = {"usage": "u" * 400, "total_cost_usd": 1.5}
        for obj, said in ((dict(result="usage limit reached", **usage), "usage limit reached"),
                          (dict(usage, subtype="error_max_turns"), "error_max_turns"),
                          (dict(usage, result=None, subtype="error_max_turns"), "error_max_turns")):
            done = mock.Mock(stdout=json.dumps(obj).encode(), stderr=b"", returncode=1)
            with self.subTest(obj=obj), mock.patch.object(ev.subprocess, "run", return_value=done), \
                    self.assertRaisesRegex(RuntimeError, said) as got:
                ev.run_claude("r", "p", {"prompt": "q"}, False)
            self.assertEqual(got.exception.cost, 1.5)


class Paid(unittest.TestCase):
    """main() with the paid call faked: baseline writing, neutral repo names, per-case meta."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.base = os.path.join(self.tmp, "baseline.json")
        self.repos = []
        for name, val in (("BASELINE", self.base), ("OUT", os.path.join(self.tmp, "out"))):
            self.addCleanup(setattr, ev, name, getattr(ev, name))
            setattr(ev, name, val)
        for name, val in (("copy_plugin", lambda d: os.makedirs(d)), ("build_repo", lambda c, r: None)):
            self.addCleanup(setattr, ev, name, getattr(ev, name))
            setattr(ev, name, val)
        self.addCleanup(setattr, ev, "run_claude", ev.run_claude)
        p = mock.patch.object(ev.shutil, "which", return_value="/bin/claude")
        p.start()
        self.addCleanup(p.stop)

    def fake(self, fail_on=(), cost=1.0):
        calls = []

        def run_claude(repo, plugin, case, lean):
            self.repos.append(repo)
            calls.append(repo)
            if len(calls) in fail_on:
                raise RuntimeError("boom")
            return "```json\n" + json.dumps(doc()) + "\n```", cost
        ev.run_claude = run_claude

    def main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return ev.main(["--yes", "--runs", "2"] + list(args))

    def test_a_failed_run_keeps_text_and_cost_and_stays_an_error(self):
        def run_claude(repo, plugin, case, lean):
            e = RuntimeError("claude exited 1")
            e.text, e.cost = json.dumps(doc()), 0.5
            raise e
        ev.run_claude = run_claude
        name, cases = "clean-diff-negative", ev.load_cases()
        scores, costs = ev.run_cases([name], cases, 1, False, "s")
        self.assertEqual((scores, costs), ({name: [None]}, {name: 0.5}))
        with open(os.path.join(ev.OUT, "s", name, "run0.json")) as fh:
            self.assertEqual(json.load(fh)["text"], json.dumps(doc()))
        self.assertEqual(ev.rescore(os.path.join(ev.OUT, "s"), [name], cases, None), {name: [None]})

    def test_accept_refused_when_every_call_failed(self):
        self.fake(fail_on=(1, 2))
        self.assertEqual(self.main("--case", "clean-diff-negative", "--accept"), 2)
        self.assertFalse(os.path.exists(self.base))

    def test_accept_refused_on_a_partial_error(self):
        self.fake(fail_on=(2,))
        self.assertEqual(self.main("--case", "clean-diff-negative", "--accept"), 2)
        self.assertFalse(os.path.exists(self.base))

    def test_accept_writes_per_run_cost_and_per_case_meta(self):
        self.fake()
        self.assertEqual(self.main("--case", "clean-diff-negative", "--accept"), 0)
        with open(self.base) as fh:
            b = json.load(fh)
        c = b["cases"]["clean-diff-negative"]
        self.assertEqual((c["n_runs"], c["cost"]), (2, 1.0))
        self.assertTrue(c["meta"]["tiers_hash"])
        self.assertNotIn("git_sha", b["meta"])

    def test_accept_one_case_keeps_other_cases_meta(self):
        with open(self.base, "w") as fh:
            json.dump({"version": 1, "meta": {}, "cases": {"other": {"meta": {"tiers_hash": "stale"}}}}, fh)
        self.fake()
        self.assertEqual(self.main("--case", "clean-diff-negative", "--accept"), 0)
        with open(self.base) as fh:
            b = json.load(fh)
        self.assertEqual(b["cases"]["other"]["meta"], {"tiers_hash": "stale"})
        self.assertTrue(any("stale" in w and "other" in w for w in ev.meta_warnings(b)))

    def test_a_case_without_its_own_meta_asks_for_re_accept_not_a_drift_claim(self):
        w = ev.meta_warnings({"meta": {"tiers_hash": "old"}, "cases": {"a": {}, "b": {"meta": {}}}})
        self.assertEqual(w, ["baseline a predates per-case meta: re-accept it", "baseline b predates per-case meta: re-accept it"])
        self.assertEqual(ev.meta_warnings({"meta": {}, "cases": {}}), [])

    def test_run_cases_sums_the_reported_cost_per_case(self):
        self.fake(cost=0.25)
        _, costs = ev.run_cases(["clean-diff-negative"], ev.load_cases(), 3, False, "s")
        self.assertEqual(costs, {"clean-diff-negative": 0.75})
        self.assertEqual(len(self.repos), 3)

    def test_an_errored_run_does_not_stop_the_sweep_and_makes_the_case_cost_unknown(self):
        self.fake(fail_on=(2,), cost=0.1)
        _, costs = ev.run_cases(["clean-diff-negative"], ev.load_cases(), 3, False, "s")
        self.assertEqual(len(self.repos), 3)
        self.assertIsNone(costs["clean-diff-negative"])

    def test_unknown_cost_is_stored_as_none_not_zero(self):
        self.fake(cost=None)
        self.assertEqual(self.main("--case", "clean-diff-negative", "--accept"), 0)
        with open(self.base) as fh:
            self.assertIsNone(json.load(fh)["cases"]["clean-diff-negative"]["cost"])

    def test_one_unknown_cost_among_three_runs_makes_the_case_cost_none_not_a_partial_mean(self):
        # review-code-ym4k: by design (a timed-out run would be understated); pins the --runs 3 partial case
        self.fake()
        costs = iter((0.25, None, 0.25))
        ev.run_claude = lambda repo, plugin, case, lean: ("```json\n" + json.dumps(doc()) + "\n```", next(costs))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = ev.main(["--yes", "--runs", "3", "--case", "clean-diff-negative", "--accept"])
        self.assertEqual(rc, 0)
        with open(self.base) as fh:
            self.assertIsNone(json.load(fh)["cases"]["clean-diff-negative"]["cost"])

    def test_a_zero_or_missing_baseline_cost_estimates_as_the_heuristic(self):
        for c in (0.0, None):
            base = {"cases": {"a": {"cost": c}}}
            self.assertEqual(ev.estimate(["a"], 2, base, False), 2 * ev.HEURISTIC_USD["full"])
        self.assertEqual(ev.estimate(["a"], 2, {"cases": {"a": {"cost": 0.5}}}, False), 1.0)

    def test_estimate_line_is_labelled_for_a_zero_baseline_cost(self):
        with open(self.base, "w") as fh:
            json.dump({"version": 1, "meta": {}, "cases": {"clean-diff-negative": {"cost": 0.0}}}, fh)
        self.fake()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            ev.main(["--yes", "--runs", "1", "--case", "clean-diff-negative"])
        self.assertIn("heuristic", out.getvalue().splitlines()[0])

    def test_repo_dir_does_not_name_the_case(self):
        self.fake()
        self.main("--case", "defects-py-seeded")
        self.assertEqual(len(self.repos), 2)
        for r in self.repos:
            self.assertNotRegex(os.path.relpath(r, tempfile.gettempdir()), r"defects|seeded|stale|enum|clean")  # not the TMPDIR's name


class MainFlags(unittest.TestCase):
    """main() argument handling on a tmp case dir and baseline, with `claude` never touched."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        os.makedirs(os.path.join(self.tmp, "cases"))
        with open(os.path.join(self.tmp, "cases", "nodef.json"), "w") as fh:
            json.dump({"prompt": "p", "base_files": {}, "change_files": {"a.py": "x\n"}}, fh)  # no "defects" key
        self.empty = os.path.join(self.tmp, "empty")
        os.makedirs(self.empty)
        for name, val in (("CASES", os.path.join(self.tmp, "cases")), ("BASELINE", os.path.join(self.tmp, "b.json")),
                          ("claude_version", lambda: None)):
            self.addCleanup(setattr, ev, name, getattr(ev, name))
            setattr(ev, name, val)

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ev.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_cheap_accepts_a_case_without_a_defects_key(self):
        rc, out, _ = self.main("--cheap", "--rescore", self.empty)
        self.assertIn(rc, (0, 1))
        self.assertIn("nodef", out)

    def test_cheap_estimate_is_always_labelled_heuristic(self):
        with open(ev.BASELINE, "w") as fh:
            json.dump({"version": 1, "meta": {}, "cases": {"nodef": {"cost": 2.0}}}, fh)
        with mock.patch.object(ev.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(ev, "run_cases", return_value=({"nodef": []}, {"nodef": 0.0})):
            rc, out, _ = self.main("--cheap", "--yes")
        self.assertIn(rc, (0, 1))
        self.assertIn("(heuristic, no baseline cost)", out)

    def test_accept_with_rescore_is_rejected(self):
        rc, _, err = self.main("--rescore", self.empty, "--accept")
        self.assertEqual(rc, 2)
        self.assertIn("--accept", err)
        self.assertFalse(os.path.exists(ev.BASELINE))


class TiersHash(unittest.TestCase):
    def test_hash_is_a_string_and_follows_tiers(self):
        h = ev.tiers_hash()
        self.assertTrue(isinstance(h, str) and h)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        sc = os.path.join(d, "skills", "review-code", "scripts")
        shutil.copytree(os.path.join(ROOT, "skills", "review-code", "scripts"), sc, ignore=shutil.ignore_patterns("__pycache__"))
        with open(os.path.join(sc, "plan.py"), "a") as fh:
            fh.write("\nTIERS = dict(TIERS, zz_extra=1)\n")
        old, ev.ROOT = ev.ROOT, d
        try:
            h2 = ev.tiers_hash()
        finally:
            ev.ROOT = old
        self.assertNotEqual(h, h2)


if __name__ == "__main__":
    unittest.main()
