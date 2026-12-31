"""Get source text ready for a model, and check that a passage is really in it.

The check runs on the same prepared text that the model was given.
"""

import html
import re
from bisect import bisect_right
from dataclasses import dataclass

from relearn.transcripts import STAMP

PIECE = 20_000
QUOTE_MARKS = ("'\u2018\u2019", '"\u201c\u201d')
MIN_WORDS = 5  # A shorter passage is too short to support anything.

_WORDS = r"((?:\\.|[^\[\]\\])*)"
_ADDRESS = (
    r"\(\s{0,20}<?[^\s()]*(?:\([^\s()]*\)[^\s()]*)*>?"
    r"""(?:\s{1,20}(?:"[^"]*"|'[^']*'))?\s{0,20}\)"""
)
# Only a bracket that is not escaped can start a link. Otherwise a long row of \[ is very slow.
PICTURE = re.compile(r"!\[" + _WORDS + r"\]" + _ADDRESS)
LINK = re.compile(r"(?<!\\)\[" + _WORDS + r"\]" + _ADDRESS)
CITATION = re.compile(r"\\\[[^\[\]]{1,8}\\\]")
# Some pages put a footnote inside a sentence: a list item with the title, its details, and [6].
_FOOTNOTE = r"(?:\n\n- [^\n]+(?:\n\n {1,8}\S[^\n]*){1,6}\n\n\\\[\d{1,4}\\\])+"
FOOTNOTE_BEFORE_WORD = re.compile(_FOOTNOTE + r"\n\n(?=[a-z])")
FOOTNOTE = re.compile(_FOOTNOTE + r"(?:\n\n(?=[.,;:)]))?")
BARE_ADDRESS = re.compile(r"<?\bhttps?://[^\s<>)\]]+>?")
JOINED_TAG = re.compile(r"</?(?:a|b|strong|i|em|u|s|del|small|span|sub|sup|font|code|kbd)(?:\s[^<>]*)?/?>", re.I)
TAG = re.compile(
    r"</?(?:p|div|br|hr|h[1-6]|table|thead|tbody|tr|td|th|ul|ol|li|dl|dt|dd|pre|blockquote|details|"
    r"summary|center|img|picture|source|video|audio|iframe|svg|path|figure|figcaption|section|"
    r"article|header|footer|nav|main|input|button|label)(?:\s[^<>]*)?/?>",
    re.I,
)
EMPHASIS = re.compile(r"(?<![\w*])(\*\*|\*)(?=[^\s*])([^*\n]*[^\s*])\1(?![\w*])")
UNDERLINE = re.compile(r"(?<!\w)(__|_)(?=[^\s_])([^_\n]*[^\s_])\1(?!\w)")


@dataclass(frozen=True)
class Passage:
    text: str
    seconds: int | None
    """Where it is said, for a video."""


@dataclass(frozen=True)
class Prepared:
    text: str
    times: tuple[tuple[int, int], ...]
    """Where each line of a transcript starts in the text, and its time in seconds."""

    def pieces(self, size: int = PIECE) -> list[str]:
        """Split the text into parts that a model can read well, at headings where possible."""
        parts = []
        rest = self.text.strip()
        while len(rest) > size:
            cut = _cut_at(rest, size)
            parts.append(rest[:cut].strip())
            rest = rest[cut:].strip()
        return [part for part in (*parts, rest) if part]

    def find(self, passage: str) -> Passage | None:
        """Find a passage word for word. Gives the source's own copy.

        Only spacing and the style of quote marks may differ.
        """
        words = passage.split()
        if sum(any(c.isalnum() for c in word) for word in words) < MIN_WORDS:
            return None
        pattern = r"\s+".join(map(re.escape, words))
        for marks in QUOTE_MARKS:
            pattern = re.sub(f"[{marks}]", f"[{marks}]", pattern)
        # Part of a word is not a match.
        before = r"(?<!\w)" if re.match(r"\w", words[0]) else ""
        after = r"(?!\w)" if re.search(r"\w\Z", words[-1]) else ""
        match = re.search(before + pattern + after, self.text)
        if not match:
            return None
        line = bisect_right(self.times, match.start(), key=lambda time: time[0])
        return Passage(match.group(), self.times[line - 1][1] if line else None)


def prepare(text: str, is_transcript: bool) -> Prepared:
    """Take out pictures, tags, addresses and other marks, but keep the words of links."""
    if not is_transcript:
        return Prepared(_clean(text), ())
    lines: list[str] = []
    times: list[tuple[int, int]] = []
    length = 0
    stamps = [*STAMP.finditer(text)]
    starts = [0, *(stamp.end() for stamp in stamps)]
    ends = [*(stamp.start() for stamp in stamps), len(text)]
    for stamp, start, end in zip([None, *stamps], starts, ends, strict=True):
        line = _clean(text[start:end])
        if not line:
            continue
        if stamp:
            hours, minutes, seconds = (int(part or 0) for part in stamp.groups())
            times.append((length, hours * 3600 + minutes * 60 + seconds))
        lines.append(line)
        length += len(line) + 1
    return Prepared("\n".join(lines), tuple(times))


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n")
    for start, end in (("<!--", "-->"), ("<script", "</script>"), ("<style", "</style>")):
        text = _without(text, start, end)
    text = PICTURE.sub(" ", text)
    text = LINK.sub(lambda link: "" if CITATION.fullmatch(link[1]) else link[1], text)
    text = BARE_ADDRESS.sub("", text)
    text = TAG.sub(" ", JOINED_TAG.sub("", text))
    text = UNDERLINE.sub(r"\2", EMPHASIS.sub(r"\2", text))
    text = html.unescape(text)
    lines = (re.sub(r"(?<=\S)[ \t]{2,}", " ", line).rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    text = FOOTNOTE_BEFORE_WORD.sub(" ", text)
    return FOOTNOTE.sub("", text)


def _without(text: str, start: str, end: str) -> str:
    """Take out everything from each start to its end. An expression could be very slow here."""
    lower = text.lower()
    if len(lower) != len(text):  # A few letters change length, which would move every position.
        lower = text
    kept, at = [], 0
    while (begin := lower.find(start, at)) >= 0 and (stop := lower.find(end, begin)) >= 0:
        kept += [text[at:begin], " "]
        at = stop + len(end)
    return "".join([*kept, text[at:]])


def _cut_at(text: str, size: int) -> int:
    for mark in ("\n#", "\n\n", "\n", " "):
        # A cut in the first half would leave a piece too small to be worth a request.
        if (cut := text.rfind(mark, size // 2, size)) > 0:
            return cut
    return size
