"""One-pass local restoration with bounded syntax tolerance.

Resolved values are emitted literally and never rescanned or unescaped.
The escapes the gate adds (see placeholders.escape_literals) are processed
before token recognition, and no other character is changed: text the model
writes itself, a "::" or a doubled backslash, comes back as written. The
streaming and complete-text paths share the same lexer.
"""

from __future__ import annotations

from collections import Counter
import codecs
from dataclasses import dataclass, field
import json
import re
from types import MappingProxyType
from typing import Mapping, Protocol

from .placeholders import parse_strict_token
from .types import LocalText, ReasonCode, RedactedText
from .vault import Vault


MAXIMUM_HOLDBACK_CHARACTERS = 64
_OPENERS = ("⟦", "\\⟦", "\\u27e6")
_CLOSER = re.compile(r"⟧|\\⟧|\\[uU]27[eE]7")
_UNICODE_FORMS = ("u27e6", "u27e7")  # what follows the backslash in the two spelled-out delimiters
_BODY = re.compile(
    r"[ \t]{0,4}([PCAIDSQpcaidsq])[ \t]{0,4}:"
    r"[ \t]{0,4}([0-9a-fA-F]{1,16})[ \t]{0,4}"
)
_BARE_START = frozenset("PCAIDSQpcaidsq")
_HEX = frozenset("0123456789abcdefABCDEF")
_SCHEME_CHARACTERS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789+.-")
# Schemes that start a URL without "//": the two named in R-01, javascript, and the
# WHATWG special schemes, which browsers also parse as absolute in "https:host" form.
_COLON_SCHEMES = frozenset({
    "data", "mailto", "javascript", "http", "https", "ftp", "file", "ws", "wss",
})
_SPACES = frozenset(" \t\n\r\f\v")  # what ends a link target; a no-break or other Unicode space is part of it
_URL_ATTRIBUTES = frozenset({"src", "href", "action"})
# Inside a tag every other attribute can hold an address, in spellings only a browser reads (CSS escapes in "style", a
# tab between two slashes, character references), or be handed to another page ("name"). These hold plain text.
_TEXT_ATTRIBUTES = frozenset({"alt", "title", "value", "label", "placeholder", "summary", "id", "class", "for"})
_AFTER_QUOTATION = frozenset(",:;)]}>|")  # what follows a closed quotation in data and code
_OPAQUE = "\0"  # how a token that stays as written advances the URL context: never a stop or scheme character


class StreamingRestorationError(PermissionError):
    pass


class ToolArgumentsError(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class RestoreReport:
    restored_counts: Mapping[str, int]
    unknown_tokens: tuple[str, ...] = field(repr=False)
    dropped_entities: tuple[str, ...] = field(repr=False)
    tolerant_count: int = 0
    withheld_in_url: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "restored_counts", MappingProxyType(dict(self.restored_counts))
        )

    @property
    def restored_count(self) -> int:
        return sum(self.restored_counts.values())

    @property
    def unknown_count(self) -> int:
        return len(self.unknown_tokens)

    @property
    def dropped_count(self) -> int:
        return len(self.dropped_entities)


@dataclass(frozen=True, slots=True)
class RestoreResult:
    text: str = field(repr=False)
    report: RestoreReport


def _snapshot(mapping: Mapping[str, str]) -> dict[str, str]:
    result = dict(mapping)
    for token, value in result.items():
        parse_strict_token(token)
        if not isinstance(value, str):
            raise TypeError("restoration mapping values must be text")
    return result


def _word(character: str) -> bool:
    return bool(character) and (character.isalnum() or character == "_")


@dataclass(frozen=True, slots=True)
class _Atom:
    consumed: int
    output: str = field(repr=False)
    token: str | None = None
    unknown: str | None = field(default=None, repr=False)
    tolerant: bool = False


def _token_atom(raw: str, body: str, mapping: Mapping[str, str]) -> _Atom:
    matched = _BODY.fullmatch(body)
    if matched is None:
        return _Atom(len(raw), raw)
    category, identifier = matched.groups()
    canonical = f"⟦{category.upper()}:{identifier.lower()}⟧"
    if len(identifier) == 6 and canonical in mapping:
        return _Atom(
            len(raw), mapping[canonical], token=canonical,
            tolerant=raw != canonical,
        )
    return _Atom(len(raw), raw, unknown=raw)


def _step(
    text: str,
    previous: str,
    mapping: Mapping[str, str],
    *,
    final: bool,
    reject_incomplete: bool,
) -> _Atom | None:
    """Return a complete lexical atom, or None while a prefix can still grow."""

    character = text[0]
    if character in "⟦⟧":
        if len(text) >= 2 and text[1] == character:
            return _Atom(2, character)
        if len(text) == 1 and not final:
            return None
    elif character == "\\":
        # A run of backslashes is read in pairs, which are the text's own and never join a delimiter. The gate
        # escapes an odd run (one backslash would join one) by adding two, so the last three of an odd run that
        # is followed by a delimiter, by u27e6 or u27e7 (any case) or by the end are one backslash.
        run = 1
        while run < 4 and run < len(text) and text[run] == "\\":
            run += 1
        if run == 4:
            return _Atom(2, "\\\\")
        if run == 2 and (len(text) > 2 or final):
            return _Atom(2, "\\\\")
        if run == 3:
            rest = text[3:].lower()
            if not final and len(rest) < 5 and any(form.startswith(rest) for form in _UNICODE_FORMS):
                return None  # may still become u27e6 or u27e7; an empty rest may be anything
            if not rest or rest[0] in "⟦⟧" or rest[:5] in _UNICODE_FORMS:
                return _Atom(3, "\\")
            return _Atom(3, "\\\\\\")
        if run == 2:
            return None

    lower = text[:len(_OPENERS[-1])].lower()  # only the start: the rest can be the whole reply
    opener = next((value for value in _OPENERS if lower.startswith(value)), None)
    if opener is None and any(value.startswith(lower) for value in _OPENERS):
        if not final:
            return None
    if opener is not None:
        closing = _CLOSER.search(text, len(opener))
        if closing is None:
            if not final:
                return None
            if reject_incomplete:
                raise StreamingRestorationError("stream ended inside bracketed token")
            return _Atom(len(text), text, unknown=text)
        return _token_atom(text[:closing.end()], text[len(opener):closing.start()], mapping)

    if character in _BARE_START and not _word(previous):
        if len(text) == 1:
            if not final:
                return None
        elif text[1] == ":":
            if len(text) == 2:
                if not final:
                    return None
                if reject_incomplete:
                    raise StreamingRestorationError("stream ended inside bare token")
                return _Atom(2, text, unknown=text)
            if text[2] in _HEX:
                end = 2
                while end < len(text) and text[end] in _HEX:
                    end += 1
                if end == len(text) and not final:
                    return None
                # Embedded runs such as a filename/identifier are not tokens.
                if end < len(text) and _word(text[end]):
                    return _Atom(1, character)
                raw = text[:end]
                return _token_atom(raw, raw, mapping)
            if text[2] == ":":
                if len(text) == 3 and not final:
                    return None
                if len(text) > 3 and text[3] == ":":
                    return _Atom(4, character + ":")  # three colons: the escape for one; two are the model's own
    return _Atom(1, character)


def _written_slash(run: str, lead: str) -> bool:
    """Whether ``run``, after ``&`` or ``&#``, is the HTML reference of a slash, a backslash or a colon."""
    if lead == "&":
        return run in ("sol", "bsol", "colon")
    if lead != "#" or not run:
        return False
    try:
        return (int(run[1:], 16) if run[0] == "x" else int(run)) in (0x2F, 0x5C, 0x3A)
    except ValueError:
        return False


def _can_name_a_host(first: str) -> bool:
    """Whether an address with this first character can lead to another host.

    A scheme starts with a letter; a slash can be written as one, as a backslash or as an HTML reference; and what does
    not print (a no-break space) is dropped by some readers. Anything else makes the address a relative one.
    """
    return first in "/\\&" or first.isascii() and first.isalpha() or not first.isprintable()


class _UrlContext:
    """Whether the next character of the cloud text sits inside a URL.

    Left context only, advanced with every consumed raw character in order, so
    the answer never depends on how the text was split into chunks.

    Where a URL starts, and where it surely ends:

    - a markdown target (``](``): at whitespace, or written in ``<...>`` at
      whitespace after the closing ``>``; and not before the bracket that balances
      ``](``;
    - a reference definition (``]:``): the same, but only when its target can name
      another host. The first thing after ``]:`` cannot, unless it starts like a
      scheme or a path: ``[Name]: <a person>`` is an ordinary answer;
    - straight after a quotation mark: at the same mark (JSON, CSV, SQL, code);
    - inside an attribute of an HTML tag: where that attribute's value ends;
    - in running text, from a scheme (``x://`` or a colon scheme), ``//`` or
      ``www.``: at whitespace, or at the end of the next tag.

    Also inside: the value of an attribute that holds a URL. A line break ends a
    target and running text, never a quoted value. Brackets and escapes end
    nothing: the readers of the text do not agree on them. Where the end is in
    doubt the answer is inside.
    """

    __slots__ = (
        "_target", "_start", "_definition", "_plain", "_angle", "_bare", "_cut", "_closers", "_shut",
        "_tag", "_equals", "_values", "_open", "_name", "_gap",
        "_run", "_letter", "_lead", "_slash_lead", "_colon", "_last", "_fresh", "_base",
    )

    def __init__(self) -> None:
        # Markdown.
        self._target = 0          # parenthesis depth of "]("
        self._start = 0           # 1 after "](" or "]:", before the target's first character; 2 after a line break too
        self._definition = False  # that target is a definition's
        self._plain = False       # in a target that whitespace ends
        self._angle = False       # in a target or an autolink written in <...>
        # Running text, quotation marks and attributes. A closer is a quotation mark, or " " for a value without one.
        self._bare = False        # in a URL in running text
        self._cut = False         # a tag has begun in it: the end of that tag ends the URL
        self._closers: set[str] = set()  # in a URL that ends when all of these have closed
        self._shut = ""           # the quotation mark that has just closed one: doubled, it is part of the value
        self._tag = False         # between "<x" and its ">"
        self._equals = 0          # after an attribute's "=": 2 when the attribute holds a URL, else 1
        # The attribute values that may be open: those that hold a URL, and all those of a tag. Several at once, because
        # a value can hold text that reads as an attribute itself, and which of them is real shows only later.
        self._values: set[str] = set()
        self._open: set[str] = set()
        self._name = ""           # the last name (lower case, last 12 characters), kept through whitespace
        self._gap = False         # whitespace has followed it
        # Schemes.
        self._run = ""            # trailing scheme-character run (lower case, last 16)
        self._letter = False      # that run contains a letter
        self._lead = ""           # the character before that run
        self._slash_lead = ""     # the character before the last run of slashes
        self._colon = 0           # 1 after "scheme:", 2 after "scheme:/", 3 once that scheme has started a URL
        self._last = ""
        self._fresh = True        # only spaces and ">" so far on this line
        self._base = False        # the text has "<base": from there a relative address can lead to another host too

    @property
    def inside(self) -> bool:
        return (
            self._target > 0 or self._start > 0 and (self._base or not self._definition) or self._plain or self._angle
            or self._bare or bool(self._closers) or bool(self._shut) or self._equals == 2 or bool(self._values)
        )

    def advance(self, raw: str) -> None:
        for character in raw:
            self._character(character)

    def restored(self, value: str) -> None:
        """The reader sees the value, which can be a URL itself; what follows it is a new word all the same."""
        self.advance(value)
        self._run, self._letter = "", False

    def _character(self, character: str) -> None:
        lower = character.lower() if character.isascii() else character
        space = character in _SPACES
        last, self._last = self._last, character
        # ">" with nothing but spaces before it on its line can be the mark of a quoted line. It then stands in the
        # middle of a tag or of a link and ends neither.
        mark = character == ">" and self._fresh
        self._fresh = character in "\r\n" or self._fresh and (space or character == ">")
        self._quotation(character, last, space)
        if mark:
            self._gap = True
        else:
            self._attribute(character, lower, last, space)
        self._markdown(character, last, space, mark)
        self._scheme(character, lower, last)

    def _quotation(self, character: str, last: str, space: bool) -> None:
        """Ends of a URL in running text or in a quoted value."""
        doubled = False
        if self._shut:
            doubled = character == self._shut
            if doubled:
                self._closers.add(character)
            elif not space and not self._tag and character not in _AFTER_QUOTATION:
                self._bare = True
            self._shut = ""
        if character in "\"'" and character in self._closers and not doubled and last != "\\":
            self._closers.discard(character)
            if not self._closers:
                self._shut = character
        elif space or character == ">":
            self._closers.discard(" ")
        if space or character == ">" and self._cut:
            self._bare = False
        self._cut = self._bare and (self._cut or character == "<")

    def _attribute(self, character: str, lower: str, last: str, space: bool) -> None:
        for values in (self._values, self._open):
            if character in "\"'":
                values.discard(character)
            elif space or character == ">":
                values.discard(" ")
        if self._equals and not character.isspace():
            if character != ">":
                closer = character if character in "\"'" else " "
                if self._equals == 2:
                    self._values.add(closer)
                if self._tag:
                    self._open.add(closer)
            self._equals = 0
        elif character == "=":
            if self._name in _URL_ATTRIBUTES or self._tag and self._name and self._name not in _TEXT_ATTRIBUTES:
                self._equals = 2
            elif self._tag and self._name:
                self._equals = 1
        if last == "<" and lower.isascii() and lower.isalpha():
            self._tag = True
        elif character == ">" and not self._open:
            self._tag = False
        self._base = self._base or self._tag and self._name == "base"
        if lower.isascii() and (lower.isalnum() or lower == "_"):
            self._name = (("" if self._gap else self._name) + lower)[-12:]
            self._gap = False
        elif character.isspace():
            self._gap = True
        else:
            self._name, self._gap = "", False

    def _markdown(self, character: str, last: str, space: bool, mark: bool) -> None:
        if self._target:
            self._target += {"(": 1, ")": -1}.get(character, 0)
        elif character == "(" and last == "]":
            self._target = 1
        if space:
            self._plain = False
            if character in "\r\n":
                self._angle = False
        elif character == ">" and self._angle and last != "\\":
            self._angle, self._plain = False, True
        if self._start:
            if character in "\r\n":
                if last + character != "\r\n":
                    self._start = (self._start + 1) % 3  # at most one line break before the target
            elif not space and not mark:
                self._start = 0
                if character == "<":
                    self._angle = True
                elif not self._definition or self._base or _can_name_a_host(character):
                    self._plain = True
        if last == "]" and character in "(:":
            # Wherever it stands, not only at a line start: a definition can sit in a quote or a list item, and its
            # label can run over a line break.
            self._start, self._definition = 1, character == ":"

    def _scheme(self, character: str, lower: str, last: str) -> None:
        slash = character == "/" or character == "\\" and bool(self._open)  # a browser reads "\" as "/" in an attribute
        if slash and (not last or last not in "/\\"):
            self._slash_lead = last
        if character == "/" and self._colon:
            if self._colon == 2:
                self._begin(self._lead)
            self._colon = min(self._colon + 1, 3)
        elif slash and last and (last == "/" or last == "\\" and self._open):
            self._begin(self._slash_lead)  # a host with the scheme left out
        elif character == ":" and self._letter:
            if self._run in _COLON_SCHEMES:
                self._begin(self._lead)
                self._colon = 3
            else:
                self._colon = 1
        else:
            self._colon = 0
        if self._open and lower not in _SCHEME_CHARACTERS and _written_slash(self._run, self._lead):
            self._begin(self._lead)  # "&#47;" or "&sol;" in an attribute: the browser reads the character
        if lower in _SCHEME_CHARACTERS:
            if not self._run:
                self._lead = last
            self._run = (self._run + lower)[-16:]
            self._letter = self._letter or lower.isalpha()
            if self._run == "www.":
                self._begin(self._lead)  # link finders read a host here
        else:
            self._run, self._letter = "", False

    def _begin(self, lead: str) -> None:
        """A URL has started; ``lead`` is the character before it."""
        if lead == "<":
            self._angle = True
            return
        quoted = lead in ("\"", "'")
        if quoted:
            self._closers.add(lead)
        self._closers |= self._open
        if not quoted and not (lead == "=" and " " in self._open):
            self._bare = True


class StreamingRestorer:
    """Restore an isolated text stream using an immutable mapping snapshot.

    feed accepts either all str chunks or all UTF-8 bytes chunks. The byte
    decoder additionally retains at most three incomplete UTF-8 bytes.
    The lexical holdback is always at most 64 characters.
    """

    def __init__(
        self,
        mapping: Mapping[str, str],
        *,
        sent_tokens: frozenset[str] | None = None,
    ) -> None:
        self._mapping = _snapshot(mapping)
        self._sent = frozenset(self._mapping) if sent_tokens is None else sent_tokens
        if not self._sent <= self._mapping.keys():
            raise ValueError("sent-token inventory exceeds mapping snapshot")
        self._pending = ""
        self._previous = ""
        self._counts: Counter[str] = Counter()
        self._unknown: list[str] = []
        self._withheld: list[str] = []
        self._url = _UrlContext()
        self._tolerant = 0
        self._closed = False
        self._failed = False
        self._mode: type | None = None
        self._decoder = codecs.getincrementaldecoder("utf-8")("strict")

    @property
    def holdback_characters(self) -> int:
        return len(self._pending)

    @property
    def report(self) -> RestoreReport:
        return RestoreReport(
            dict(self._counts), tuple(self._unknown),
            tuple(sorted(self._sent - self._counts.keys() - set(self._withheld))),
            self._tolerant, len(self._withheld),
        )

    def _take(self, raw: str, atom: _Atom) -> str:
        """Account one atom. A resolved token inside a URL is withheld: left as written."""

        self._previous = raw[-1]
        output = atom.output
        if atom.token is not None:
            self._tolerant += int(atom.tolerant)
            if self._url.inside:
                self._withheld.append(atom.token)
                output = raw
            else:
                self._counts[atom.token] += 1
        if atom.unknown is not None:
            self._unknown.append(atom.unknown)
        if atom.token is not None and output is not raw:
            self._url.restored(output)
        else:
            opaque = atom.token is not None or atom.unknown is not None
            self._url.advance(_OPAQUE if opaque else raw)
        return output

    def _drain(self, *, final: bool, reject_incomplete: bool) -> str:
        output: list[str] = []
        while self._pending:
            atom = _step(
                self._pending, self._previous, self._mapping,
                final=final, reject_incomplete=reject_incomplete,
            )
            if atom is None:
                break
            raw = self._pending[:atom.consumed]
            self._pending = self._pending[atom.consumed:]
            output.append(self._take(raw, atom))
        return "".join(output)

    def _characters(self, text: str) -> str:
        output: list[str] = []
        for character in text:
            if len(self._pending) == MAXIMUM_HOLDBACK_CHARACTERS:
                self._pending = ""
                self._failed = True
                raise StreamingRestorationError("token prefix exceeds holdback limit")
            self._pending += character
            output.append(self._drain(final=False, reject_incomplete=True))
        return "".join(output)

    def feed(self, chunk: str | bytes) -> str:
        if self._closed or self._failed:
            raise StreamingRestorationError("restoration stream is not usable")
        if type(chunk) not in {str, bytes}:
            raise TypeError("stream chunks must be text or UTF-8 bytes")
        if self._mode is not None and self._mode is not type(chunk):
            raise TypeError("stream cannot mix text and byte chunks")
        self._mode = type(chunk)
        try:
            text = self._decoder.decode(chunk, final=False) if isinstance(chunk, bytes) else chunk
            return self._characters(text)
        except UnicodeError:
            self._failed = True
            raise StreamingRestorationError("invalid streamed UTF-8") from None

    def close(self) -> str:
        if self._closed or self._failed:
            raise StreamingRestorationError("restoration stream is not usable")
        self._closed = True
        try:
            suffix = ""
            if self._mode is bytes:
                suffix = self._characters(self._decoder.decode(b"", final=True))
            return suffix + self._drain(final=True, reject_incomplete=True)
        except UnicodeError:
            self._failed = True
            raise StreamingRestorationError("truncated streamed UTF-8") from None

    def finish(self) -> str:
        """Compatibility spelling; callers should use close()."""

        return self.close()


def restore_text(
    text: str,
    mapping: Mapping[str, str],
    *,
    sent_tokens: frozenset[str] | None = None,
) -> RestoreResult:
    if not isinstance(text, str):
        raise TypeError("restoration input must be text")
    stream = StreamingRestorer(mapping, sent_tokens=sent_tokens)
    # Complete text can retain/report malformed tokens rather than emit them
    # incrementally. No regex replacement ever examines restored originals.
    output: list[str] = []
    index = 0
    while index < len(text):
        # A piece at a time, as a stream would hold it: copying all the text left at each step would cost its square.
        # An atom that needs more (a bracket that closes far away) doubles the piece, which it then uses up.
        atom, size = None, MAXIMUM_HOLDBACK_CHARACTERS
        while atom is None:
            atom = _step(
                text[index:index + size], stream._previous, stream._mapping,
                final=index + size >= len(text), reject_incomplete=False,
            )
            size *= 2
        raw = text[index:index + atom.consumed]
        output.append(stream._take(raw, atom))
        index += atom.consumed
    return RestoreResult("".join(output), stream.report)


def _reject_constant(value: str) -> None:
    raise ValueError("non-JSON number")


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def restore_tool_arguments(json_text: str, mapping: Mapping[str, str]) -> str:
    """Restore complete JSON only; unknown tokens or key collisions block.

    Syntax recovery is not execution authority. M4 must additionally validate
    the tool schema, paths, fixed enums, destination and local action. Each
    string is restored on its own, so a token inside a URL there stays a
    placeholder, as in text.
    """

    snapshot = _snapshot(mapping)

    def string(value: str) -> str:
        result = restore_text(value, snapshot)
        if result.report.unknown_tokens:
            raise ToolArgumentsError("unresolved tool argument token")
        return result.text

    def walk(value: object) -> object:
        if isinstance(value, str):
            return string(value)
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                restored_key = string(key)
                if restored_key in result:
                    raise ToolArgumentsError("restored JSON keys collide")
                result[restored_key] = walk(item)
            return result
        return value

    try:
        parsed = json.loads(
            json_text, object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        return json.dumps(
            walk(parsed), ensure_ascii=False, allow_nan=False,
            separators=(",", ":"),
        )
    except ToolArgumentsError:
        raise
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise ToolArgumentsError("invalid or unsupported tool argument JSON") from None


class ToolCallAccumulator:
    """Buffer argument deltas by call index. Completion is explicit, not inferred."""

    def __init__(
        self,
        mapping: Mapping[str, str],
        *,
        maximum_argument_bytes: int = 1024 * 1024,
        maximum_total_bytes: int = 8 * 1024 * 1024,
    ) -> None:
        if maximum_argument_bytes <= 0 or maximum_total_bytes <= 0:
            raise ValueError("positive tool argument bounds required")
        self._mapping = _snapshot(mapping)
        self._per_call = maximum_argument_bytes
        self._maximum_total = maximum_total_bytes
        self._chunks: dict[int, list[str]] = {}
        self._sizes: dict[int, int] = {}
        self._finished: set[int] = set()

    def feed(self, index: int, delta: str) -> None:
        if type(index) is not int or index < 0 or not isinstance(delta, str):
            raise ToolArgumentsError("invalid tool argument delta")
        if index in self._finished:
            raise ToolArgumentsError("tool call index is already completed")
        try:
            size = len(delta.encode("utf-8"))
        except UnicodeError:
            raise ToolArgumentsError("invalid tool argument text") from None
        if (
            self._sizes.get(index, 0) + size > self._per_call
            or sum(self._sizes.values()) + size > self._maximum_total
        ):
            self.cancel(index)
            raise ToolArgumentsError("tool argument buffer bound exceeded")
        self._chunks.setdefault(index, []).append(delta)
        self._sizes[index] = self._sizes.get(index, 0) + size

    def complete(self, index: int) -> str:
        if index in self._finished or index not in self._chunks:
            raise ToolArgumentsError("tool call is absent or already completed")
        raw = "".join(self._chunks.pop(index))
        self._sizes.pop(index)
        self._finished.add(index)
        return restore_tool_arguments(raw, self._mapping)

    def cancel(self, index: int) -> None:
        self._chunks.pop(index, None)
        self._sizes.pop(index, None)
        self._finished.add(index)


# Import-compatible scope contracts for adapters that remain deferred.
@dataclass(frozen=True, slots=True)
class TokenInventory:
    token_counts: tuple[tuple[str, int], ...]
    entity_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class RestorationScope:
    conversation_id: str
    request_id: str
    authorised_tokens: frozenset[str]
    expected_inventory: TokenInventory
    for_tool_execution: bool = False


@dataclass(frozen=True, slots=True)
class RestorationReport:
    restored_count: int
    unknown_count: int
    dropped_count: int
    invented_count: int
    mangled_count: int
    ambiguous_count: int
    reasons: tuple[ReasonCode, ...]
    safe_for_tool_execution: bool


@dataclass(frozen=True, slots=True)
class RestorationResult:
    local: LocalText
    canonical_redacted: RedactedText
    report: RestorationReport


class TolerantTokenMatcher(Protocol):
    """Reserved adapter extension point; the core lexer is not replaceable."""

    def match(self, text: str, scope: RestorationScope) -> tuple: ...


@dataclass(frozen=True, slots=True)
class Restorer:
    vault: Vault
    tolerant_matcher: TolerantTokenMatcher | None = None

    def restore(
        self, response: RedactedText, scope: RestorationScope
    ) -> RestorationResult:
        available = self.vault.mapping(scope.conversation_id)
        mapping = {
            token: value for token, value in available.items()
            if token in scope.authorised_tokens
        }
        sent = frozenset(
            token for token, count in scope.expected_inventory.token_counts
            if count > 0 and token in mapping
        )
        result = restore_text(response.text, mapping, sent_tokens=sent)
        report = result.report
        missing_map = scope.authorised_tokens - mapping.keys()
        safe = not report.unknown_tokens and not missing_map
        reasons = []
        if report.unknown_tokens or missing_map:
            reasons.append(ReasonCode.UNKNOWN_TOKEN)
        if report.dropped_entities:
            reasons.append(ReasonCode.DROPPED_TOKEN)
        if report.tolerant_count:
            reasons.append(ReasonCode.MANGLED_TOKEN)
        legacy = RestorationReport(
            report.restored_count, report.unknown_count + len(missing_map),
            report.dropped_count, report.unknown_count, report.tolerant_count,
            0, tuple(reasons), safe,
        )
        return RestorationResult(LocalText(result.text), response, legacy)

    def compare_inventory(
        self, output: RedactedText, scope: RestorationScope
    ) -> RestorationReport:
        return self.restore(output, scope).report
