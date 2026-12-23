"""A text file as a person reads it: the escapes of JSON, XML, HTML, YAML and program code written out.

A JSON, XML or HTML file is checked and released in its own spelling, so that it stays a JSON, XML or HTML file. That
spelling can hide a value: Python's json.dumps writes a Polish name as "\\u0141ucja" unless told otherwise, a web page
has "Ren&eacute;e", and in "Call\\n0491 570 156" the number begins with the letter n. A program that opens the released
file shows the value, so the detectors must see it too: ``readings`` gives the texts to look at, and ``Spelling.to_source``
where each part of one stands in the file.
"""

from __future__ import annotations

import html
import re
from bisect import bisect_right
from dataclasses import dataclass

from .base import clean_text

# JSON inside JSON, a page inside JSON, "&amp;eacute;": each pass reads one layer. Deeper is not followed (``too_deep``: the
# document is then held).
MAX_PASSES = 5
# Each escape costs memory in each layer. A text that may hold more than this is not read: it is held as too deep as well.
MAX_ESCAPES = 500_000
_ESCAPE = re.compile(
    r"(?P<pair>\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2})"
    r"|\\u(?P<four>[0-9a-fA-F]{4})|\\u\{(?P<braces>[0-9a-fA-F]{1,6})\}|\\U(?P<eight>[0-9a-fA-F]{8})"
    r"|(?P<bytes>(?:\\x[0-9a-fA-F]{2})+|(?:\\[0-3][0-7]{2})+|(?:%[0-9a-fA-F]{2})+)"
    r"|\\(?P<one>[nrtbfv\"'/\\])"
    r"|(?P<entity>&\#0{0,24}[0-9]{1,7};?|&\#[xX]0{0,24}[0-9a-fA-F]{1,6};?|&[A-Za-z][A-Za-z0-9]{1,31}(?:;|(?![A-Za-z0-9=])))")
_ONE = {"n": "\n", "r": "\r", "t": "\t", "b": " ", "f": " ", "v": " "}


def _bytes_of(spelled: str) -> str | None:
    """A run of \\xHH, \\OOO or %HH: UTF-8, or one Western European letter each for \\xHH (which Python and YAML mean by
    it); None when it is neither, as "%02" in program code."""
    if spelled[0] == "%":
        data = bytes.fromhex(spelled.replace("%", ""))
    elif spelled[1] == "x":
        data = bytes.fromhex(spelled.replace("\\x", ""))
    else:
        data = bytes(int(part, 8) for part in spelled.split("\\")[1:])
    try:
        plain = data.decode("utf-8")
    except UnicodeDecodeError:
        plain = data.decode("latin-1") if spelled[:2] == "\\x" else None
    return None if plain is not None and spelled[0] == "%" and clean_text(plain) != plain else plain


def _read(match: re.Match[str]) -> str | None:
    """What one escape stands for; None when it is no escape after all."""
    kind, spelled = match.lastgroup, match.group()
    if kind == "pair":
        return bytes.fromhex(spelled.replace("\\u", "")).decode("utf-16-be")
    if kind in ("four", "braces", "eight"):
        point = int(match.group(kind), 16)
        return chr(point) if point < 0x110000 and not 0xD800 <= point < 0xE000 else None
    if kind == "bytes":
        return _bytes_of(spelled)
    if kind == "one":
        return _ONE.get(match.group(kind), match.group(kind))
    plain = html.unescape(spelled)
    return plain if plain != spelled else None


@dataclass(frozen=True)
class Spelling:
    """``text``: the escapes written out. ``too_deep``: there are more layers than are followed."""

    text: str
    too_deep: bool = False
    _passes: tuple = ()

    @property
    def changed(self) -> bool:
        return bool(self._passes)

    def to_source(self, start: int, end: int) -> tuple[int, int]:
        """The stretch of the file that a non-empty stretch of ``text`` was read from, whole escapes included."""
        last = end - 1
        for begins, cuts in reversed(self._passes):
            start, last = _before(begins, cuts, start)[0], _before(begins, cuts, last)[1]
        return start, last + 1


def _before(begins: list[int], cuts: list[tuple[int, int, int]], at: int) -> tuple[int, int]:
    """(first, last) character of the text before one pass that the character ``at`` after it came from."""
    index = bisect_right(begins, at) - 1
    if index < 0:
        return at, at
    end, source_start, source_end = cuts[index]
    if at < end:
        return source_start, source_end - 1
    return source_end + at - end, source_end + at - end


def readings(text: str) -> tuple[Spelling, ...]:
    """Every text a person can see behind the escapes, layer by layer; empty when there is none.

    Every layer, because the next one can go too far: "C:\\\\Users\\\\nguy\\u1ec5n" in a JSON file is a folder after one
    pass, and after a second pass the first letter of the name is taken for a line break. And the character codes of a page
    alone, because a backslash is no escape there."""
    if text.count("\\") + text.count("&") + text.count("%") > MAX_ESCAPES:
        return (Spelling(text, True),)
    whole = read_escapes(text)
    found = [read_escapes(text, count) for count in range(1, len(whole._passes))] + [whole] * whole.changed
    if "&" in text and "\\" in text:
        found.append(read_escapes(text, codes_only=True))
    texts: dict[str, Spelling] = {}
    for item in found:
        if item.changed:
            texts.setdefault(item.text, item)
    return tuple(texts.values())


def read_escapes(text: str, most: int | None = None, *, codes_only: bool = False) -> Spelling:
    """The text with its escapes written out, layer by layer (``most``: so many layers). Without one it is the text itself.
    ``codes_only``: only "&eacute;" and "&#24352;"."""
    passes = []
    while "\\" in text or "&" in text or "%" in text:
        pieces, begins, cuts, cursor, length = [], [], [], 0, 0
        for match in _ESCAPE.finditer(text):
            if codes_only and match.lastgroup != "entity":
                continue
            plain = _read(match)
            if plain is None:
                continue
            plain = clean_text(plain)              # as in every surface: what shows as nothing is not there (R5-02)
            pieces += (text[cursor:match.start()], plain)
            length += match.start() - cursor
            begins.append(length)
            length += len(plain)
            cuts.append((length, match.start(), match.end()))
            cursor = match.end()
        if not cuts or len(passes) == most:
            break
        if len(passes) == MAX_PASSES:
            return Spelling(text, True, tuple(passes))
        passes.append((begins, cuts))
        text = "".join(pieces) + text[cursor:]
    return Spelling(text, False, tuple(passes))
