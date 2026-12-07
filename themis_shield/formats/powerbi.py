"""Power BI: .pbix (report with data) and .pbit (template, schema without data). Project folders (.pbip, TMDL) are
plain text and read by the text adapter.

Read: the report layout (page names, visual titles, text boxes, filters with their literal values: a filter on
"Employee = Jane Doe" is personal data in the report itself), the Power Query (M) code from DataMashup (it can hold
file paths with user names, server names, sometimes literal values), the model schema (.pbit: table, column and
measure names, DAX expressions), metadata, settings, diagram layout, connections.
Held as unreadable: the compressed data model (DataModel: the imported rows themselves, in a binary format this
adapter does not read), static resources (images, custom visuals), anything else binary.
"""

from __future__ import annotations

import io
import json
import struct
import zipfile
from pathlib import Path

from .base import Extraction, FormatError, Limits, decode_text, open_zip
from .structured import walk_json

_JSON_PARTS = {"Report/Layout": "report layout", "DataModelSchema": "model schema", "Metadata": "metadata",
               "Settings": "settings", "DiagramLayout": "diagram layout", "Connections": "connections",
               "Report/LinguisticSchema": "linguistic schema"}
_SKIP = {"[Content_Types].xml", "Version", "SecurityBindings"}


def _json_part(archive: zipfile.ZipFile, name: str):
    text = decode_text(archive.read_parsed(name)).strip()
    try:
        return json.loads(text)
    except ValueError:
        return text


def extract(path: Path, limits: Limits) -> Extraction:
    kind = path.suffix.lower().lstrip(".")
    result = Extraction(kind)
    with open_zip(path, limits) as archive:
        for name in archive.namelist():
            if name.endswith("/") or name in _SKIP:
                continue
            if name in _JSON_PARTS:
                data = _json_part(archive, name)
                if isinstance(data, (dict, list)):
                    walk_json(result, data, _JSON_PARTS[name], "body" if name == "Report/Layout" else "schema")
                else:
                    result.add(_JSON_PARTS[name], data, "schema")
            elif name == "DataMashup":
                _mashup(archive.read(name), result, limits)
            elif name == "DataModel":
                result.hold("DataModel (the imported data)", "data-model")
            elif name.startswith("Report/StaticResources/") or name.startswith("CustomVisuals/"):
                result.hold(name, "image" if name.lower().endswith(
                    (".png", ".jpg", ".jpeg", ".gif", ".svg", ".bmp")) else "embedded-object")
            else:
                result.hold(name, "unknown-part")
    return result


def _mashup(blob: bytes, result: Extraction, limits: Limits) -> None:
    """DataMashup: 4-byte version, 4-byte little-endian length, then a zip holding Formulas/Section1.m."""
    try:
        version, size = struct.unpack_from("<II", blob, 0)
        inner = blob[8:8 + size]
        if size > limits.max_member_bytes or len(inner) != size:
            raise ValueError
        with open_zip(io.BytesIO(inner), limits) as package:   # the same count, size and ratio checks as the outer zip
            for info in package.infolist():
                if info.filename.endswith("/"):
                    continue
                if not info.filename.endswith(".m"):          # Config/Package.xml and anything else (R2-24)
                    if info.filename.lower().endswith(".xml"):
                        from .base import _part_text
                        result.add(f"Power Query package {info.filename}",
                                   _part_text(package.read_parsed(info.filename)), "query")
                    elif info.file_size:
                        result.hold(f"Power Query package {info.filename}", "unknown-part")
                    continue
                if info.filename.endswith(".m"):
                    result.add(f"Power Query {info.filename}", decode_text(package.read_parsed(info.filename)),
                               "query")
        rest = blob[8 + size:]
        if rest.strip(b"\x00"):
            result.hold("DataMashup permissions and metadata", "binary-metadata")
    except (struct.error, ValueError, zipfile.BadZipFile, FormatError):
        result.hold("DataMashup", "unreadable-query-package")
