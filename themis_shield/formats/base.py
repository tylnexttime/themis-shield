"""Shared types, limits, safe zip and XML reading, format detection and rendering for the file adapters."""

from __future__ import annotations

import re
import zipfile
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
    max_member_bytes: int = 256 * 1024 * 1024          # uncompressed, one member
    max_ratio: int = 200                                # uncompressed / compressed, members over 1 MB
    max_surfaces: int = 2_000_000
    max_text_chars: int = 200 * 1024 * 1024
    max_cells: int = 5_000_000


DEFAULT_LIMITS = Limits()


@dataclass
class Surface:
    address: str      # where the text lives: 'sheet "Staff"!row 7', 'slide 3 notes', 'document properties: creator'
    text: str
    kind: str = "body"  # body | name | metadata | comment | revision | header | footer | note | hidden | formula
    #                     | schema | alt-text | copy | query


@dataclass
class Unreadable:
    address: str
    reason: str       # fixed code: image, embedded-object, macro, data-model, encrypted, over-limit, residue, ...


@dataclass
class Extraction:
    format: str
    surfaces: list[Surface] = field(default_factory=list)
    unreadable: list[Unreadable] = field(default_factory=list)

    def add(self, address: str, text, kind: str = "body") -> None:
        if text is None:
            return
        text = str(text)
        if text.strip():
            self.surfaces.append(Surface(address, text, kind))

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
def open_zip(path: Path, limits: Limits) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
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
    return archive


_DECL = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def parse_xml(data: bytes) -> ET.Element:
    """Parse untrusted XML. Any DOCTYPE or ENTITY declaration is refused, so no entity can expand or resolve."""
    if _DECL.search(data):
        raise FormatError("xml-declarations")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise FormatError("bad-xml") from None


def zip_xml(archive: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        return parse_xml(archive.read(name))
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
                if "mimetype" not in names or archive.read("mimetype").strip() != _ODF_MIME[kind]:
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


def read_text(path: Path, limits: Limits) -> str:
    data = path.read_bytes()
    return decode_text(data)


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
