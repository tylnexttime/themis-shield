"""Shared types, limits, safe zip and XML reading, format detection and rendering for the file adapters."""

from __future__ import annotations

import contextvars
import hashlib
import re
import time
import zipfile
from urllib.parse import unquote
from xml.parsers import expat
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET


class FormatError(Exception):
    """A file that cannot be read at all. The message is a fixed reason code, never file content."""


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 512 * 1024 * 1024
    max_zip_entries: int = 20_000
    max_zip_total_bytes: int = 1024 * 1024 * 1024      # uncompressed, all members
    max_member_bytes: int = 256 * 1024 * 1024          # uncompressed, one member (a held picture or video may be big)
    max_ratio: int = 200                                # uncompressed / compressed, members over 1 MB
    # Anything still parsed or decoded whole (a Word, PowerPoint or ODF body, a JSON or XML file, a text or CSV file):
    # the BACKSTOP. Excel sheets, shared strings and other parts are streamed and do not meet it. Measured 07/12/2026
    # under a 2 GB job memory cap, worst case first: a Word body of 64 MB peaks at 1,086 MB of commit (32 MB: 562 MB,
    # about 17 times the XML); CSV, JSON and text stop on the surface and text totals before 64 MB (64 MB of CSV: 617 MB,
    # of text: 162 MB). 64 MB keeps the worst file near 1.1 GB, under the PDF child's 1.5 GB cap; 128 MB would need
    # about 2.2 GB beside a resident 26B model on a 32 GB laptop. Over it: refused (fail closed), never parsed.
    max_parsed_bytes: int = 64 * 1024 * 1024
    # Checked on every add, so extraction stops as soon as a file crosses them, not after it has built everything.
    max_surfaces: int = 1_000_000
    max_text_chars: int = 64 * 1024 * 1024
    max_cells: int = 5_000_000
    max_image_pixels: int = 50_000_000                  # one picture, or one PDF page as rendered for OCR
    max_pdf_pages: int = 2_000
    max_xml_depth: int = 256                           # element nesting in any XML part (refused deeper: R2-03)
    max_sql_seconds: int = 120                         # reading one SQLite database (a generated column can be slow)
    # One file, any format (DD-49): a shape nobody thought of can be slow without being large. Checked in every loop
    # that runs per element, cell, value or surface; over it the file is refused ("over-time").
    max_seconds: float = 300
    # A PDF is read in a child process with a hard memory cap and a wall-clock limit (R2-05: PDFium decodes a content
    # stream whole, so a 1.2 MB file can ask for gigabytes). Over either: FormatError("pdf-too-costly").
    max_pdf_child_bytes: int = 1536 * 1024 * 1024
    max_pdf_seconds: float = 300


DEFAULT_LIMITS = Limits()


@dataclass
class Surface:
    address: str      # where the text lives: 'sheet "Staff"!row 7', 'slide 3 notes', 'document properties: creator'
    text: str
    kind: str = "body"  # body | name | metadata | comment | revision | header | footer | note | hidden | formula
    #                     | schema | alt-text | copy | query | ocr | other (a package part no adapter reads itself)
    picture: str | tuple[str, ...] | None = None  # sha256 of the picture this text was read from (OCR) or that it
    #                     describes (alt text), so it is withheld with it; a tuple for alt text of a drawing that shows
    #                     several pictures (a group, an SVG and its raster): it follows the most restrictive decision
    #                     among them (DD-63/DD-64). Read it through picture_shas().


# R5-02: characters that render as nothing (NUL and the other C0 controls except tab, newline and carriage return; the
# zero-width space, non-joiner and joiner, the word joiner and the zero-width no-break space). Removed from every
# surface's text and address before anything reads it, so no value can reach a release that becomes readable only
# once they are dropped (a UTF-16 value read byte by byte, "M\x00a\x00r\x00a"). Offsets and character counts are
# taken from the cleaned text everywhere (render, layout, the clean package), so they stay consistent; the raw text
# is kept nowhere.
_INVISIBLE = re.compile("[\x00-\x08\x0e-\x1b\u200b-\u200d\u2060\ufeff]")
# Form feed, vertical tab and the four C0 separators (FS, GS, RS, US) separate words: they become a space, so two words
# they divide are never joined into one that a detector does not see.
_SEPARATORS = re.compile("[\x0b\x0c\x1c-\x1f]")


def clean_text(text: str) -> str:
    """``text`` with NUL, the other C0 controls (tab, newline and carriage return kept) and zero-width characters
    removed, and form feed, vertical tab and the C0 separators turned into a space (R5-02)."""
    return _INVISIBLE.sub("", _SEPARATORS.sub(" ", text))


def picture_shas(value) -> tuple[str, ...]:
    """A Surface.picture (None, one sha256, or a tuple of them) as a tuple of sha256s."""
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(value)


@dataclass
class Unreadable:
    address: str
    reason: str       # fixed code: image, embedded-object, macro, data-model, encrypted, over-limit, residue, ...
    picture: str | None = None  # sha256 of the picture this hold is about (picture-not-checked, ocr-low-confidence)


@dataclass
class Picture:
    """One picture as an identifiable unit (docs/FORMATS.md, "Pictures"): its sha256 and size in bytes, never its
    content. ``address`` is where it sits in the file (a part name, "picture", "page 3 pictures"); addresses can hold
    names, so they go into the text package only, never into a vetting record. For a PDF page the unit is the page as
    rendered for OCR (sha256 over the rendered pixels)."""

    sha256: str
    size: int
    address: str


# The limits of the extraction in progress (set by formats.extract), so Extraction.add can stop a file early.
ACTIVE_LIMITS: contextvars.ContextVar = contextvars.ContextVar("themis_format_limits", default=None)
# The monotonic time by which the extraction in progress must finish (set by formats.extract; DD-49).
ACTIVE_DEADLINE: contextvars.ContextVar = contextvars.ContextVar("themis_format_deadline", default=None)


def check_deadline() -> None:
    """Refuse the file in progress once its time budget is spent (FormatError "over-time")."""
    deadline = ACTIVE_DEADLINE.get()
    if deadline is not None and time.monotonic() > deadline:
        raise FormatError("over-time")


@dataclass
class Extraction:
    format: str
    surfaces: list[Surface] = field(default_factory=list)
    unreadable: list[Unreadable] = field(default_factory=list)
    chars: int = 0
    pictures: list[Picture] = field(default_factory=list)   # one entry per distinct picture (by sha256)

    def add(self, address: str, text, kind: str = "body", picture: str | None = None) -> None:
        check_deadline()
        if text is None:
            return
        text = clean_text(str(text))
        if text.strip():
            self.surfaces.append(Surface(clean_text(str(address)), text, kind, picture))
            self.chars += len(text)
            limits = ACTIVE_LIMITS.get() or DEFAULT_LIMITS
            if len(self.surfaces) > limits.max_surfaces:
                raise FormatError("too-many-surfaces")
            if self.chars > limits.max_text_chars:
                raise FormatError("too-much-text")

    def hold(self, address: str, reason: str, picture: str | None = None) -> None:
        self.unreadable.append(Unreadable(address, reason, picture))

    def add_picture(self, sha256: str, size: int, address: str) -> str:
        """Record a picture as a unit (once per distinct sha256); returns its sha256 for the surfaces and holds."""
        if not any(item.sha256 == sha256 for item in self.pictures):
            self.pictures.append(Picture(sha256, size, address))
        return sha256

    @property
    def complete(self) -> bool:
        """True only when every part was read. A file with any unreadable part must be held, never released."""
        return not self.unreadable

    def check(self, limits: Limits) -> None:
        if len(self.surfaces) > limits.max_surfaces:
            raise FormatError("too-many-surfaces")
        if sum(len(s.text) for s in self.surfaces) > limits.max_text_chars:
            raise FormatError("too-much-text")


# ---------------------------------------------------------------------------------------------------------------- zip
class TrackingZip(zipfile.ZipFile):
    """A ZipFile that remembers which members were read, so read_other_parts() can find the ones nobody read."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.read_names: set[str] = set()
        self.limits: Limits = DEFAULT_LIMITS

    def read_parsed(self, name: str) -> bytes:
        """A member that will be parsed or decoded whole: refused over Limits.max_parsed_bytes (see Limits)."""
        if self.getinfo(name).file_size > self.limits.max_parsed_bytes:
            raise FormatError("part-too-large")
        return self.read(name)

    def read(self, name, pwd=None):
        data = super().read(name, pwd)
        self.read_names.add(name.filename if isinstance(name, zipfile.ZipInfo) else name)
        return data


def open_zip(path, limits: Limits) -> zipfile.ZipFile:  # noqa: C901
    """Open an untrusted zip (a path or a file object) after checking every member's declared size, its ratio, the
    entry count and the total. CPython's reader never returns more than a member's declared size (a lying header
    ends in a CRC error, which extract() turns into a refusal), so checking the declared sizes bounds the reading."""
    check_zip_directory(path, limits)
    try:
        archive = TrackingZip(path)
    except (zipfile.BadZipFile, OSError, ValueError):
        raise FormatError("bad-zip") from None
    infos = archive.infolist()
    if len(infos) > limits.max_zip_entries:
        raise FormatError("zip-too-many-entries")
    # Two members with one name: zipfile returns the last, so the first would be neither read nor held (R2-16).
    # Part names compare case-insensitively in Office packages.
    if len({info.filename.lower() for info in infos}) != len(infos):
        raise FormatError("zip-duplicate-name")
    total = 0
    for info in infos:
        if info.filename.endswith("/") and info.file_size > 0:      # a "folder" that carries data (R2-27)
            raise FormatError("zip-folder-with-data")
        if info.flag_bits & 0x1:
            raise FormatError("encrypted")
        if info.file_size > limits.max_member_bytes:
            raise FormatError("zip-member-too-large")
        if info.file_size > 1024 * 1024 and info.file_size > limits.max_ratio * max(info.compress_size, 1):
            raise FormatError("zip-ratio")
        total += info.file_size
        if total > limits.max_zip_total_bytes:
            raise FormatError("zip-too-large")
    archive.limits = limits
    return archive


_DECL = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


class _Declared(Exception):
    pass


class _TooDeep(Exception):
    pass


def _refuse(*_args) -> None:
    raise _Declared


def check_zip_directory(source, limits: Limits) -> None:
    """Refuse a zip whose central directory declares too many entries BEFORE zipfile builds an object per entry
    (about 400 bytes of memory each: a 512 MB file could hold 11 million; R2-06). Reads the end-of-central-directory
    record, and the Zip64 one when the classic record overflows."""
    handle = open(source, "rb") if isinstance(source, (str, Path)) else source
    try:
        handle.seek(0, 2)
        size = handle.tell()
        tail_size = min(size, 65_536 + 22)
        handle.seek(size - tail_size)
        tail = handle.read(tail_size)
        at = tail.rfind(b"PK\x05\x06")
        if at < 0 or at + 22 > len(tail):
            return                                     # not a zip zipfile can open either; it will say so
        entries = int.from_bytes(tail[at + 10:at + 12], "little")
        directory = int.from_bytes(tail[at + 12:at + 16], "little")
        if entries == 0xFFFF or directory == 0xFFFFFFFF:
            locator = tail.rfind(b"PK\x06\x07", 0, at)
            if locator >= 0:
                offset = int.from_bytes(tail[locator + 8:locator + 16], "little")
                if 0 <= offset < size:
                    handle.seek(offset)
                    record = handle.read(56)
                    if record[:4] == b"PK\x06\x06":
                        entries = int.from_bytes(record[32:40], "little")
                        directory = int.from_bytes(record[40:48], "little")
        if entries > limits.max_zip_entries or directory > limits.max_zip_entries * 1024:
            raise FormatError("zip-too-many-entries")
    finally:
        if handle is not source:
            handle.close()
        else:
            handle.seek(0)


def parse_xml(data: bytes) -> ET.Element:
    """Parse untrusted XML. Any DOCTYPE or ENTITY declaration is refused, so no entity can expand or resolve.

    The byte pattern alone is not enough: a UTF-16 document spells "<!DOCTYPE" with NULs between the letters. So expat
    itself reads the document first with handlers that stop at any declaration, whatever the encoding."""
    if _DECL.search(data):
        raise FormatError("xml-declarations")
    checker = expat.ParserCreate()
    checker.StartDoctypeDeclHandler = _refuse
    checker.EntityDeclHandler = _refuse
    checker.UnparsedEntityDeclHandler = _refuse
    limit = (ACTIVE_LIMITS.get() or DEFAULT_LIMITS).max_xml_depth
    depth = [0]
    count = [0]

    def start(*_args):
        depth[0] += 1
        if depth[0] > limit:
            raise _TooDeep
        count[0] += 1
        if not count[0] & 4095:
            check_deadline()

    def end(*_args):
        depth[0] -= 1

    checker.StartElementHandler = start
    checker.EndElementHandler = end
    try:
        checker.Parse(data, True)
    except _Declared:
        raise FormatError("xml-declarations") from None
    except _TooDeep:          # nesting makes every walk over the tree slow (quadratic in the Office walks): R2-03
        raise FormatError("too-deep") from None
    except (expat.ExpatError, ValueError, LookupError):
        raise FormatError("bad-xml") from None
    try:
        # Comments and processing instructions are kept as nodes, so a value written in a comment is read (R2-25).
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        parser.feed(data)
        return parser.close()
    except ET.ParseError:
        raise FormatError("bad-xml") from None


class StopStream(Exception):
    """Raised by a stream_xml callback to stop reading the part early (a limit was reached)."""


def _check_declarations_stream(archive: zipfile.ZipFile, name: str) -> None:
    """parse_xml's DOCTYPE/ENTITY refusal, fed in 1 MB chunks so a large part is never held whole."""
    checker = expat.ParserCreate()
    checker.StartDoctypeDeclHandler = _refuse
    checker.EntityDeclHandler = _refuse
    checker.UnparsedEntityDeclHandler = _refuse
    limit = (ACTIVE_LIMITS.get() or DEFAULT_LIMITS).max_xml_depth
    depth = [0]
    count = [0]

    def start(*_args):
        depth[0] += 1
        if depth[0] > limit:
            raise _TooDeep
        count[0] += 1
        if not count[0] & 4095:
            check_deadline()

    def end(*_args):
        depth[0] -= 1

    checker.StartElementHandler = start
    checker.EndElementHandler = end
    try:
        with archive.open(name) as stream:
            while chunk := stream.read(1 << 20):
                checker.Parse(chunk, False)
        checker.Parse(b"", True)
    except _Declared:
        raise FormatError("xml-declarations") from None
    except _TooDeep:
        raise FormatError("too-deep") from None
    except (expat.ExpatError, ValueError, LookupError):
        raise FormatError("bad-xml") from None


def stream_xml(archive: zipfile.ZipFile, name: str, on_start, on_end, on_tail=None, keep=frozenset()) -> None:
    """Read one XML part as a stream, in bounded memory (DEV-DEBT DD-44).

    ``on_start(element, stack)`` sees an element's attributes; ``on_end(element, stack)`` sees its text and, for an
    element in ``keep`` (a spreadsheet cell, a shared string), its whole subtree. ``on_tail(element, text)`` gets the
    text after an element. Every element is removed from the tree as soon as it has been seen (a kept element when it
    ends, with its subtree), so memory depends on the largest kept element, not on the part. A callback raises
    StopStream to stop early. The declaration check runs first, as a separate streaming pass."""
    _check_declarations_stream(archive, name)
    if isinstance(archive, TrackingZip):
        archive.read_names.add(name)
    stack: list = []
    keeping = 0
    pending = None
    try:
        with archive.open(name) as stream:
            for event, element in ET.iterparse(stream, events=("start", "end")):
                check_deadline()
                if pending is not None:        # its tail is complete now: report it, then drop the element
                    if on_tail is not None and pending.tail and pending.tail.strip():
                        on_tail(pending, pending.tail)
                    if stack:
                        try:
                            stack[-1].remove(pending)
                        except ValueError:
                            pass
                    pending = None
                if event == "start":
                    stack.append(element)
                    if element.tag in keep:
                        keeping += 1
                    on_start(element, stack)
                else:
                    stack.pop()
                    on_end(element, stack)
                    if element.tag in keep:
                        keeping -= 1
                    if keeping == 0:
                        pending = element
    except StopStream:
        return
    except ET.ParseError:
        raise FormatError("bad-xml") from None


def zip_xml(archive: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        return parse_xml(_read_parsed(archive, name))
    except KeyError:
        return None


# -------------------------------------------------------------------------------------------------------- detection
_SQLITE = b"SQLite format 3\x00"
_BINARY_SIGNATURES = (b"%PDF", b"\x1f\x8b", b"PK\x03\x04", b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"7z\xbc\xaf",
                      b"Rar!", b"BZh", b"\xfd7zXZ", b"MZ")
_ZIP = (b"PK\x03\x04", b"PK\x05\x06")
EXTENSIONS = {
    ".txt": "text", ".md": "text", ".log": "text", ".ini": "text", ".cfg": "text", ".conf": "text", ".env": "text",
    ".yaml": "text", ".yml": "text", ".toml": "text", ".html": "text", ".htm": "text", ".pbip": "text",
    ".tmdl": "text", ".m": "text", ".sql": "text", ".py": "text", ".ps1": "text", ".sh": "text",
    ".csv": "csv", ".tsv": "tsv",
    ".json": "json", ".geojson": "json", ".pbir": "json", ".pbism": "json", ".jsonl": "jsonl", ".ndjson": "jsonl",
    ".xml": "xml",
    ".docx": "docx", ".docm": "docx", ".dotx": "docx", ".dotm": "docx",
    ".xlsx": "xlsx", ".xlsm": "xlsx", ".xltx": "xlsx", ".xltm": "xlsx",
    ".pptx": "pptx", ".pptm": "pptx", ".potx": "pptx", ".potm": "pptx",
    ".odt": "odt", ".ods": "ods", ".odp": "odp",
    ".db": "sqlite", ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db3": "sqlite",
    ".pbix": "pbix", ".pbit": "pbit",
    ".pdf": "pdf",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".bmp": "image", ".tif": "image",
    ".tiff": "image", ".webp": "image",
}
REFUSED = {
    ".gdoc": "google-shortcut-export-first", ".gsheet": "google-shortcut-export-first",
    ".gslides": "google-shortcut-export-first", ".gdraw": "google-shortcut-export-first",
    ".gform": "google-shortcut-export-first",
    ".doc": "legacy-binary-office", ".xls": "legacy-binary-office",
    ".ppt": "legacy-binary-office", ".xlsb": "binary-workbook",
}
_ZIP_FORMATS = {"docx", "xlsx", "pptx", "odt", "ods", "odp", "pbix", "pbit"}
_ODF_MIME = {"odt": b"application/vnd.oasis.opendocument.text",
             "ods": b"application/vnd.oasis.opendocument.spreadsheet",
             "odp": b"application/vnd.oasis.opendocument.presentation"}
_OOXML_MAIN = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}


def detect_format(path: Path) -> str:
    """The format, from the extension AND the bytes; they must agree. Raises FormatError otherwise."""
    suffix = path.suffix.lower()
    if suffix in REFUSED:
        raise FormatError(REFUSED[suffix])
    with open(path, "rb") as handle:
        head = handle.read(8192)
    if head.startswith(_SQLITE):
        if suffix not in EXTENSIONS or EXTENSIONS[suffix] == "sqlite":
            return "sqlite"
        raise FormatError("extension-mismatch")
    kind = EXTENSIONS.get(suffix)
    if kind is None:
        raise FormatError("unknown-format")
    if kind == "sqlite":
        raise FormatError("extension-mismatch")
    is_zip = head.startswith(_ZIP)
    if kind == "pdf":
        if b"%PDF-" not in head[:1024]:
            raise FormatError("extension-mismatch")
        return kind
    if kind == "image":
        from .ocr import is_image
        if not is_image(head):
            raise FormatError("extension-mismatch")
        return kind
    if kind in _ZIP_FORMATS:
        if not is_zip:
            raise FormatError("extension-mismatch")
        check_zip_directory(path, DEFAULT_LIMITS)            # before zipfile builds the directory (R2-06)
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if kind in _ODF_MIME:
                # Read before any zip limit is checked, so bounded here: the real member is under 50 bytes.
                if ("mimetype" not in names or archive.getinfo("mimetype").file_size > 256
                        or archive.read("mimetype").strip() != _ODF_MIME[kind]):
                    raise FormatError("extension-mismatch")
            elif kind in _OOXML_MAIN:
                if "[Content_Types].xml" not in names or _OOXML_MAIN[kind] not in names:
                    raise FormatError("extension-mismatch")
            elif not ({"Report/Layout", "DataModelSchema", "DataMashup"} & names):
                raise FormatError("extension-mismatch")
        return kind
    if is_zip:
        raise FormatError("extension-mismatch")
    if head.lstrip().startswith(_BINARY_SIGNATURES):       # a PDF, archive or picture renamed to .md (R2-30)
        raise FormatError("binary-content")
    if b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")) and not _bomless_utf16(head):
        raise FormatError("binary-content")
    return kind


def _read_parsed(archive, name: str) -> bytes:
    if isinstance(archive, TrackingZip):
        return archive.read_parsed(name)
    if archive.getinfo(name).file_size > DEFAULT_LIMITS.max_parsed_bytes:
        raise FormatError("part-too-large")
    return archive.read(name)


def read_bytes_parsed(path: Path, limits: Limits) -> bytes:
    """A file that will be parsed or decoded whole: refused over Limits.max_parsed_bytes."""
    if path.stat().st_size > limits.max_parsed_bytes:
        raise FormatError("text-too-large")
    return path.read_bytes()


def read_text(path: Path, limits: Limits, result: "Extraction | None" = None) -> str:
    text, damaged = decode_text_checked(read_bytes_parsed(path, limits))
    if damaged and result is not None:
        result.hold("text", "text-encoding-damaged")
    if result is not None and embedded_picture(text):
        result.hold("text (embedded picture as a data: URI)", "embedded-picture")
    return text


# A picture carried as text (review 4, R4-03): a data: URI whatever its case or line breaks, a base64 run that starts
# like a PNG, JPEG, GIF, WebP or BMP, or a hex dump that does. It is no picture unit (nobody can clear or withhold it
# alone), so the document holds for a person, or blocks in block mode.
_COMPACT = re.compile(r"\s+")
_NOT_BASE64 = re.compile(r"[^0-9A-Za-z+/=]+")
_NOT_HEX = re.compile(r"[^0-9A-Fa-f]+")
_DATA_URI = re.compile(r"data:image/", re.IGNORECASE)
# Base64 is case-sensitive: matched on the text with everything outside its alphabet removed (quotes, commas and line
# breaks between the pieces of a picture split over a JSON list or a wrapped URI no longer hide it).
_BASE64_IMAGE = re.compile(
    r"(?:iVBORw0KGgo|/9j/[0-9A-Za-z+/]|R0lGOD[lh]|UklGR[0-9A-Za-z+/]{4}XRUJQ|Qk[0-9A-Za-z+/]{2}AAAAAAA)"
    r"[0-9A-Za-z+/=]{60}")
_HEX_IMAGE = re.compile(r"(?:89504e470d0a1a0a|ffd8ffe[0-9a-f]|474946383[79]61)[0-9a-f]{60}", re.IGNORECASE)


def embedded_picture(text: str) -> bool:
    """Whether a text carries a picture in text form, whatever its case, line breaks or the punctuation between its
    pieces."""
    return bool(_DATA_URI.search(_COMPACT.sub("", text)) or _BASE64_IMAGE.search(_NOT_BASE64.sub("", text))
                or _HEX_IMAGE.search(_NOT_HEX.sub("", text)))


def _bomless_utf16(data: bytes) -> str | None:
    """UTF-16 without a byte-order mark (Power BI's report layout is UTF-16LE with none): NULs on one parity."""
    sample = data[:4096]
    if len(sample) < 4 or len(sample) % 2:
        sample = sample[: len(sample) - (len(sample) % 2)]
    if not sample:
        return None
    odd = sample[1::2].count(0) / (len(sample) // 2)
    even = sample[0::2].count(0) / (len(sample) // 2)
    if odd > 0.6 and even < 0.1:
        return "utf-16-le"
    if even > 0.6 and odd < 0.1:
        return "utf-16-be"
    return None


def decode_text(data: bytes) -> str:
    return decode_text_checked(data)[0]


def decode_text_checked(data: bytes) -> tuple[str, bool]:
    """(text, damaged). Never returns text with a NUL between its letters (R2-01): UTF-32 is recognised before UTF-16,
    BOM-less UTF-16 must decode strictly, and a result that is more than a trace of NULs is refused. A UTF-8 text with
    a few bad bytes is decoded as UTF-8 with replacement characters and reported damaged, not turned into cp1252
    mojibake as a whole (R2-07)."""
    try:
        if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
            text, damaged = data.decode("utf-32"), False
        elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text, damaged = data.decode("utf-16"), False
        elif (encoding := _bomless_utf16(data)) is not None:
            text, damaged = data.decode(encoding), False
        else:
            text, damaged = _decode_8bit(data)
    except UnicodeDecodeError:
        raise FormatError("text-encoding") from None
    if text.count("\x00") > max(4, len(text) // 100):
        raise FormatError("text-encoding")
    return text, damaged


def _decode_8bit(data: bytes) -> tuple[str, bool]:
    try:
        return data.decode("utf-8-sig"), False
    except UnicodeDecodeError:
        pass
    replaced = data.decode("utf-8", errors="replace")
    bad = replaced.count("\ufffd")
    # Mostly UTF-8 (valid multi-byte sequences present, bad bytes a small fraction): keep it UTF-8 and say so.
    if bad <= max(1, len(data) // 1000) and re.search(r"[^\x00-\x7f\ufffd]", replaced):
        return replaced, True
    return data.decode("cp1252", errors="replace"), False


# ------------------------------------------------------------------------------------------------------------ render
def render(extraction: Extraction) -> str:
    """One text package. Every surface sits under its address; unreadable parts are listed at the end."""
    return render_with_layout(extraction)[0]


def render_with_layout(extraction: Extraction) -> tuple[str, list[tuple[int | None, str, int, int]]]:
    """render(), plus where each piece sits in it: (surface index or None, role, start, end), covering the whole
    text in order. Roles: "head" (the file line), "address", "text" (a surface's text), "sep" (a newline), "tail"
    (the parts-not-read list). The clean package uses it to cut a de-identified text back into its surfaces."""
    pieces: list[tuple[int | None, str, str]] = [(None, "head", f"=== file ({extraction.format}) ===")]
    for index, surface in enumerate(extraction.surfaces):
        pieces.append((None, "sep", "\n"))
        pieces.append((index, "address",
                       f"[{surface.address}]" + ("" if surface.kind == "body" else f" ({surface.kind})")))
        pieces.append((None, "sep", "\n"))
        pieces.append((index, "text", surface.text))
    if extraction.unreadable:
        tail = ["=== parts not read (the file is held) ==="]
        tail.extend(f"- {item.address}: {item.reason}" for item in extraction.unreadable)
        pieces.append((None, "sep", "\n"))
        pieces.append((None, "tail", "\n".join(tail)))
    pieces.append((None, "sep", "\n"))
    layout, text, cursor = [], [], 0
    for index, role, value in pieces:
        layout.append((index, role, cursor, cursor + len(value)))
        text.append(value)
        cursor += len(value)
    return "".join(text), layout


def render_package(extraction: Extraction, *, decided=frozenset(), withheld=frozenset(), marker=None) -> str:
    """The text package for a release, after the picture decisions (themis vet).

    ``decided``: sha256s of pictures a decision covers (cleared or withheld): their holds leave the "parts not read"
    list, because the decision settles them. ``withheld``: the pictures withheld: the text read from them (OCR) is
    left out, and ``marker(sha256)`` stands where the picture was (at its first OCR surface; a withheld picture with
    no OCR text is listed under "pictures withheld"). Holds of pictures not decided stay listed, as in render()."""
    return render_package_with_layout(extraction, decided=decided, withheld=withheld, marker=marker)[0]


def render_package_with_layout(extraction: Extraction, *, decided=frozenset(), withheld=frozenset(), marker=None):
    """render_package(), plus its layout in render_with_layout()'s form: (surface index or None, role, start, end).
    A withheld picture's marker lines are pieces with no surface index (role "marker"): they are in the text and in the
    clean package's clean.md, but are no surface of the file."""
    marker = marker or (lambda sha: f"picture withheld ({sha[:4]})")
    pieces: list[tuple[int | None, str, str]] = [(None, "head", f"=== file ({extraction.format}) ===")]
    marked: set[str] = set()
    for index, surface in enumerate(extraction.surfaces):
        # Text of several pictures (alt text of a group) is left out if ANY of them is withheld (DD-64); one still
        # undecided holds the whole document (vetting), so it is released only when every one is cleared.
        out = [sha for sha in picture_shas(surface.picture) if sha in withheld]
        if out:
            for sha in out:
                if sha not in marked:
                    marked.add(sha)
                    pieces.append((None, "sep", "\n"))
                    # Only the marker: the address (a part name chosen by whoever made the file) never travels (R4-09).
                    pieces.append((None, "marker", marker(sha)))
            continue
        pieces.append((None, "sep", "\n"))
        pieces.append((index, "address",
                       f"[{surface.address}]" + ("" if surface.kind == "body" else f" ({surface.kind})")))
        pieces.append((None, "sep", "\n"))
        pieces.append((index, "text", surface.text))
    rest = [item for item in extraction.pictures if item.sha256 in withheld and item.sha256 not in marked]
    if rest:
        lines = ["=== pictures withheld (never released) ==="]
        for item in rest:
            lines.append(marker(item.sha256))
        pieces.append((None, "sep", "\n"))
        pieces.append((None, "marker", "\n".join(lines)))
    held = [item for item in extraction.unreadable if item.picture is None or item.picture not in decided]
    if held:
        tail = ["=== parts not read (the file is held) ==="]
        tail.extend(f"- {item.address}: {item.reason}" for item in held)
        pieces.append((None, "sep", "\n"))
        pieces.append((None, "tail", "\n".join(tail)))
    pieces.append((None, "sep", "\n"))
    layout, text, cursor = [], [], 0
    for index, role, value in pieces:
        layout.append((index, role, cursor, cursor + len(value)))
        text.append(value)
        cursor += len(value)
    return "".join(text), layout


# ------------------------------------------------------------------------------------------- parts no adapter reads
# Parts that hold no free text by their schema (formatting, themes, fonts, calculation order, view state), or a
# rendering of text read elsewhere. Everything else in a package that the format's adapter does not read itself is read
# here as plain text, so no part is silently skipped: a pivot cache (a full copy of the source rows, even after the
# source sheet is deleted), chart caches, external-link caches, Word document variables, custom XML (often bound to
# content controls), slide layouts, data connections.
# Anchored to where these parts really live (R2-15: a header related by its relationship file could sit at any name,
# so "styles.xml in any folder" or "anything under theme/" let real content be skipped).
STRUCTURAL_PARTS = re.compile(
    r"^(\[Content_Types\]\.xml|mimetype|META-INF/manifest\.xml|manifest\.rdf)$"
    r"|^(word|xl|ppt)/(styles|stylesWithEffects|fontTable|webSettings|calcChain|presProps|viewProps|tableStyles)\.xml$"
    r"|^(word|xl|ppt)/theme/theme\d+\.xml$|^(word|ppt)/fonts/[^/]+\.(odttf|ttf|otf|fntdata)$",
    re.IGNORECASE,
)
# A first-page thumbnail is skipped only if its bytes really are a picture (DEV-DEBT DD-43).
THUMBNAILS = re.compile(r"^(docProps/thumbnail\.(jpe?g|png|emf|wmf)|Thumbnails/thumbnail\.png)$", re.IGNORECASE)
_RELS = re.compile(r"(^|/)_rels/[^/]*\.rels$")
_XMLISH = re.compile(r"\.(xml|vml|rels)$", re.IGNORECASE)
_NOT_TEXT_ATTR = re.compile(
    r"^(rId\d+|\{?[0-9A-Fa-f-]{32,38}\}?|[-+]?[\d.,%]+|true|false|https?://schemas\..*|urn:.*|[A-Z]{1,3}\d+(:[A-Z]{1,3}\d+)?)$")


def _attr_text(key: str, value: str) -> bool:
    """Whether an attribute value can carry personal data. A pivot or chart cache keeps its values in "v" (kept
    whatever they look like); numbers of six or more digits are kept (a phone, a tax file number: R2-21)."""
    value = value.strip()
    if not value:
        return False
    if key.rsplit("}", 1)[-1] == "v" or re.fullmatch(r"[+(]?\d[\d ()+-]{5,}", value):
        return True
    return len(value) > 1 and bool(re.search(r"[^\W\d_]", value)) and not _NOT_TEXT_ATTR.match(value)


def _part_text_stream(archive: zipfile.ZipFile, name: str, limits: Limits) -> str:
    """_part_text in bounded memory: the part is streamed, its text total checked as it grows."""
    lines: list[str] = []
    total = [0]

    def keep(text: str) -> None:
        lines.append(text)
        total[0] += len(text)
        if total[0] > limits.max_text_chars:
            raise FormatError("too-much-text")

    def on_start(element, _stack):
        for key, value in element.attrib.items():
            if _attr_text(key, value):
                keep(value.strip())

    def on_end(element, _stack):
        if element.text and element.text.strip():
            keep(element.text.strip())

    def on_tail(_element, text):
        keep(text.strip())

    try:
        stream_xml(archive, name, on_start, on_end, on_tail)
    except FormatError as error:
        if str(error) != "bad-xml":
            raise
        # Legacy VML drawings are not well-formed XML: read the text between the tags, if the part is small enough to
        # hold whole.
        return _part_text(_read_parsed(archive, name))
    return "\n".join(lines)


def _part_text(data: bytes) -> str:
    """Element text and the attribute values that can carry text (pivot caches keep values in attributes)."""
    try:
        root = parse_xml(data)
    except FormatError:
        # Legacy VML drawings are not well-formed XML; take the text between the tags rather than skip the part.
        # "<[^<>]*>" cannot backtrack across "<": linear on a run of "<" with no ">" (R2-02, was quadratic).
        return re.sub(r"\s+", " ", re.sub(r"<[^<>]*>", " ", decode_text(data))).strip()
    lines = []
    for element in root.iter():
        for key, value in element.attrib.items():
            if _attr_text(key, value):
                lines.append(value.strip())
        for text in (element.text, element.tail):
            if text and text.strip():
                lines.append(text.strip())
    return "\n".join(lines)


def read_other_parts(archive: zipfile.ZipFile, result: Extraction, done, held) -> None:
    """Read every member that the adapter did not read (``done``), did not hold (``held``, a regex) and that is not
    structural. Relationship files contribute only their external targets (a mailto: or file: link names people and
    paths). A part that is neither XML nor structural is held as "unknown-part"."""
    done = set(done)
    for name in archive.namelist():
        if name.endswith("/"):
            continue
        if _RELS.search(name):             # read even when the adapter used it to find parts: it skips externals
            root = zip_xml(archive, name)
            for rel in root.iter() if root is not None else ():
                if rel.get("TargetMode") == "External" and rel.get("Target"):
                    target = rel.get("Target")
                    result.add(f"{name} external link", target, "metadata")
                    decoded = unquote(target)
                    if decoded != target:     # mailto:mara%40example.org: detection must see the "@" (R2-20)
                        result.add(f"{name} external link (decoded)", decoded, "metadata")
            continue
        if name in done or held.search(name) or STRUCTURAL_PARTS.search(name):
            continue
        if THUMBNAILS.search(name):
            from .ocr import is_image
            if is_image(archive.read(name)[:16]):
                continue
            result.hold(name, "unknown-part")
            continue
        if _XMLISH.search(name):
            result.add(f"part {name}", _part_text_stream(archive, name, getattr(archive, "limits", DEFAULT_LIMITS)),
                       "other")
        else:
            result.hold(name, "unknown-part")


# -------------------------------------------------------------------- what the adapters did not take (R2-10 to R2-14)
# Attributes that carry people's names, addresses or free text in Office and OpenDocument parts the adapters read.
NAME_ATTRS = frozenset({
    "author", "initials", "userId", "displayName", "displayText", "string", "alt", "instr", "href", "value",
    "current-value", "string-value", "formula", "prompt", "promptTitle", "error", "errorTitle", "tooltip", "display",
    "userName", "comment", "printed-by", "title", "descr", "description", "label", "help-message",
})
ELEMENT_ATTRS = {"filter": ("val",), "customWorkbookView": ("name",), "scenario": ("user",)}


def sweep_part(root, covered: frozenset, inside: frozenset, skip=None) -> str:
    """Text and name-carrying attributes of a part that its adapter did not take. ``covered``: tags whose text the
    adapter reads; ``inside``: tags whose whole text (descendants included) the adapter reads. Attributes are always
    looked at, even inside, since the adapters read text, not attributes. ``skip``: element -> local attribute names
    the adapter took itself, tagged with a picture (DD-63: alt text goes with its picture, so no untagged copy here);
    "#text" in it means the element's whole text (descendants included)."""
    lines: list[str] = []
    skip = skip or {}

    def walk(element, within: bool) -> None:
        check_deadline()
        tag = element.tag if isinstance(element.tag, str) else ""
        local = tag.rsplit("}", 1)[-1]
        dropped = skip.get(element, ())
        here = within or tag in inside or "#text" in dropped
        for key, value in element.attrib.items():
            name = key.rsplit("}", 1)[-1]
            if name in dropped:
                continue
            if (name in NAME_ATTRS or name in ELEMENT_ATTRS.get(local, ())) and value.strip():
                lines.append(value.strip())
        if not here and tag not in covered and element.text and element.text.strip():
            lines.append(element.text.strip())
        for child in element:
            walk(child, here)
            if not here and child.tail and child.tail.strip():
                lines.append(child.tail.strip())

    walk(root, False)
    return "\n".join(lines)


def sweep_read_parts(archive: zipfile.ZipFile, result: Extraction, covered: frozenset,
                     inside: frozenset = frozenset(), skip=frozenset(), exclude=None) -> None:
    """For every XML part the adapter read, one more surface with what the adapter did not take (kind "other"), so a
    value in an element or attribute no adapter looks for is still checked. Each part is parsed once more, at most
    (the parse limits apply). ``exclude(part name, root)``: sweep_part's ``skip`` for that part (DD-63)."""
    for name in sorted(getattr(archive, "read_names", ())):
        if name in skip or _RELS.search(name) or STRUCTURAL_PARTS.search(name) or not _XMLISH.search(name):
            continue
        root = zip_xml(archive, name)
        if root is None:
            continue
        text = sweep_part(root, covered, inside, exclude(name, root) if exclude is not None else None)
        if text:
            result.add(f"part {name} (text and names not read above)", text, "other")


def member_sha256(archive: zipfile.ZipFile, name: str) -> str:
    """sha256 of a zip member's bytes, streamed (not marked read): the same value ocr_embedded_images gives the
    picture unit, so an adapter can tag a picture's alt text before the units exist (DD-63)."""
    digest = hashlib.sha256()
    with zipfile.ZipFile.open(archive, name) as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()
