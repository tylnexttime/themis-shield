"""Shared types, limits, safe zip and XML reading, format detection and rendering for the file adapters."""

from __future__ import annotations

import contextvars
import re
import zipfile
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
    # Anything parsed or decoded whole (an XML or JSON part, a text, CSV, JSON or XML file). Measured 07/12/2026 under a
    # job memory cap: ElementTree plus the surfaces cost about 18 times the XML size (16 MB -> 320 MB peak commit,
    # 32 MB -> 594 MB, 64 MB -> 1,145 MB), so 32 MB keeps one file well under 1 GB. A sheet part of 32 MB is about
    # 300,000 rows; larger is refused (fail closed), never parsed.
    max_parsed_bytes: int = 32 * 1024 * 1024
    # Checked on every add, so extraction stops as soon as a file crosses them, not after it has built everything.
    max_surfaces: int = 1_000_000
    max_text_chars: int = 64 * 1024 * 1024
    max_cells: int = 5_000_000
    max_image_pixels: int = 50_000_000                  # one picture, or one PDF page as rendered for OCR
    max_pdf_pages: int = 2_000


DEFAULT_LIMITS = Limits()


@dataclass
class Surface:
    address: str      # where the text lives: 'sheet "Staff"!row 7', 'slide 3 notes', 'document properties: creator'
    text: str
    kind: str = "body"  # body | name | metadata | comment | revision | header | footer | note | hidden | formula
    #                     | schema | alt-text | copy | query | ocr | other (a package part no adapter reads itself)


@dataclass
class Unreadable:
    address: str
    reason: str       # fixed code: image, embedded-object, macro, data-model, encrypted, over-limit, residue, ...


# The limits of the extraction in progress (set by formats.extract), so Extraction.add can stop a file early.
ACTIVE_LIMITS: contextvars.ContextVar = contextvars.ContextVar("themis_format_limits", default=None)


@dataclass
class Extraction:
    format: str
    surfaces: list[Surface] = field(default_factory=list)
    unreadable: list[Unreadable] = field(default_factory=list)
    chars: int = 0

    def add(self, address: str, text, kind: str = "body") -> None:
        if text is None:
            return
        text = str(text)
        if text.strip():
            self.surfaces.append(Surface(address, text, kind))
            self.chars += len(text)
            limits = ACTIVE_LIMITS.get() or DEFAULT_LIMITS
            if len(self.surfaces) > limits.max_surfaces:
                raise FormatError("too-many-surfaces")
            if self.chars > limits.max_text_chars:
                raise FormatError("too-much-text")

    def hold(self, address: str, reason: str) -> None:
        self.unreadable.append(Unreadable(address, reason))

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
    try:
        archive = TrackingZip(path)
    except (zipfile.BadZipFile, OSError, ValueError):
        raise FormatError("bad-zip") from None
    infos = archive.infolist()
    if len(infos) > limits.max_zip_entries:
        raise FormatError("zip-too-many-entries")
    total = 0
    for info in infos:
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


def _refuse(*_args) -> None:
    raise _Declared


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
    try:
        checker.Parse(data, True)
    except _Declared:
        raise FormatError("xml-declarations") from None
    except (expat.ExpatError, ValueError, LookupError):
        raise FormatError("bad-xml") from None
    try:
        return ET.fromstring(data)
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
    try:
        with archive.open(name) as stream:
            while chunk := stream.read(1 << 20):
                checker.Parse(chunk, False)
        checker.Parse(b"", True)
    except _Declared:
        raise FormatError("xml-declarations") from None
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


def read_text(path: Path, limits: Limits) -> str:
    return decode_text(read_bytes_parsed(path, limits))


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
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    encoding = _bomless_utf16(data)
    if encoding:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


# ------------------------------------------------------------------------------------------------------------ render
def render(extraction: Extraction) -> str:
    """One text package. Every surface sits under its address; unreadable parts are listed at the end."""
    lines = [f"=== file ({extraction.format}) ==="]
    for surface in extraction.surfaces:
        lines.append(f"[{surface.address}]" + ("" if surface.kind == "body" else f" ({surface.kind})"))
        lines.append(surface.text)
    if extraction.unreadable:
        lines.append("=== parts not read (the file is held) ===")
        lines.extend(f"- {item.address}: {item.reason}" for item in extraction.unreadable)
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------- parts no adapter reads
# Parts that hold no free text by their schema (formatting, themes, fonts, calculation order, view state), or a
# rendering of text read elsewhere. Everything else in a package that the format's adapter does not read itself is read
# here as plain text, so no part is silently skipped: a pivot cache (a full copy of the source rows, even after the
# source sheet is deleted), chart caches, external-link caches, Word document variables, custom XML (often bound to
# content controls), slide layouts, data connections.
STRUCTURAL_PARTS = re.compile(
    r"(^|/)(\[Content_Types\]\.xml|styles\.xml|stylesWithEffects\.xml|fontTable\.xml|webSettings\.xml|"
    r"calcChain\.xml|presProps\.xml|viewProps\.xml|tableStyles\.xml|manifest\.(xml|rdf)|mimetype)$"
    r"|(^|/)theme/[^/]*$|(^|/)fonts/[^/]*\.(odttf|ttf|otf|fntdata)$|^Configurations2/"
    r"|^(docProps/thumbnail\.[a-z]+|Thumbnails/thumbnail\.png)$",
    re.IGNORECASE,
)
_RELS = re.compile(r"(^|/)_rels/[^/]*\.rels$")
_XMLISH = re.compile(r"\.(xml|vml|rels)$", re.IGNORECASE)
_NOT_TEXT_ATTR = re.compile(
    r"^(rId\d+|\{?[0-9A-Fa-f-]{32,38}\}?|[-+]?[\d.,%]+|true|false|https?://schemas\..*|urn:.*|[A-Z]{1,3}\d+(:[A-Z]{1,3}\d+)?)$")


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
        for value in element.attrib.values():
            value = value.strip()
            if len(value) > 1 and re.search(r"[^\W\d_]", value) and not _NOT_TEXT_ATTR.match(value):
                keep(value)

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
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", decode_text(data))).strip()
    lines = []
    for element in root.iter():
        for value in element.attrib.values():
            value = value.strip()
            if len(value) > 1 and re.search(r"[^\W\d_]", value) and not _NOT_TEXT_ATTR.match(value):
                lines.append(value)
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
                    result.add(f"{name} external link", rel.get("Target"), "metadata")
            continue
        if name in done or held.search(name) or STRUCTURAL_PARTS.search(name):
            continue
        if _XMLISH.search(name):
            result.add(f"part {name}", _part_text_stream(archive, name, getattr(archive, "limits", DEFAULT_LIMITS)),
                       "other")
        else:
            result.hold(name, "unknown-part")
