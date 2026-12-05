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
    FormatError, Extraction, Limits, Surface, Unreadable, DEFAULT_LIMITS, detect_format, render,
)

__all__ = ["FormatError", "Extraction", "Limits", "Surface", "Unreadable", "DEFAULT_LIMITS", "detect_format",
           "extract", "render", "SUPPORTED"]


def _adapters():
    from . import delimited, office, opendocument, powerbi, sqlite_db, structured, text
    return {
        "text": text.extract, "csv": delimited.extract, "tsv": delimited.extract,
        "json": structured.extract_json, "jsonl": structured.extract_jsonl, "xml": structured.extract_xml,
        "docx": office.extract_docx, "xlsx": office.extract_xlsx, "pptx": office.extract_pptx,
        "odt": opendocument.extract, "ods": opendocument.extract, "odp": opendocument.extract,
        "sqlite": sqlite_db.extract, "pbix": powerbi.extract, "pbit": powerbi.extract,
    }


SUPPORTED = ("text", "csv", "tsv", "json", "jsonl", "xml", "docx", "xlsx", "pptx", "odt", "ods", "odp", "sqlite",
             "pbix", "pbit")


def extract(path, limits: Limits = DEFAULT_LIMITS) -> Extraction:
    """Extract one file. Raises FormatError (with a fixed reason) when the file cannot be read at all."""
    path = Path(path)
    if not path.is_file():
        raise FormatError("not-a-file")
    size = path.stat().st_size
    if size > limits.max_file_bytes:
        raise FormatError("file-too-large")
    kind = detect_format(path)
    extraction = _adapters()[kind](path, limits)
    extraction.surfaces.insert(0, Surface("file name", path.name, "name"))
    extraction.check(limits)
    return extraction
