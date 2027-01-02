"""Untrusted-text helpers: stdlib only, Python 3.9 grammar.

Prose from the change author is stripped (sanitize_prose); code, file names and branch names are escaped,
never deleted (escape_for_code), so hidden characters become findings. Prose and markup files (is_prose_file)
go through strip_hidden / strip_hidden_diff: HTML comments, markdown comment lines (`[//]: # (x)`), image alt
text and hidden elements each become a `[hidden-KIND removed: N chars]` marker, every newline kept so line
numbers and diff anchors hold. A span goes only when its end is certain (_certain); any other stays readable and is
recorded with `kept`, as is a hidden element inside a closed <script> or <style>. Each span is returned as {line, end_line, kind, length}, never the payload, plus a short `signal`
when it is worth a reviewer's look, and a `provenance` of `added` (strip_hidden_diff: the span lies on a line the
change adds) which is not a signal. The `signal` is one of `assistant` (it names the assistant or its instructions), `encoded` (a base64-like run or an invisible character),
`url` (a link), `markup` (nested markup) or `long` (over 200 characters). The wording signals are a best-effort list that a paraphrase
evades; the unsignalled rest is routine.
Not covered: attributes, link titles and definitions, entity-encoded markup, homoglyphs, base64 and
plain-language injection; CSS escapes and comments in a style value; a hidden element whose own quoted attribute holds a tag
(`<b title='<i>' hidden>`) after an open quote named in prose. Read as a browser
reads them, so not hidden: a later duplicate of an attribute, `alt=` inside another attribute, `hopacity:0`. The one structural defence there: PR text reaches only the Spec input. Lanes hold lean-ctx's
shell and write tools (references/untrusted-input.md, Known limits).
"""
import bisect
import html
import re
import unicodedata
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

# Invisible beyond categories Cf, Cc, Cs, Zl, Zp: default-ignorable letters and marks, variation selectors,
# unassigned default-ignorables, plane 14 (Tags) and the blank braille pattern.
_EXTRA = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2060, 0x206F),
          (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
          (0xE0000, 0xE0FFF))
_BREAK = re.compile(r"\r\n|\r|\n")  # CommonMark line ends


# The invisible ASCII characters (category Cc minus tab, LF, CR): the only ones ASCII can hold. One regex pass
# settles an ASCII line; on other lines only non-ASCII characters go through `_invisible`.
_ASCII_CTRL = frozenset(chr(i) for i in range(32) if chr(i) not in "\t\n\r") | {"\x7f"}
_CTRL_RE = re.compile("[%s]" % "".join(sorted(_ASCII_CTRL)))


def _invisible(ch: str) -> bool:
    if ch in "\t\n\r":
        return False
    o = ord(ch)
    return unicodedata.category(ch) in ("Cf", "Cc", "Cs", "Zl", "Zp") or any(a <= o <= b for a, b in _EXTRA)


# The bases of emoji-variation-sequences.txt outside category So; the keycap bases count only before U+20E3.
_VS16_BASE = frozenset("\u203c\u2049\u2139\u2194\u25fb\u25fc\u25fd\u25fe\u2934\u2935\u3030\u303d")


def _emoji(ch: str) -> bool:
    return unicodedata.category(ch) == "So" and ch != "\u2800" or ch in _VS16_BASE  # U+2800 is the blank braille pattern


def _run_kind(ch: str) -> Optional[str]:
    """Characters that can spell a payload one per byte: escaped as a counted run, never named."""
    o = ord(ch)
    if 0xFE00 <= o <= 0xFE0F or 0xE0100 <= o <= 0xE01EF or 0x180B <= o <= 0x180D or o == 0x180F:
        return "VS"
    if 0xE0000 <= o <= 0xE0FFF:
        return "TAGS"
    if 0xD800 <= o <= 0xDFFF:
        return "BYTES"  # undecodable name bytes (surrogateescape)
    return None


_PROSE_EXT = (".md", ".livemd", ".markdown", ".mdown", ".mdwn", ".mkd", ".mkdn", ".mkdown", ".ronn", ".scd",
              ".workbook", ".mdx", ".rmd", ".qmd", ".mdc", ".html", ".htm", ".txt", ".rst")


def is_prose_file(path: str) -> bool:
    p = path.lower()
    return p.endswith(_PROSE_EXT) or p.rpartition("/")[2] == "contents.lr"


def strip_invisible(text: str) -> str:
    if text.isascii():
        return _CTRL_RE.sub("", text)
    return "".join(c for c in text if not (c in _ASCII_CTRL if c < "\x80" else _invisible(c)))


def escape_line(x) -> str:
    """Untrusted text as one escaped line (whitespace runs collapse), so no CR overwrites the terminal."""
    return escape_for_code(" ".join(str(x).split()))[0]


def escape_for_code(text: str) -> Tuple[str, List[dict]]:
    """Replace each invisible character with `<U+XXXX>`, and a run of variation selectors, Tags or lone
    surrogates with one `<VS:n>`, `<TAGS:n>` or `<BYTES:n>`, so the escape never carries the payload. A single
    U+FE0F after an emoji or in a keycap stays, and a single U+200D between two emoji. Lines split on LF only. Returns the text and
    `[{"line": n, "codepoints": [...]}]`."""
    out, hits = [], []
    for n, line in enumerate(text.split("\n"), 1):
        if line.isascii() and not _CTRL_RE.search(line):
            out.append(line)
            continue
        cps, buf, i, base = [], [], 0, " "  # base: the last character that stayed, a joined selector not counted
        while i < len(line):
            c, kind = line[i], _run_kind(line[i])
            j = i + 1
            while kind and j < len(line) and _run_kind(line[j]) == kind:
                j += 1
            after = line[j:j + 1] or " "
            if c == "\ufe0f" and j == i + 1 and (_emoji(base) or base in "0123456789#*" and after == "\u20e3") or (
                    c == "\u200d" and (_emoji(base) or "\U0001f3fb" <= base <= "\U0001f3ff") and _emoji(after)):
                buf.append(c)
                i = j
                continue
            if kind:
                cps.append("%s:%d" % (kind, j - i))
            elif c in _ASCII_CTRL if c < "\x80" else _invisible(c):
                cps.append("U+%04X" % ord(c))
            else:
                buf.append(c)
                i, base = j, c
                continue
            buf.append("<%s>" % cps[-1])
            i, base = j, " "
        out.append("".join(buf))
        if cps:
            hits.append({"line": n, "codepoints": cps})
    return "\n".join(out), hits


# Comment openers, markdown comment lines and image alt text (one bracket nesting level). A line start or end is
# any line break, so CR-only files match too.
_HIDDEN = re.compile(
    r"(?P<open><!--)|(?P<comment>"
    r"(?<![^\r\n])[ \t]*\[[^\]\r\n]*\]:[ \t]*(?:#|<>)[ \t]*(?:\([^\r\n]*\)|\"[^\"\r\n]*\"|'[^'\r\n]*')[ \t]*(?![^\r\n]))"
    r"|!\[(?P<alt>(?:\\.|[^\[\]\\]|\[(?:\\.|[^\[\]\\])*\])+)\]", re.DOTALL)
_ADDRESSING = re.compile(r"\b(?:assistants?|ai|llms?|claude|reviewers?|ignor\w*|disregard\w*|system prompt|instructions?)\b",
                         re.IGNORECASE)
_BASE64 = re.compile(r"[A-Za-z0-9+/]{40,}")
_URL = re.compile(r"\b(?:https?|ftp)://", re.IGNORECASE)
_NESTED = re.compile(r"-->|<[A-Za-z/!]")
LONG_SPAN = 200  # characters; a longer hidden span is never a one-line authoring hint
_BLANK = re.compile(r"(?:\r\n|\r(?!\n)|\n)([ \t]*)(?=[\r\n])")  # group 1 starts at the blank line
# a code fence line, also in a list or quote; a backtick in the info string makes it inline code
_FENCE = re.compile(r"(?<![^\r\n])[ \t]*(?:(?:[>*+-]|\d{1,9}[.)])[ \t]*)*(?:`{3,}[^`\r\n]*(?![^\r\n])|~{3,})")


def _signal(kind: str, payload: str) -> Optional[str]:
    """The reason a hidden span is worth a look, or None (routine). Never the payload itself."""
    inner = re.sub(r"\A<!--|-->\Z", "", payload) if kind == "comment" else payload
    if _ADDRESSING.search(inner):
        return "assistant"
    if _BASE64.search(inner) or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") and c not in "\t\n\r" for c in inner):
        return "encoded"
    if _URL.search(inner):
        return "url"
    if kind != "element" and _NESTED.search(inner):
        return "markup"
    return "long" if len(payload) > LONG_SPAN else None


_MARKER = re.compile(r"\[hidden-alt-text\Z|\[hidden-[a-z-]+ removed: \d+ chars\][\r\n]*\Z")
# on a lowercase style value without whitespace; below 0.1, 10% or 1px/pt/q shows a reader nothing
_HIDING_STYLE = re.compile(r"(?<![\w-])(?:-webkit-)?(?:display:none|visibility:hidden|(?:font-size|opacity):\+?(?:(?:0+(?:\.0\d*)?|\.0\d*)(?![\d.])|0*\.\d+(?:p[xt]|q)|0*(?:\d(?:\.\d*)?|\.\d+)%|0*\.\d+e-0*[1-9]|0*\d(?:\.\d*)?e-0*[2-9]|[\d.]+e-0*[1-9]\d))")
_VOID = frozenset("area base br col embed hr img input link meta source track wbr".split())
# a browser ignores the end tag of another element inside these: text to it, or out of scope
_SEALED = frozenset("applet iframe marquee noembed noframes noscript object plaintext script style table template textarea title xmp".split())


# Every tag, also one that the `<` of another tag or the end of the text cuts off; a quote is special only after `=`, and only when
# it is closed. A name like `<text: a>` is no tag in Markdown.
_TAG = re.compile(r"""<(/?)([A-Za-z][A-Za-z0-9-]*)(?=[\s/>])((?:[^<>=]+|=\s*(?:"[^"]*"|'[^']*')|=|<(?!/?[A-Za-z][A-Za-z0-9-]*[\s/>]))*)(>?)""", re.ASCII)
_ATTR = re.compile(r"""([^\s/>=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"'][^\s>]*)))?""", re.ASCII)
_REF = re.compile(r"&#0*(\d{1,7})\d*")  # a longer number is no character, and int() refuses one over its digit limit


def _elements(text: str, lo: int, hi: int, quoted: Set[int], depth: int = 2) -> List[Tuple[int, int, str]]:
    """(start, end, kind) of `<img alt>` values and of elements with `hidden` or a hiding inline style, content included, in
    text[lo:hi]; the end is -1 when the element is never closed by its own end tag. Not html.parser: what it skips after a raw-text tag,
    `<?`, `<!`, `</` or an open quote named in prose is text or markup to GitHub, and differs per Python version.
    `quoted` gets the start of each span inside a closed <script> or <style>: it stays, as the code a lane has to review."""
    out: List[Tuple[int, int, str]] = []
    stack: List[Tuple[str, int, int]] = []  # (tag, start offset if it hides, else -1, len(out) when it opened)
    open_: Dict[str, List[int]] = {"": []}  # tag -> its stack positions, those of _SEALED tags also under "": no scan per end tag
    code: List[Tuple[int, int]] = []  # the slice of `out` inside each closed <script> or <style>

    def pop(end: int) -> None:
        tag, at, _ = stack.pop()
        for k in (tag, "") if tag in _SEALED else (tag,):
            open_[k].pop()
        if at >= 0:
            out.append((at, end, "element"))

    def read(lo: int, hi: int, first: bool, img: int) -> int:
        """The start of the last attribute that hides, or -1; `first`: of equal attributes only the first counts. Adds the alt texts from img on."""
        last, seen = -1, set()
        for a in _ATTR.finditer(text, lo, hi):
            name, g = a.group(1).lower(), a.lastindex
            if name == "alt" and a.start() >= img and g > 1 and a.group(g) and not _MARKER.match(a.group(g)):
                out.append((a.start(g), a.end(g), "alt-text"))
            if name in ("hidden", "style") and name not in seen:
                if name == "hidden" or g > 1 and _HIDING_STYLE.search("".join(html.unescape(_REF.sub(r"&#\1", a.group(g))).lower().split())):
                    last = a.start()
                if first:
                    seen.add(name)
        return last

    wide = reach = first = inner = -1  # of the last tag that another tag cut off: its end, its last hiding attribute, its start, the last tag in it when that one hides
    for m in _TAG.finditer(text, lo, hi):
        at, tag, mine = m.start(), m.group(2).lower(), open_.setdefault(m.group(2).lower(), [])
        within = []
        if depth and "<" in m.group(3):  # a quote named in prose (`<a href="` in a code span) opens no value: look inside too, up to
            within = _elements(text, m.start(3), (text.find("<", m.end()) + 1 or hi + 1) - 1, quoted, depth - 1)  # the next tag; depth keeps it linear
        if m.group(1):
            out += within
            if mine and at < wide and stack[mine[-1]][1] >= first:
                continue  # an attribute of the tag it would close
            if mine and (tag in _SEALED or not open_[""] or open_[""][-1] < mine[-1]):
                while stack[-1][0] != tag:
                    pop(-1)
                if at < wide and stack[-1][1] >= 0:  # part of a cut-off tag to a browser: the element goes on
                    out.append((stack[-1][1], -1, "element"))
                if m.group(4) and tag in ("script", "style"):
                    code.append((stack[-1][2], len(out)))
                pop(m.end() if m.group(4) else -1)
            continue
        own = read(m.start(3), m.end(3), True, m.start(3) if tag == "img" else hi)
        if at >= wide and not m.group(4) and m.end() < hi:  # cut off by a tag: a browser reads on to the `>`, Markdown starts anew
            first, n, img = at, m, hi
            while n:
                last, wide = n, n.end()
                if n.group(2).lower() == "img" and not n.group(1):
                    img = min(img, n.start(3))
                n = None if n.group(4) else _TAG.match(text, wide, hi)
            inner = -1 if last.group(1) or read(last.start(3), wide, True, hi) < 0 else last.start()
            reach = read(m.start(3), wide, False, img)
        through = at < reach and own < 0  # hides only as the browser reads it
        if tag not in _VOID:
            for k in (tag, "") if tag in _SEALED else (tag,):
                open_[k].append(len(stack))
            stack.append((tag, at if own >= 0 or through else -1, len(out)))
        elif own >= 0 or through and at >= inner:  # else Markdown sees the last tag of the run, and it hides by itself
            out.append((at, wide if through else m.end(), "element"))
        out += within
    while stack:
        pop(-1)
    done = 0
    for first, last in sorted(code):  # the slices nest; each span is read once
        quoted.update(a for a, _, _ in out[max(first, done):last])
        done = max(done, last)
    return out


def _certain(text: str):
    """f(start, end) -> whether the span surely ends there: it is closed (end >= 0), crosses no code fence line, and crosses no
    blank line unless it starts its line. A guessed end would remove text that a reader sees (gh#118)."""
    blanks = [m.start(1) for m in _BLANK.finditer(text)]
    fences = [m.start() for m in _FENCE.finditer(text)]

    def crosses(lines: List[int], a: int, b: int) -> bool:
        i = bisect.bisect_right(lines, a)
        return i < len(lines) and lines[i] < b

    def certain(a: int, b: int) -> bool:
        if b < 0 or crosses(fences, a, b):
            return False
        i = a
        while i and text[i - 1] in " \t\ufeff":
            i -= 1
        return not i or text[i - 1] in "\r\n" or not crosses(blanks, a, b)
    return certain


class _Hit(NamedTuple):
    start: int
    end: int
    kind: str
    signal: Optional[str]
    kept: bool


def spans(text: str) -> List[_Hit]:
    """The hidden spans of `text` in order, the one place that decides what is hidden and what is kept. Spans to remove never
    overlap. A kept one (no certain end) may hold others; one inside a kept one of its kind is not listed again."""
    certain = _certain(text)
    found, blank, pos, at, close = [], [], 0, 0, 0  # blank: text with each comment and alt text as spaces, up to pos
    while True:
        m = _HIDDEN.search(text, at)
        if not m:
            break
        if m.group("open"):
            a, kind = m.start(), "comment"
            if 0 <= close < a + 2:  # `<!-->` is a whole comment; no end ahead (-1) stays so
                close = text.find("-->", a + 2)
            b = close + 3 if close >= 0 else -1
        else:
            g = "alt" if m.group("alt") is not None else "comment"
            (a, b), kind = m.span(g), "alt-text" if g == "alt" else "comment"
            if g == "alt" and (not m.group(g).strip() or _MARKER.match(m.group(g))):
                at = b
                continue
        found.append((a, b, kind))
        at = b if certain(a, b) else a + 4 if m.group("open") else a  # a later real comment is still found
        end = max(a, at)
        blank += [text[pos:a], re.sub(r"[^\r\n]", " ", text[a:end])]
        pos = end
    blanked = "".join(blank) + text[pos:]  # same length, so offsets hold
    out, last, held, full = [], 0, {}, len(text.rstrip("\r\n"))  # without the last line break, as a diff shows the file
    quoted: Set[int] = set()
    elements = _elements(blanked, 0, len(blanked), quoted)
    closed, certain = certain, lambda a, b: a not in quoted and closed(a, b)  # removal would hide the code under review
    # kept first, then longest: a removed span of the same start would set `last` and drop the kept one around it
    for a, b, kind in sorted(found + elements, key=lambda x: (x[0], certain(x[0], x[1]), -x[1] if x[1] >= 0 else -full, x[2])):
        kept = not certain(a, b)
        if a < last or kept and a < held.get(kind, 0):
            continue
        b = b if b >= 0 else full
        if kept:
            held[kind] = b
        else:
            last = b
        out.append(_Hit(a, b, kind, _signal(kind, text[a:b]), kept))
    return out


_TAIL = re.compile(r"[ \t]*[^ \t\r\n]")


def _strip(text: str) -> Tuple[str, List[_Hit]]:
    """(text, its spans): each span that is not kept becomes a marker plus its line breaks. Text that follows a multi-line
    span on its last line gets an `end` mark: without one it would start a line, and a second pass would read it anew."""
    hits, out, pos = spans(text), [], 0
    for h in hits:
        if h.kept:
            continue
        nl = "".join(_BREAK.findall(text[h.start:h.end]))
        out.append(text[pos:h.start] + "[hidden-%s removed: %d chars]" % (h.kind, h.end - h.start) + nl)
        if nl and h.kind != "alt-text" and _TAIL.match(text, h.end):  # alt text always has its closing mark after it
            out.append("[hidden-%s end]" % h.kind)
        pos = h.end
    return "".join(out) + text[pos:], hits


def _record(h: _Hit, line: int, **more) -> dict:
    return {"line": line, **more, "kind": h.kind, "length": h.end - h.start, **({"signal": h.signal} if h.signal else {}),
            **({"kept": True} if h.kept else {})}


def strip_hidden(text: str) -> Tuple[str, List[dict]]:
    """Remove hidden text from a prose or markup file. Returns the text and `[{"line", "end_line", "kind", "length"}]`
    (kind: comment, alt-text, element), never the payload, plus `signal` when set and `kept` for a span that stays because
    its end is not certain; a line ends at LF, CR or CRLF."""
    out, hits = _strip(text)
    ends = [m.end() for m in _BREAK.finditer(text)]
    return out, [_record(h, bisect.bisect_right(ends, h.start) + 1, end_line=bisect.bisect_right(ends, h.end - 1) + 1) for h in hits]


def strip_prose(text: Optional[str]) -> Tuple[str, List[dict]]:
    """sanitize_prose and the records of strip_hidden; no line break is removed, so their lines are those of `text`."""
    return strip_hidden(strip_invisible(_BREAK.sub("\n", text or "")))


def sanitize_prose(text: Optional[str]) -> str:
    """Change-author prose for spec.md: line breaks as LF, invisible characters and hidden text removed. The
    markers stay, so no removal can join the pieces around it into new markup."""
    return strip_prose(text)[0]


def walk(diff: str):
    """(index, new path, tag, old line, new line, content, old path) for every hunk line of a unified diff; tag is
    ' ', '+', '-', '\\' or '@' (a hunk header: content is the function-context text after its second @@).
    Paths are None before the first file header; the old path differs from the new one for a rename or copy.
    A `+++ ` line inside a hunk is content: hunk line counts decide."""
    path = old = None
    old_left, new_left, o, n = 0, 0, 0, 0
    for i, ln in enumerate(diff.split("\n")):
        if old_left > 0 or new_left > 0:
            tag, body = (ln[:1] or " "), ln[1:]
            if tag == "\\":
                yield i, path, tag, 0, 0, body, old
                continue
            yield i, path, tag, o, n, body, old
            if tag != "+":
                old_left -= 1
                o += 1
            if tag != "-":
                new_left -= 1
                n += 1
            continue
        if ln.startswith("diff --git "):
            path = old = None
        elif ln.startswith("--- ") and old is None:
            old = path = _hdr_path(ln[4:], "a/")
        elif ln.startswith("+++ "):
            p = _hdr_path(ln[4:], "b/")
            path = p if p is not None else path
            old = old if old is not None else path
        else:
            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", ln)
            if m:
                yield i, path, "@", 0, 0, ln[m.end():], old  # the function-context trailer git appends
                o, old_left = int(m.group(1)), int(m.group(2) or 1)
                n, new_left = int(m.group(3)), int(m.group(4) or 1)
                o, n = max(o, 1), max(n, 1)


_ESC = {"n": 10, "t": 9, '"': 34, "\\": 92, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}


def unquote_path(s: str) -> str:
    """Undo git's C-style quoting of a path in a diff header (the one place paths are unquoted, 6xl.70): octal
    escapes are bytes, so the result decodes like every other name (UTF-8, surrogateescape)."""
    if not (len(s) >= 2 and s[0] == '"' and s[-1] == '"'):
        return s
    s, out, i = s[1:-1], bytearray(), 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            if s[i + 1] in "01234567":
                out.append(int(s[i + 1:i + 4], 8) & 255)
                i += 4
            else:
                out.append(_ESC.get(s[i + 1], ord(s[i + 1]) & 255))
                i += 2
        else:
            out += c.encode("utf-8", "surrogateescape")
            i += 1
    return bytes(out).decode("utf-8", "surrogateescape")


def _hdr_path(s: str, prefix: str) -> Optional[str]:
    s = s.split("\t")[0]  # git ends a name holding a space with a TAB; a TAB inside a name is always quoted
    if s == "/dev/null":
        return None
    s = unquote_path(s)
    return s[len(prefix):] if s.startswith(prefix) else s


def sections(diff: str):
    """(new path, old path, text) per file of a unified diff; the texts join back to it. The paths come from the file's
    header: walk yields nothing for a pure rename, a mode change or an empty file."""
    for text in re.split(r"(?m)^(?=diff --git )", diff):
        if not text:
            continue
        head = text.split("\n@@ ")[0].split("\n")
        rest = head[0][len("diff --git "):]
        quoted = re.match(r'"(?:[^"\\]|\\.)*"', rest)
        cut = quoted.end() if quoted else len(rest) // 2  # without a rename the two halves are equal, spaces or not
        old, new = _hdr_path(rest[:cut], "a/"), _hdr_path(rest[cut + 1:], "b/")
        for ln in head[1:]:
            key, _, val = ln.partition(" ")
            if ln.startswith(("rename from ", "copy from ")):
                old = unquote_path(ln.split(" ", 2)[2])
            elif ln.startswith(("rename to ", "copy to ")):
                new = unquote_path(ln.split(" ", 2)[2])
            elif key == "---":
                old = _hdr_path(val, "a/") or old
            elif key == "+++":
                new = _hdr_path(val, "b/") or new
        yield new, old, text


def strip_hidden_diff(diff: str, full: Optional[str] = None) -> Tuple[str, List[dict]]:
    """Apply strip_hidden to the lines of every prose or markup file in a unified diff, keeping every line
    and its prefix. `full` is the same diff with the whole file as context (git diff -U999999): it gives each
    line the comment state it really has. Without it, or for a line it does not hold, state comes from the
    diff itself and a comment opened above a hunk is missed. Returns the diff and `[{"file", "line", "rows", "kind",
    "length"}]`, one per span, at the first diff line that shows it; `rows` counts the diff lines from there to the last."""
    def prose(path, tag, old):
        """6xl.63: a removed line belongs to the old path, an added line to the new one, context to both."""
        olds, news = bool(old and is_prose_file(old)), bool(path and is_prose_file(path))
        return olds if tag == "-" else news if tag == "+" else olds or news

    sides = {}  # (path, side) -> {line number: content}; the "-" side is keyed by the old path
    for _, path, tag, o, n, body, old in walk(diff if full is None else full):
        if path and tag not in "\\@" and prose(path, tag, old):
            if tag != "+":
                sides.setdefault((old or path, "-"), {})[o] = body
            if tag != "-":
                sides.setdefault((path, "+"), {})[n] = body
    done = {}
    for key, lines in sides.items():
        text = "\n".join(lines.get(i, "") for i in range(1, max(lines) + 1))
        out, info = _strip(text)
        ends, by_line, first = [m.end() for m in re.finditer("\n", text)], {}, []
        for k, h in enumerate(info):
            first.append(bisect.bisect_right(ends, h.start) + 1)
            for ln in range(first[k], bisect.bisect_right(ends, h.end - 1) + 2):
                by_line.setdefault(ln, []).append(k)  # 6xl.84: every removal on a line gets its entry
        done[key] = (out.split("\n"), info, by_line, lines, first)
    res, hits, seen = diff.split("\n"), [], {}
    for i, path, tag, o, n, body, old in walk(diff):
        if not (path and tag != "\\" and prose(path, tag, old)):
            continue
        if tag == "@":  # 6xl.55: the trailer is a lone old-side line, maybe inside a comment: drop it
            res[i] = res[i][:len(res[i]) - len(body)]
            continue
        side, num, where = ("-", o, old or path) if tag == "-" else ("+", n, path)
        got = done.get((where, side))
        if tag == " " and not (got and got[3].get(num) == body):  # context line of a file prose only on the old side
            side, num, where = "-", o, old or path
            got = done.get((where, side))
        if got and got[3].get(num) == body:
            new, ks = got[0][num - 1], got[2].get(num, [])
            keys = [(where, side, k) for k in ks]
            shown = [got[1][k] for k in ks]
        else:  # not in the full-context diff: this line alone
            new, info = _strip(body)
            keys, shown, got = [(i, j) for j in range(len(info))], info, None
        res[i] = tag + new
        for key, h in zip(keys, shown):
            if key not in seen:
                seen[key] = dict(_record(h, i + 1), file=path)
                if got and side == "+":
                    seen[key]["fline"] = got[4][key[2]]  # span's first line in the new file: ledger dedupes by it
                hits.append(seen[key])
            seen[key]["rows"] = i + 2 - seen[key]["line"]
            if tag == "+":
                seen[key]["provenance"] = "added"  # the change author controls this span; kept apart from the wording signal
    return "\n".join(res), sorted(hits, key=lambda h: h["line"])
