"""coverage.py on real run directories: only a row that a non-error tool result returned counts as read."""
import json
import os
import re
import time
import unittest
from unittest import mock

import paths  # noqa: F401

import coverage  # noqa: E402
import ledger  # noqa: E402
import target  # noqa: E402
import gitfix  # noqa: E402
import test_report as tr  # noqa: E402  (module import: its test classes are not collected twice)
from gitfix import cli, numbered, transcript  # noqa: E402

AGENT = "a1b2c3d4e5f60718a"
FINDER = "review-code:finder"


class Base(tr.Base):
    key, kind = "defects", FINDER

    def setUp(self):
        super().setUp()
        self.config = gitfix.config(self.tmp)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.config})
        env.start()
        self.addCleanup(env.stop)
        rc, out, err = cli("plan.py", ["plan", "--run", self.run_dir], self.repo, self.tmp)
        self.assertEqual((rc, err), (0, ""), out)
        self.rows = coverage.scope(self.run_dir, self.key)
        self.all = [[1, len(self.rows)]]

    def read(self, *results, part=None, agent=AGENT):
        transcript(self.config, agent, self.kind, *results)
        return coverage.returned(self.run_dir, self.key, agent, self.kind, self.rows, part)

    def open_spans(self, *results, **kw):
        return coverage.spans(self.rows, coverage.uncovered(self.rows, self.read(*results, **kw)))


A = "import os\n\n\ndef load(path):\n    with open(path) as fh:\n        return fh.read()\n\n\ndef drop(path):\n    os.remove(path)\n"
B = "def one():\n    return 1\n"


class Tree(Base):
    pin_args = ["."]
    base_files = {"a.py": A, "b.py": B}
    feat_files = {"a.py": A + "\n\ndef last():\n    return 0\n"}  # 14 lines

    def setUp(self):
        super().setUp()
        self.text = coverage.render(self.rows, self.all)  # line 1 and line 16 are file headers

    def test_scope_file_text(self):
        self.assertEqual(self.text.split("\n")[:3] + self.text.split("\n")[15:],
                         ['=== "a.py"', "1\timport os", "2\t", '=== "b.py"', "1\tdef one():", "2\t    return 1", ""])

    def test_a_full_read_leaves_nothing(self):
        self.assertEqual(self.open_spans(numbered(self.text)), [])

    def test_partial_read_leaves_exact_ranges(self):
        self.assertEqual(self.open_spans(numbered(self.text, 1, 5), numbered(self.text, 9, 11)),
                         [["a.py", 5, 7], ["a.py", 11, 14], ["b.py", 1, 2]])

    def test_named_file_without_result_is_uncovered(self):
        self.assertEqual(self.open_spans("a.py 14L\n  fn load(path)\n  fn drop(path)\nb.py 2L", numbered(self.text, 1, 15)), [["b.py", 1, 2]])

    def test_reads_of_two_results_add_up(self):
        first = self.read(numbered(self.text, 1, 8))
        second = self.read(numbered(self.text, 9, 18), agent="b2")
        self.assertEqual(coverage.uncovered(self.rows, first + second), [])
        self.assertEqual(coverage.uncovered(self.rows, first + first), coverage.uncovered(self.rows, first))

    def test_error_results_do_not_count(self):
        whole = numbered(self.text)
        self.assertEqual(self.read({"content": whole, "is_error": True}), [])
        self.assertEqual(self.read({"content": whole, "is_error": False}), self.all)

    def test_text_the_agent_never_saw_does_not_count(self):
        """A result over the size limit: content holds a preview, toolUseResult beside it the whole text."""
        whole = numbered(self.text)
        got = self.read({"content": "<persisted-output>\nOutput too large (83.4KB). Full output saved to: /x\n\nPreview (first 2KB):\n"
                                    + numbered(self.text, 1, 3) + "\n</persisted-output>", "extra": {"toolUseResult": whole}})
        self.assertEqual(got, [[1, 2]])

    def test_cut_output_is_no_evidence(self):
        cut = "\n".join(ln[:12] for ln in numbered(self.text).split("\n"))  # as `cut -c1-12` gives it
        self.assertEqual(self.open_spans(cut), [["a.py", 1, 1], ["a.py", 4, 6], ["a.py", 9, 10], ["a.py", 13, 14], ["b.py", 1, 2]])

    def test_line_number_prefixes(self):
        whole = self.text.split("\n")[:-1]
        forms = {"Read": "%d\t%s", "ctx_read lines": "%4d| %s", "ctx_expand": "%4d|%s", "grep -n": "%d:%s", "anchored": "%d:a3ed|%s"}
        for name, form in forms.items():
            with self.subTest(name):
                self.assertEqual(self.open_spans(numbered(self.text, 2, 4, form), numbered(self.text, 17, 18, form)), [["a.py", 4, 14]])
        with self.subTest("a saved output read again"):
            self.assertEqual(self.open_spans("\n".join("%d\t%4d| %s" % (n + 7, n, ln) for n, ln in enumerate(whole, 1))), [])
        with self.subTest("an excerpt with its own numbers"):
            self.assertEqual(self.open_spans("\n".join("%d| %s" % (n, ln) for n, ln in enumerate(whole[3:], 1))), [["a.py", 1, 2]])

    def test_unnumbered_output_needs_three_rows_that_occur_once(self):
        rows = self.text.split("\n")
        self.assertEqual(self.open_spans("\n".join(rows[4:6])), coverage.spans(self.rows, self.all))
        self.assertEqual(self.open_spans("\n".join(rows[4:7])), [["a.py", 1, 3], ["a.py", 7, 14], ["b.py", 1, 2]])

    def test_an_output_without_some_lines_gives_no_credit_for_them(self):
        rows = numbered(self.text).split("\n")
        self.assertEqual(self.open_spans("\n".join(rows[:5] + ["[6 lines omitted]"] + rows[11:])), [["a.py", 5, 10]])

    def test_a_transcript_needs_the_agent_type_of_the_call(self):
        path = transcript(self.config, AGENT, "review-code:standards", numbered(self.text))
        ask = lambda agent=AGENT: coverage.returned(self.run_dir, "defects", agent, FINDER, self.rows)  # noqa: E731
        self.assertIsNone(ask())
        self.assertEqual(coverage.returned(self.run_dir, "standards", AGENT, "review-code:standards", self.rows), self.all)
        os.remove(path[:-5] + "meta.json")
        self.assertIsNone(ask())
        for bad in (None, "", "*", "../" + AGENT, "ffff"):
            self.assertIsNone(ask(bad), bad)
        transcript(self.config, AGENT, None, numbered(self.text))
        self.assertIsNone(coverage.returned(self.run_dir, "defects", AGENT, None, self.rows))  # a plan without the call names no agent

    def test_a_transcript_of_an_unknown_form_is_no_proof(self):
        path = transcript(self.config, AGENT, FINDER)
        self.assertEqual(coverage.returned(self.run_dir, "defects", AGENT, FINDER, self.rows), [])  # known form, nothing read
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('{"kind": "user", "parts": []}\n{"broken\n[]\n')
        self.assertIsNone(coverage.returned(self.run_dir, "defects", AGENT, FINDER, self.rows))

    def test_tool_results_of_an_unknown_form_are_no_proof(self):
        ask = lambda: coverage.returned(self.run_dir, "defects", AGENT, FINDER, self.rows)  # noqa: E731
        for block in ({"type": "tool_output", "content": "x"}, {"type": "tool_result", "content": {"text": "x"}}, {"type": "tool_result"}):
            path = transcript(self.config, AGENT, FINDER)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": [block]}}) + "\n")
            self.assertIsNone(ask(), block)
        transcript(self.config, AGENT, FINDER, "nothing of the scope")
        self.assertEqual(ask(), [])

    def test_tampered_scope_file_is_not_trusted(self):
        fake = '=== "a.py"\n1\tpass\n2\tpass\n3\tpass\n'
        with open(os.path.join(self.run_dir, "scope.txt"), "w", encoding="utf-8") as fh:
            fh.write(fake)
        self.assertEqual(coverage.scope(self.run_dir, "defects"), self.rows)
        self.assertEqual(coverage.uncovered(self.rows, self.read(numbered(fake))), self.all)

    def test_a_continuation_is_matched_against_its_own_text(self):
        part = [[5, 7], [15, 15]]
        text = coverage.render(self.rows, part)
        self.assertEqual(text, '=== "a.py"\n5\t    with open(path) as fh:\n6\t        return fh.read()\n7\t\n=== "b.py"\n1\tdef one():\n')
        self.assertEqual(self.read(numbered(text), part=part), part)
        self.assertEqual(self.read(numbered(text, 3, 3), part=part), [[6, 6]])

    def test_cut_covers_every_line_once(self):
        for limit in (10 ** 6, 200, 60, 1):
            with self.subTest(limit=limit):
                pieces = coverage.cut(self.rows, [[2, 9], [12, 16]], limit)
                got = [i for p in pieces for a, b in p for i in range(a, b + 1)]
                self.assertEqual(got, list(range(2, 10)) + list(range(12, 17)))
                for p in pieces:
                    one = len(p) == 1 and p[0][0] == p[0][1]
                    self.assertTrue(one or len(coverage.render(self.rows, p).encode()) <= limit, p)
        self.assertEqual(len(coverage.cut(self.rows, [[2, 9]], 1)), 8)
        self.assertEqual(coverage.cut(self.rows, [], 1), [])


SECRETS = ('import os\nTOKEN = "tok-1"\nKEY = """-----BEGIN RSA PRIVATE KEY-----\nMIIabc\nMIIdef\n-----END RSA PRIVATE KEY-----"""\n'
           "def go():\n    return TOKEN\n")


class Odd(Base):
    pin_args = ["."]
    base_files = {"note.md": "Intro\n<!-- hidden\ntext -->\nOutro\n", "secret.py": SECRETS, "wide.txt": "x" * 2500 + "\nend\n",
                  "bin.dat": b"head\n" * 2000 + b"\0", "empty.py": b"", "nu\u200bl.py": "v = 1\n", "cr.txt": "a\rb\r\nc\r\n"}
    feat_files = {"wide.txt": "x" * 2500 + "\nend\nmore\n"}

    def lines_of(self, name):
        return [(r.line, r.text) for r in self.rows if r.name == name]

    def test_redacted_and_stripped_lines_match(self):
        text = coverage.render(self.rows, self.all)
        self.assertIn("[hidden-comment removed", text)
        self.assertNotIn("text -->", text)
        seen = text.replace('"tok-1"', '"[REDACTED:API key param]"')
        self.assertEqual(self.open_spans(numbered(seen)), [])
        block = re.sub(r"-----BEGIN.*?END RSA PRIVATE KEY-----", "[REDACTED:Private key block]", seen, flags=re.S)
        self.assertLess(block.count("\n"), seen.count("\n"))
        self.assertEqual(self.open_spans(numbered(block)), [])  # lean-ctx counts a key block as one line, so later numbers move
        self.assertEqual(self.open_spans(numbered(text.replace('TOKEN = "tok-1"', 'NAME = "[REDACTED:API key param]"'))), [["secret.py", 2, 2]])
        self.assertEqual(self.open_spans("[REDACTED:Private key block]\n" * 5), coverage.spans(self.rows, self.all))

    def test_long_line_is_wrapped_and_covered(self):
        self.assertEqual([(n, len(t)) for n, t in self.lines_of("wide.txt")], [(1, 1000), (1, 1000), (1, 500), (2, 3), (3, 4)])
        text = coverage.render(self.rows, self.all)
        self.assertEqual(self.open_spans(numbered(text)), [])
        first = [i for i, r in enumerate(self.rows, 1) if r.name == "wide.txt"][1]
        part = [[first, first]]
        self.assertEqual(self.read(numbered(coverage.render(self.rows, part)), part=part), part)

    def test_hidden_name_and_line_ends(self):
        self.assertEqual(self.lines_of("nu<U+200B>l.py"), [(1, "v = 1")], {r.name for r in self.rows})
        self.assertEqual(self.lines_of("cr.txt"), [(1, "a"), (1, "b"), (2, "c")])

    def test_files_without_text_are_named_with_a_reason(self):
        tj = target.load_target(self.run_dir)
        tj["included"] = ["bin.dat", "empty.py", "gone.py", "wide.txt"]
        got = {p: (len(rows), why) for p, rows, why in coverage.files(tj, ledger.regular_blobs(tj["pinned_tree"], tj["included"], tj["repo"]))}
        self.assertEqual(got, {"bin.dat": (0, "binary"), "empty.py": (0, "empty"), "gone.py": (0, "not a regular file"), "wide.txt": (5, None)})


DUP = "class A:\n    x = 1\n\n\ndef f(a):\n    if a:\n        return 1\n\n    return 0\n"


class Diff(Base):
    base_files = {"src/a.py": DUP + "# tail\n" * 2, "src/b.py": "old = 1\nkeep = 2\n"}
    feat_files = {"src/a.py": DUP + DUP.replace("f(a)", "g(a)") + "# tail\n" * 2, "src/b.py": "new = 1\nkeep = 2\n"}

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.run_dir, "change.diff"), encoding="utf-8") as fh:
            self.text = fh.read()

    def test_hunk_rows_are_the_scope(self):
        self.assertEqual([(r.name, r.line, r.text) for r in self.rows[-3:]],
                         [("src/b.py", 1, "-old = 1"), ("src/b.py", 1, "+new = 1"), ("src/b.py", 2, " keep = 2")])
        self.assertEqual(self.open_spans(numbered(self.text)), [])
        self.assertEqual(self.open_spans(self.text), [])
        self.assertEqual(self.open_spans("\n".join(ln for ln in self.text.split("\n") if not ln.startswith(("index ", "--- ", "+++ ")))), [])

    def test_a_claim_or_a_read_of_the_file_is_no_read_of_the_diff(self):
        with open(os.path.join(self.repo, "src/a.py"), encoding="utf-8") as fh:
            self.assertEqual(coverage.uncovered(self.rows, self.read(numbered(fh.read()), "src/a.py src/b.py")), self.all)

    def test_blank_and_repeated_lines_need_a_run(self):
        """Blank rows and a block that occurs twice start no match; inside one they count."""
        twice = "+    if a:\n+        return 1\n+\n"
        text = self.text + self.text.replace("src/", "lib/")  # every hunk line occurs twice
        page = [ln.rstrip() for ln in text.split("\n")]
        self.assertEqual(coverage._match(page, [twice]), set())
        self.assertEqual(coverage._match(page, ["\n\n\n\n"]), set())
        rows = self.text.split("\n")
        blank = next(i for i, ln in enumerate(rows) if ln == " ")
        self.assertEqual(self.read("%d\t" % (blank + 1)), [])
        got = self.read(numbered(self.text, blank, blank + 2))
        self.assertEqual(sum(b - a + 1 for a, b in got), 3)

    def test_a_blank_row_alone_is_never_open(self):
        rows = [coverage.Row("a", n, t) for n, t in enumerate(("x", "", "", "y", " "), 1)]
        self.assertEqual(coverage.uncovered(rows, [[1, 1], [4, 4]]), [])
        self.assertEqual(coverage.uncovered(rows, [[1, 1]]), [[2, 5]])

    def test_removed_lines_carry_old_numbers(self):
        self.assertEqual(coverage.spans(self.rows, self.all)[-2:], [["src/b.py", 1, 1, "removed"], ["src/b.py", 1, 2]])

    def test_a_continuation_shows_line_and_sign(self):
        n = len(self.rows)
        text = coverage.render(self.rows, [[n - 2, n]])
        self.assertEqual(text, '=== "src/b.py"\n1\t-old = 1\n1\t+new = 1\n2\t keep = 2\n')
        self.assertEqual(self.read(numbered(text), part=[[n - 2, n]]), [[n - 2, n]])


class WideDiff(Base):
    base_files = {"a.txt": "start\n"}
    feat_files = {"a.txt": "start\n" + "y" * 1500 + "\n"}

    def test_a_long_diff_line_is_read_whole_or_in_pieces(self):
        with open(os.path.join(self.run_dir, "change.diff"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual([len(r.text) for r in self.rows], [6, 1001, 501])
        self.assertEqual(self.open_spans(numbered(text)), [])
        cut = "\n".join(ln[:1200] for ln in numbered(text).split("\n"))
        self.assertEqual(coverage.uncovered(self.rows, self.read(cut)), [[2, 3]])
        self.assertEqual(self.read(numbered(coverage.render(self.rows, [[3, 3]])), part=[[3, 3]]), [[3, 3]])


SPEC_MD = """# Spec input

kind: x
change_diff: y

## Commit messages
### commit abc
<<<UNTRUSTED-0a0b
# Title

First rule
goes on.
- item one
- item two
  more of two

(empty)
0a0b>>>

## Issues
none
## Spec files
### "s.md"
<<<UNTRUSTED-0a0b
(empty)
0a0b>>>

## Decision records
### "docs/adr/1.md" (0000010 bytes): record directory
<<<UNTRUSTED-0a0b
1. Use flat data
0a0b>>>
"""


class Spec(Base):
    base_files = dict(tr.BASE, **{"docs/feat.md": "Must add numbers.\n"})
    key, kind = "spec", "review-code:spec"

    def pin(self, args):
        run = super().pin(args)
        rc, out, _ = cli("ledger.py", ["build", "--run", run, "--spec", "docs/feat.md"], self.repo, self.tmp)
        self.assertEqual(rc, 0, out)
        return run

    def put(self, text):
        with open(os.path.join(self.run_dir, "inputs", "spec.md"), "w", encoding="utf-8") as fh:
            fh.write(text)
        self.rows = coverage.scope(self.run_dir, "spec")

    def test_the_whole_input_is_the_scope(self):
        with open(os.path.join(self.run_dir, "inputs", "spec.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("\n## Scope\n\nScope file: this file. Read all of it", text)
        self.assertEqual(self.open_spans(numbered(text)), [])
        self.assertEqual(self.open_spans(numbered(text, 1, 10)), [["inputs/spec.md", 11, len(self.rows)]])

    def test_a_piece_is_untrusted_and_keeps_its_line_numbers(self):
        self.put(SPEC_MD)
        part = [[11, 12]]
        text = coverage.render(self.rows, part)
        self.assertRegex(text, r'\AUNTRUSTED: .*\n<<<UNTRUSTED-([0-9a-f]{16})\n=== "inputs/spec.md"\n11\tFirst rule\n12\tgoes on\.\n\1>>>\n\Z')
        self.assertNotEqual(text, coverage.render(self.rows, part))  # a fresh mark each time
        self.assertEqual(self.read(numbered(text), part=part), part)
        for p in coverage.cut(self.rows, [[1, len(self.rows)]], 300):
            self.assertLessEqual(len(coverage.render(self.rows, p)), 300)

    def test_blocks_are_the_texts_that_need_an_answer(self):
        self.put(SPEC_MD)
        self.assertEqual(coverage.blocks(self.run_dir), [[9, 9], [11, 12], [13, 13], [14, 15]])  # line 9 is a heading

    def test_each_table_row_and_labelled_line_needs_an_answer(self):  # F3
        for text, want in (
                ("| ID | Rule |\n|----|------|\n| R1 | one |\n| R2 | two |", [[1, 1], [3, 3], [4, 4]]),
                ("ID | Rule\n---|---\nR1 | one\nR2 | two", [[1, 1], [3, 3], [4, 4]]),
                ("R5: must log\nREQ-9. must close\nAC3) must stop\n**FR-1.2:** must start\n[R7] must end\nRequirement 8: must\n  go on", [[n, n] for n in range(1, 6)] + [[6, 7]]),
                ("It must log.\nIt must close\nthe file!\n\"Must it stop?\"\nYes", [[1, 1], [2, 3], [4, 4], [5, 5]]),
                ("The loader (see R5: above) must\nreturn bytes, and version 2\nof the API stays", [[1, 3]]),
                ("### R1: must write CSV\nIt must log.", [[1, 1], [2, 2]]),
                ("It must log\n## Output\nas CSV", [[1, 1], [2, 2], [3, 3]]),
                ("It must log.[1]\nIt must close.", [[1, 1], [2, 2]]),
                ("It must log.[^1]\nIt must close.", [[1, 1], [2, 2]]),
                ("It must log.[^to-do]\nIt must close.", [[1, 1], [2, 2]]),
                ("<b>It must log.</b>\nIt must close.", [[1, 1], [2, 2]]),
                ("It must log.<br>\nIt must close.", [[1, 1], [2, 2]]),
                ('"It must log."[12]</em><br />\nIt must close.', [[1, 1], [2, 2]])):
            with self.subTest(text):
                self.put("<<<UNTRUSTED-0a0b\n%s\n0a0b>>>\n" % text)
                self.assertEqual([[a - 1, b - 1] for a, b in coverage.blocks(self.run_dir)], want)

    def test_a_long_line_splits_in_linear_time(self):
        for part in ("_", "*", "a1_", "1-", ". ", ".)", "a", "| ", "1*", ".[", ".<", ".[1]", ".</a", ".<br ", ".[^a", "</a>"):
            self.put("<<<UNTRUSTED-0a0b\n%s\n0a0b>>>\n" % (part * 200000 + "x"))
            start = time.process_time()
            coverage.blocks(self.run_dir)
            self.assertLess(time.process_time() - start, 10, part)


class SpecNamedFile(Base):
    """A reviewed file may be called like the Spec input: it is no untrusted text (CR-8)."""
    pin_args = ["inputs"]
    base_files = {"inputs/spec.md": "plain text\n"}
    feat_files = {"inputs/spec.md": "plain text\nmore\n"}

    def test_the_scope_file_is_not_fenced(self):
        self.assertTrue(coverage.render(self.rows, self.all).startswith("=== \"inputs/spec.md\"\n1\t"))


class LaneKey(unittest.TestCase):
    def test_a_key_parses_back_to_its_lane_shard_and_part(self):
        for k, text in ((("spec", None, None), "spec"), (("defects", 2, None), "defects@2"), (("defects", None, 1), "defects+1"),
                        (("standards", 12, 3), "standards@12+3")):
            with self.subTest(text):
                self.assertEqual((coverage.key(*k), coverage.parse(text)), (text, k))


class MatchEdges(unittest.TestCase):
    """What stands beside a match in a tool output is no part of it."""
    PAGE = ["a", "b", "c", "", "e", "f", ""]

    def test_one_returned_line_proves_one_row(self):
        page = ["a", "b", "foo", "c", "d", "3\tfoo"]  # line 6 reads like the tool output of line 3
        self.assertEqual(coverage._match(page, ["6\t3\tfoo"]), {6})

    def test_a_row_left_out_by_its_numbers_is_not_read(self):
        self.assertEqual(coverage._match(self.PAGE, ["3\tc\n7\t"]), {3})
        self.assertEqual(coverage._match(self.PAGE, ["3\tc\n4\t"]), {3, 4})

    def test_a_blank_line_that_the_tool_added_is_not_read(self):
        self.assertEqual(coverage._match(self.PAGE, ["a\nb\nc\n\n--- Hotspot ---"]), {1, 2, 3})
        self.assertEqual(coverage._match(self.PAGE, ["a\nb\nc\n\ne"]), {1, 2, 3, 4, 5})

    def test_a_marker_alone_stands_for_no_row(self):
        self.assertEqual(coverage._match(["a", "b", "c", "d"], ["a\nb\nc\n[REDACTED:API key param]"]), {1, 2, 3})


class Speed(unittest.TestCase):
    def test_an_8_mb_transcript_matches_in_time(self):
        page = []
        for f in range(90):
            page += ['=== "src/f%d.py"' % f] + ["%d\t    value_%d = call(%d, %d)  # %s" % (n, n, f, n, "-" * 20) for n in range(1, 500)]
        text = "\n".join(page) + "\n"
        size = len(text)
        texts = [numbered(text, a, min(a + 1499, len(page))) for a in range(1, len(page), 1500)]
        texts += [t.replace("value", "other") for t in texts] + ["\n".join(page[i:i + 1500]) for i in range(0, len(page), 1500)]
        while sum(map(len, texts)) < 8 * 10 ** 6:
            texts += texts[:10]
        self.assertGreater(size, 2 * 10 ** 6)
        start = time.perf_counter()
        got = coverage._match(page, texts)
        took = time.perf_counter() - start
        self.assertEqual(len(got), len(page))
        self.assertLess(took, 10)  # shortcut: 2 s is the goal on a developer machine, a shared CI runner gets a wide margin
        if os.environ.get("REVIEW_CODE_TIMES"):
            print("match: %.2f s" % took)


if __name__ == "__main__":
    unittest.main()
