"""Hidden-text battery: each construct hides TOK from a GitHub reader, so no sink may keep it."""
import os
import sys
import unittest

import paths  # noqa: F401

import sanitize  # noqa: E402

BATTERY = [
    ("comment", "a <!-- TOK --> b"),
    ("comment_multiline", "a\n\n<!--\nTOK\n-->\n\nb"),
    ("comment_crlf", "a\r\n<!--\r\nTOK\r\n-->\r\nb"),
    ("comment_cr_only", "a\r<!-- x\rTOK -->\rb"),
    ("refcomment_hash", "a\n\n[//]: # (TOK)\n\nb"),
    ("refcomment_angle", "a\n\n[x]: <> (TOK)\n\nb"),
    ("refcomment_cr_only", "a\r[//]: # (TOK)\rb"),
    ("alt_inline", "a ![TOK](u) b"),
    ("alt_nested_brackets", "a ![x [TOK] y](u) b"),
    ("img_alt", 'a <img src="u" alt="TOK"> b'),
    ("hidden_nested", "<div hidden><div></div>TOK</div>"),
    ("font_size_zero", '<span style="font-size: 0">TOK</span>'),
    ("tags_run", "a " + "".join(chr(0xE0000 + ord(c)) for c in "TOK") + " b"),
]
# gh#118: no certain end, so every sink keeps the text and a record names it
KEPT = [
    ("comment_unclosed", "a\n\n<!-- TOK\n\nb"),
    ("display_none_unclosed", '<p style="DISPLAY:none">x\n\nTOK'),
]


def diff_of(text):
    lines = text.split("\n")
    return ("diff --git a/n.md b/n.md\n--- a/n.md\n+++ b/n.md\n@@ -0,0 +1,%d @@\n" % len(lines)
            + "".join("+" + ln + "\n" for ln in lines))


class Battery(unittest.TestCase):
    def test_hidden_constructs_never_survive(self):
        for name, text in BATTERY:
            with self.subTest(name):
                tree = sanitize.escape_for_code(sanitize.strip_hidden(text)[0])[0]
                diff = sanitize.escape_for_code(sanitize.strip_hidden_diff(diff_of(text))[0])[0]
                for sink, out in (("tree/", tree), ("change.diff", diff), ("spec.md", sanitize.sanitize_prose(text))):
                    self.assertNotIn("TOK", out, sink)
                    self.assertNotIn("\U000E0054", out, sink)
                self.assertEqual(sanitize.strip_hidden(text)[0].count("\n"), text.count("\n"))

    def test_a_construct_without_a_certain_end_is_kept_and_recorded(self):
        for name, text in KEPT:
            with self.subTest(name):
                tree, recs = sanitize.strip_hidden(text)
                diff, hits = sanitize.strip_hidden_diff(diff_of(text))
                self.assertEqual((tree, diff, sanitize.sanitize_prose(text)), (text, diff_of(text), text))
                self.assertEqual([h["kept"] for h in recs + hits], [True, True])


if __name__ == "__main__":
    unittest.main()
