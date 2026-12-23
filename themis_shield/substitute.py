"""Offset-safe original-text substitution, with value-free replacement metadata.

M2 supplies original Python-character spans. A native Finding's statement_span
is required for sensitive labels; simple span triples assert whole-statement
boundaries themselves. M1 does not infer sentence or semantic boundaries.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import re
from types import MappingProxyType
from typing import Iterable, Mapping
import unicodedata

from .normalise import canonical_form, has_default_ignorable
from .placeholders import (
    SENSITIVE_LABELS, STRICT_TOKEN_PATTERN, SecretFindingError, TokenAllocator, TokenClass,
    escape_literals, token_class_for, unescape_literals,
)
from .types import Finding, Label, Span


MAX_RESUBSTITUTION_ROUNDS = 3
SHORTEST_ADDED_FORM = 4  # letters and digits a value needs for the added readings of the exact-value check
# Explicit and frozen: sensitive > identifier > contact > address > person
# > quasi-identifier > date. Equal strengths use label lexical order.
CATEGORY_STRENGTH = {
    TokenClass.STATEMENT: 7,
    TokenClass.IDENTIFIER: 6,
    TokenClass.CONTACT: 5,
    TokenClass.ADDRESS: 4,
    TokenClass.PERSON: 3,
    TokenClass.QUASI_IDENTIFIER: 2,
    TokenClass.DATE: 1,
}


class SubstitutionError(ValueError):
    pass


class OriginalLeakError(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class SpanFinding:
    start: int
    end: int
    label: Label | str


@dataclass(frozen=True, slots=True)
class Replacement:
    token: str
    label: Label
    category: TokenClass
    original_span: Span
    # Every evidence label merged into this replacement (the placeholder legend reads them); ``label`` is the strongest.
    labels: frozenset[Label] = frozenset()


@dataclass(frozen=True, slots=True)
class SubstitutionResult:
    tokenised_text: str = field(repr=False)
    replacements: tuple[Replacement, ...]
    redaction_summary: Mapping[str, int]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "redaction_summary", MappingProxyType(dict(self.redaction_summary))
        )

    @property
    def authorised_tokens(self) -> frozenset[str]:
        return frozenset(item.token for item in self.replacements)


def _findings(
    findings: Iterable[SpanFinding | Finding | tuple[int, int, str]],
    length: int,
) -> list[tuple[int, int, Label]]:
    result = []
    for item in findings:
        if isinstance(item, Finding):
            labels = set(item.labels) | {item.primary_label}
            for label in labels:
                label = Label(label)
                span = item.span
                if label in SENSITIVE_LABELS:
                    if item.statement_span is None:
                        raise SubstitutionError("sensitive finding requires whole statement span")
                    span = item.statement_span
                    if not (
                        span.start <= item.span.start < item.span.end <= span.end
                    ):
                        raise SubstitutionError("statement span must cover finding")
                result.append((span.start, span.end, label))
        elif isinstance(item, SpanFinding):
            result.append((item.start, item.end, Label(item.label)))
        else:
            try:
                start, end, label = item
                result.append((start, end, Label(label)))
            except (TypeError, ValueError):
                raise SubstitutionError("invalid span finding") from None
    for start, end, label in result:
        if label == Label.SECRET:
            raise SecretFindingError("SECRET findings block substitution")
        if (
            type(start) is not int or type(end) is not int
            or not 0 <= start < end <= length
        ):
            raise SubstitutionError("finding is outside original text")
    # Exact duplicate detector evidence must not inflate the operator summary.
    return sorted(set(result), key=lambda item: (item[0], item[1], item[2].value))


def substitute(
    text: str,
    findings: Iterable[SpanFinding | Finding | tuple[int, int, str]],
    allocator: TokenAllocator,
) -> SubstitutionResult:
    if not isinstance(text, str):
        raise TypeError("substitution input must be text")
    spans = _findings(findings, len(text))
    groups: list[list[tuple[int, int, Label]]] = []
    for span in spans:
        if groups and span[0] <= max(item[1] for item in groups[-1]):
            groups[-1].append(span)
        else:
            groups.append([span])
    replacements: list[Replacement] = []
    output: list[str] = []
    summary: Counter[str] = Counter()
    cursor = 0
    for group in groups:
        start = min(item[0] for item in group)
        end = max(item[1] for item in group)
        label = max(
            (item[2] for item in group),
            key=lambda item: (CATEGORY_STRENGTH[token_class_for(item)], item.value),
        )
        category = token_class_for(label)
        token = allocator.allocate(text[start:end], category)
        output.extend((escape_literals(text[cursor:start]), token))
        replacements.append(Replacement(
            token, label, category, Span(start, end), frozenset(item[2] for item in group),
        ))
        # A merged replacement contributes once to each distinct evidence label.
        summary.update({item[2].value for item in group})
        cursor = end
    output.append(escape_literals(text[cursor:]))
    return SubstitutionResult("".join(output), tuple(replacements), dict(summary))


def _normalised(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


# Reading a text back. A placeholder the gate inserted is opaque to the added comparisons: its characters move to the
# private use area, so an original can match a whole placeholder it holds, never the class letter or digits of one.
_OPAQUE = {ord(character): 0xE000 + index for index, character in enumerate("⟦⟧:PCAIDSQ0123456789abcdef")}
_TOKEN = re.compile(STRICT_TOKEN_PATTERN)
_DELIMITERS = re.compile(rf"⟦⟦|⟧⟧|({STRICT_TOKEN_PATTERN})")  # a doubled delimiter first: it is the text's own
# A JSON string escape with any number of backslashes, so JSON inside JSON reads the same; the apostrophe is not JSON,
# but code escapes it the same way.
_JSON_ESCAPE = re.compile(
    r"\\+(?:u([dD][89abAB][0-9a-fA-F]{2})\\+u([dD][c-fC-F][0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|([nrtbf])|([\"'/])|)"
)


def _opaque(text: str) -> str:
    return _TOKEN.sub(lambda match: match.group().translate(_OPAQUE), text)


def _read_back(text: str) -> str:
    """``text`` as it was before ``escape_literals``, with the inserted placeholders opaque."""
    parts, cursor = [], 0
    for match in _DELIMITERS.finditer(text):
        if match.group(1):
            parts += (unescape_literals(text[cursor:match.start()]), match.group().translate(_OPAQUE))
            cursor = match.end()
    parts.append(unescape_literals(text[cursor:]))
    return "".join(parts)


def _json_character(match: re.Match[str]) -> str:
    high, low, single, space, literal = match.groups()
    if high:
        return chr(0x10000 + ((int(high, 16) - 0xD800) << 10) + int(low, 16) - 0xDC00)
    if single:
        return chr(int(single, 16))
    return " " if space else literal or "\\"


def _json_unescaped(text: str) -> str:
    return _JSON_ESCAPE.sub(_json_character, text)


class KnownOriginals:
    """The known originals of one conversation, prepared once for the exact-value check on many texts.

    ``check`` compares each text as it did before (NFKC, case, whitespace) and then, in addition, in canonical form
    (``normalise.canonical_form``: no invisible characters, one composition) as written, with the gate's own escapes
    undone (``escape_literals``) and with JSON string escapes undone. Every added comparison can only refuse more.
    The values are held for the life of the object and never shown by it.
    """

    __slots__ = ("_plain", "_canonical", "_moved", "_decoded", "_decoded_moved")

    def __init__(self, originals: Iterable[str]) -> None:
        plain, canonical, decoded = set(), set(), set()
        for value in originals:
            if not isinstance(value, str):
                raise TypeError("original values must be text")
            plain.add(_normalised(value))
            for text in {value, _opaque(value)}:  # an original may hold a placeholder, or text that looks like one
                unescaped = _json_unescaped(text)
                for gap in ("", " "):
                    canonical.add(canonical_form(text, gap))
                    decoded.add(canonical_form(unescaped, gap))
        plain.discard("")
        # A short form is part of ordinary words, and the readings above can make one out of a longer value ("A" and a
        # written line break become "a", which every text holds). Such a value keeps the present comparison only.
        for forms in (canonical, decoded):
            forms.difference_update([form for form in forms if sum(map(str.isalnum, form)) < SHORTEST_ADDED_FORM])
        self._plain, self._canonical, self._decoded = tuple(plain), tuple(canonical), tuple(decoded)
        # What a text with nothing unusual in it still needs beside the present comparison: usually nothing.
        self._moved, self._decoded_moved = tuple(canonical - plain), tuple(decoded - canonical)

    def check_plain(self, text: str) -> str:
        """The comparison on ``text`` exactly as it stands; returns its normalised form."""
        candidate = _normalised(text)
        _refuse(self._plain, candidate)
        return candidate

    def check(self, *texts: str) -> None:
        """Every comparison, on each of ``texts`` (one decoded value each; a NUL keeps neighbours apart)."""
        joined = "\0".join(texts)
        candidate = self.check_plain(joined)
        written, read = _opaque(joined), "\0".join(map(_read_back, texts))
        readings = [(written, self._moved if canonical_form(joined) == candidate else self._canonical)]
        if read != written:
            readings.append((read, self._canonical))
        if "\\" in read:
            readings.append((_json_unescaped(read), self._decoded))
        else:
            readings.append((read, self._decoded_moved))
        for text, forms in readings:
            if forms:
                _refuse(forms, canonical_form(text))
                if has_default_ignorable(text):
                    _refuse(forms, canonical_form(text, " "))


def _refuse(forms: Iterable[str], candidate: str) -> None:
    for form in forms:
        if form in candidate:
            raise OriginalLeakError("known original remains in outbound text")


def verify_no_originals(tokenised_text: str, originals: Iterable[str]) -> bool:
    """Reject any known original still present, however the text spells it (see ``KnownOriginals``).

    This is a known-original lexical check, NOT proof of detector completeness,
    lawful de-identification or absence of contextual re-identification.
    """

    KnownOriginals(originals).check(tokenised_text)
    return True
