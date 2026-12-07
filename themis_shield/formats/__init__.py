"""File adapters: turn a file into addressed text surfaces the gate can check (docs/FORMATS.md).

    extract(path) -> Extraction        surfaces (address, text, kind) + unreadable parts (address, reason)
    render(extraction) -> str          one text package, every surface under its address header

Standard library only. Untrusted input: size, zip and XML limits; SQLite opened read-only and immutable; nothing is
executed. A part that cannot be read is reported, never treated as empty: the caller must hold a file that has any.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .base import (
    FormatError, Extraction, Limits, Picture, Surface, Unreadable, DEFAULT_LIMITS, detect_format, render,
    render_package, clean_text,
)

__all__ = ["FormatError", "Extraction", "Limits", "Picture", "Surface", "Unreadable", "DEFAULT_LIMITS",
           "detect_format", "extract", "render", "render_package", "SUPPORTED"]


def _adapters():
    from . import delimited, ocr, office, opendocument, powerbi, sqlite_db, structured, text
    return {
        "text": text.extract, "csv": delimited.extract, "tsv": delimited.extract,
        "json": structured.extract_json, "jsonl": structured.extract_jsonl, "xml": structured.extract_xml,
        "docx": office.extract_docx, "xlsx": office.extract_xlsx, "pptx": office.extract_pptx,
        "odt": opendocument.extract, "ods": opendocument.extract, "odp": opendocument.extract,
        "sqlite": sqlite_db.extract, "pbix": powerbi.extract, "pbit": powerbi.extract,
        "pdf": ocr.extract_pdf, "image": ocr.extract_image,
    }


SUPPORTED = ("text", "csv", "tsv", "json", "jsonl", "xml", "docx", "xlsx", "pptx", "odt", "ods", "odp", "sqlite",
             "pbix", "pbit", "pdf", "image")
_ZIP_WITH_PICTURES = ("docx", "xlsx", "pptx", "odt", "ods", "odp", "pbix", "pbit")


def extract(path, limits: Limits = DEFAULT_LIMITS) -> Extraction:
    """Extract one file. Raises FormatError (with a fixed reason) when the file cannot be read at all."""
    path = Path(path)
    if not path.is_file():
        raise FormatError("not-a-file")
    size = path.stat().st_size
    if size > limits.max_file_bytes:
        raise FormatError("file-too-large")
    import time
    from .base import ACTIVE_DEADLINE, ACTIVE_LIMITS
    token = ACTIVE_LIMITS.set(limits)
    clock = ACTIVE_DEADLINE.set(time.monotonic() + limits.max_seconds)
    try:
        kind = detect_format(path)
        extraction = _adapters()[kind](path, limits)
        if kind in _ZIP_WITH_PICTURES and any(u.reason == "image" for u in extraction.unreadable):
            from .base import open_zip
            from .ocr import ocr_embedded_images
            with open_zip(path, limits) as archive:       # stage zero: text inside pictures is checked too
                ocr_embedded_images(archive, extraction, limits)
    except FormatError:
        raise
    except Exception:
        # A hostile or broken file must not crash the caller (one bad file would stop a whole vetting run), and
        # must not pass either: whatever an adapter did not expect is a refusal with a fixed reason. Examples: a zip
        # member whose real size differs from its header (CRC error), a corrupt database page, a recursion limit.
        raise FormatError("adapter-error") from None
    finally:
        ACTIVE_LIMITS.reset(token)
        ACTIVE_DEADLINE.reset(clock)
    extraction.surfaces.insert(0, Surface("file name", clean_text(path.name), "name"))   # R5-02
    extraction.check(limits)
    return extraction
