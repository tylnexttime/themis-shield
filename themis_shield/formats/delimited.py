"""CSV and TSV: one surface per row, every cell under its column name (the column-aware detectors use the names).

The header row is itself a surface (column names can be personal: 'Jane's notes'). A row with more cells than the
header keeps them as 'column N'. Rows are rendered as 'name: value' pairs separated by ' | '.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from .base import Extraction, Limits, check_deadline, read_text

csv.field_size_limit(16 * 1024 * 1024)


def extract(path: Path, limits: Limits) -> Extraction:
    kind = "tsv" if path.suffix.lower() == ".tsv" else "csv"
    result = Extraction(kind)
    text = read_text(path, limits, result)
    delimiter = "\t" if kind == "tsv" else _sniff(text)
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header = None
    for number, row in enumerate(rows, start=1):
        check_deadline()
        if header is None:
            header = [cell.strip() or f"column {i + 1}" for i, cell in enumerate(row)]
            result.add("header row", " | ".join(row), "schema")
            continue
        cells = []
        for i, cell in enumerate(row):
            if cell.strip():
                name = header[i] if i < len(header) else f"column {i + 1}"
                cells.append(f"{name}: {cell}")
        if cells:
            result.add(f"row {number}", " | ".join(cells))
    return result


def _sniff(text: str) -> str:
    sample = text[:16384]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;|\t").delimiter
    except csv.Error:
        return ","
