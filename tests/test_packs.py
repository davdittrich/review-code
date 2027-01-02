"""Domain packs and the smell baseline: format, categories and ccr-contract coverage (LANE-06, LANE-02)."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REFS = os.path.join(ROOT, "skills", "review-code", "references")
import paths  # noqa: F401

import plan  # noqa: E402
import report  # noqa: E402

PACK_NAMES = ("security-owasp", "concurrency", "api-compat", "data-migrations", "llm-generated-code",
              "python", "r", "js-ts", "sql", "test-quality")
BANNED = re.compile(r"slop|lazy|lazi", re.IGNORECASE)  # D-14: internal pejoratives never ship
BULLET_CAT = re.compile(r"\(`([a-z-]+)`\)\s*$")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def pack_path(name):
    return os.path.join(REFS, "packs", name + ".md")


def sections(text):
    """{heading: [lines]} for the `## ` sections, in file order."""
    out, cur = {}, None
    for line in text.splitlines()[1:]:
        if line.startswith("## "):
            cur = out.setdefault(line[3:].strip(), [])
        elif cur is not None:
            cur.append(line)
    return out


def bullets(lines):
    return [x for x in lines if x.startswith("- ")]


class Structure(unittest.TestCase):
    def packs(self):
        return [n for n in PACK_NAMES if os.path.exists(pack_path(n))]

    def test_pack_format(self):
        for name in self.packs():
            with self.subTest(pack=name):
                text = read(pack_path(name))
                lines = text.splitlines()
                self.assertEqual(lines[0], "# Pack: " + name)
                self.assertLessEqual(len(lines), 60)
                secs = sections(text)
                self.assertEqual(list(secs)[-3:], ["Checks", "Do not flag", "Sources"])
                self.assertGreaterEqual(len(bullets(secs["Do not flag"])), 2)
                self.assertGreaterEqual(len(bullets(secs["Sources"])), 1)
                self.assertGreaterEqual(len(bullets(secs["Checks"])), 2)

    def test_every_check_is_taken_by_a_lane(self):
        taken = re.search(r"take their ([^;]*) checks;", " ".join(read(os.path.join(paths.AGENTS, "standards.md")).split())).group(1)
        owned = set(report.LANE_CATEGORIES["defects"]) | set(re.findall(r"`([a-z]+)`", taken))
        for name in self.packs():
            for b in bullets(sections(read(pack_path(name)))["Checks"]):
                with self.subTest(pack=name, check=b[:50]):
                    m = BULLET_CAT.search(b)
                    self.assertIsNotNone(m, "check must end with its category in backticks")
                    self.assertIn(m.group(1), owned)

    def test_smell_baseline(self):
        text = read(os.path.join(REFS, "smells.md"))
        self.assertEqual(text.splitlines()[0], "# Code smells")
        smells = bullets(sections(text)["Smells"])
        self.assertEqual(len(smells), 13)
        for b in smells:
            self.assertRegex(b, r"\(`smell`\)\s*$")
            self.assertIn("->", b)  # what it is -> how to fix it
        mixed = [b for b in smells if b.startswith("- **Mixed Jobs**")]
        self.assertEqual(len(mixed), 1)
        self.assertNotRegex(mixed[0].lower(), r"\blines?\b")  # split by job, never by line count
        self.assertRegex(text, r"Mixed Jobs[^\n]*project addition")
        low = text.lower()
        for phrase in ("judgement call", "repo standard", "overrides", "tooling", "never a blocking"):
            self.assertIn(phrase, low)

    # documentation check: pins wording, not behaviour (WR-03)
    def test_no_internal_pejoratives(self):
        for path in [pack_path(n) for n in self.packs()] + [os.path.join(REFS, "smells.md")]:
            with self.subTest(path=os.path.basename(path)):
                self.assertIsNone(BANNED.search(read(path)))


class BracePattern(unittest.TestCase):
    def test_the_format_brace_pattern_stops_at_the_next_brace(self):
        rx = [p[2] for p in plan.PACKS if p[0] == "security-owasp"][0]
        self.assertEqual(rx.pattern.count("[^}]"), 0)  # quadratic per start on a line of `select{`
        for t, hit in (("select {a}", 1), ("update t{ {x}", 1), ("delete from {}", 1), ("select {a", 0), ("select a}", 0)):
            self.assertEqual(bool(rx.search(t)), bool(hit), t)


class ContractCoverage(unittest.TestCase):
    """Every ccr-contract row that routes to a named pack has that pack's file (wording is a reviewer step)."""
    ROUTES = {"python pack": "python", "r pack": "r", "js/ts pack": "js-ts", "sql pack": "sql",
              "security pack": "security-owasp", "llm-generated-code pack": "llm-generated-code"}

    def routed(self):
        out = {}
        for line in read(os.path.join(ROOT, "docs", "ccr-contract.md")).splitlines():
            cols = [c.strip() for c in line.strip().strip("|").split("|")]
            if not line.startswith("| L") or len(cols) != 6:
                continue
            for key, stem in self.ROUTES.items():
                if key in cols[4].lower():
                    out.setdefault(stem, []).append(cols[0])
        return out

    def test_every_routed_pack_exists(self):
        routed = self.routed()
        self.assertEqual(set(routed), set(self.ROUTES.values()))  # parser found a row for each routed pack
        for stem, rows in routed.items():
            with self.subTest(pack=stem, rows=rows):
                self.assertTrue(os.path.exists(pack_path(stem)))

    def test_all_named_packs_exist(self):
        packs_dir = os.path.join(REFS, "packs")
        self.assertEqual(sorted(f[:-3] for f in os.listdir(packs_dir) if f.endswith(".md")), sorted(PACK_NAMES))


class PathRouting(unittest.TestCase):
    """A path alone loads the pack that its text says applies by path (review-code-sel)."""

    def packs(self, path):
        return [n for n, _ in plan._match_packs([path], {}, False)]

    def test_alembic_change_loads_data_migrations(self):
        for path in ("alembic/versions/0001_add.py", "svc/alembic/env.py"):
            self.assertIn("data-migrations", self.packs(path), path)

    def test_rmarkdown_loads_the_r_pack(self):
        for path in ("analysis.Rmd", "docs/report.rmd"):
            self.assertIn("r", self.packs(path), path)

    def test_security_path_words_load_security_owasp(self):
        for path in ("auth/session.py", "src/upload_handler.js", "lib/crypto.go"):
            self.assertIn("security-owasp", self.packs(path), path)
        self.assertNotIn("security-owasp", self.packs("src/calc.py"))
        self.assertNotIn("security-owasp", self.packs("migrations/001_add.sql"))


class ContentRouting(unittest.TestCase):
    def packs(self, path, text):
        return [n for n, _ in plan._match_packs([path], {path: [(1, text)]}, False)]

    def test_a_query_in_code_loads_the_sql_pack(self):
        for path, text in (("app.py", 'cur.execute(q)'), ("app.py", "self._conn.cursor().execute(q)"), ("app.py", 'c.execute("insert into t values (1)")'), ("app.py", "c.execute(f'UPDATE tbl SET a = 1')"),
                           ("views.py", "for b in Book.objects.all():"), ("a.ts", 'const q = "SELECT a FROM t"')):
            self.assertIn("sql", self.packs(path, text), text)
        for text in ("x = select(a, from_=b)", "self.objects.append(x)", "tree.query(point)", "Command().execute()", "task.execute('update')", "from git.objects.base import Object"):
            self.assertNotIn("sql", self.packs("app.py", text), text)
        self.assertIn("sql", self.packs("a.js", "const r = await pool.query(q)"))

    def test_truncate_in_sql_loads_data_migrations(self):
        self.assertIn("data-migrations", self.packs("clean.sql", "TRUNCATE TABLE t;"))


class TestQualityPack(unittest.TestCase):
    def packs(self, *paths):
        return [n for n, _ in plan._match_packs(list(paths), {}, False)]

    def test_test_files_load_it_and_source_files_do_not(self):
        for path in ("test_calc.py", "calc_test.go", "src/app.test.ts", "a/b.spec.js", "tests/helper.rb",
                     "web/__tests__/x.js", "spec/user_spec.rb", "Api/UserTests.cs"):
            self.assertIn("test-quality", self.packs(path), path)
        for path in ("src/calc.py", "lib/contest.py", "README.md"):
            self.assertNotIn("test-quality", self.packs(path), path)

    def test_existing_packs_keep_their_order_and_llm_stays_last(self):
        names = [r[0] for r in plan.PACKS]
        self.assertEqual(names[:8], list(PACK_NAMES[:0]) + ["python", "r", "js-ts", "sql", "data-migrations",
                                                            "security-owasp", "concurrency", "api-compat"])
        self.assertEqual(names[-1], plan.LLM_PACK)
        self.assertIn("test-quality", names)

    def test_checks_are_test_category_and_severity_rule_is_stated(self):
        text = read(pack_path("test-quality"))
        for b in bullets(sections(text)["Checks"]):
            self.assertRegex(b, r"\(`test`\)\s*$")
        self.assertGreaterEqual(len(bullets(sections(text)["Checks"])), 6)
        self.assertIn("suggestion", text)
        self.assertIn("convention", text)

    def test_do_not_flag_covers_swallowed_exception_and_scopes_fuzz_to_input_coverage(self):
        dnf = " ".join(" ".join(sections(read(pack_path("test-quality")))["Do not flag"]).split())
        self.assertIn("swallowed exception", dnf)
        self.assertIn("For input-coverage checks, property-based or fuzz tests", dnf)
        self.assertNotIn("- Property-based or fuzz tests,", dnf)

    def test_pack_cap_drops_the_pack_matching_fewest_files_not_a_named_one(self):
        files = ["a.py", "q.sql", "r.sql"]  # the reverse of the PACKS order
        self.assertEqual([n for n, _ in plan._match_packs(files, {}, False)], ["sql", "python"])
        text = " ".join(read(os.path.join(REFS, "lanes.md")).split())
        self.assertIn("most files first", text)

    def test_lanes_md_lists_the_name(self):
        self.assertIn("`test-quality`", read(os.path.join(REFS, "lanes.md")))


if __name__ == "__main__":
    unittest.main()
