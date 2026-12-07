"""OpenDocument: text (odt), spreadsheet (ods), presentation (odp). Google Docs, Sheets and Slides export to these.

content.xml (paragraphs, headings, table cells, frames, annotations with their authors, speaker notes),
styles.xml (headers and footers), meta.xml (creator, initial creator, title, subject, keywords, user-defined fields).
Pictures and embedded objects are reported unreadable.
"""

from __future__ import annotations

import re
from pathlib import Path

from .base import Extraction, Limits, open_zip, read_other_parts, sweep_read_parts, zip_xml

TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
PRES = "{urn:oasis:names:tc:opendocument:xmlns:presentation:1.0}"
META = "{urn:oasis:names:tc:opendocument:xmlns:meta:1.0}"
DC = "{http://purl.org/dc/elements/1.1/}"
SVG = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"


def _text(element) -> str:
    """A paragraph's text with its line breaks, tabs and spaces (glued, "Mara Lindahl<line-break/>0412..." hid the
    number from every pattern: R2-08). An annotation inside it is left out: it is read as its own comment."""
    out: list[str] = []

    def walk(node) -> None:
        if node.text:
            out.append(node.text)
        for child in node:
            tag = child.tag if isinstance(child.tag, str) else ""
            if tag == TEXT + "line-break":
                out.append("\n")
            elif tag == TEXT + "tab":
                out.append("\t")
            elif tag == TEXT + "s":
                try:
                    out.append(" " * max(1, min(int(child.get(TEXT + "c", "1")), 100)))
                except ValueError:
                    out.append(" ")
            elif tag not in (OFFICE + "annotation", OFFICE + "annotation-end"):
                walk(child)
            if child.tail:
                out.append(child.tail)

    walk(element)
    return "".join(out)


def _walk(result: Extraction, root, where: str) -> None:
    parents = {child: parent for parent in root.iter() for child in parent}
    counter = 0
    for node in root.iter():
        if node.tag in (TEXT + "p", TEXT + "h"):
            owner, kind, ctx = parents.get(node), "body", []
            while owner is not None:
                if owner.tag == OFFICE + "annotation":
                    kind = "comment"
                    break                # its own paragraph: no longer part of the one around the annotation
                elif owner.tag == PRES + "notes":
                    kind = "note"
                elif owner.tag == TABLE + "table":
                    ctx.append(f'table "{owner.get(TABLE + "name", "?")}"')
                elif owner.tag == DRAW + "page":
                    ctx.append(f'page "{owner.get(DRAW + "name", "?")}"')
                elif owner.tag in (TEXT + "p", TEXT + "h"):
                    kind = "skip"        # nested paragraph text is part of its parent's itertext
                owner = parents.get(owner)
            if kind == "skip":
                continue
            counter += 1
            result.add(f"{where} {' '.join(reversed(ctx))} paragraph {counter}".replace("  ", " "), _text(node), kind)
        elif node.tag == OFFICE + "annotation":
            for creator in node.iter(DC + "creator"):
                result.add(f"{where} annotation author", creator.text, "metadata")
        elif node.tag == OFFICE + "change-info":     # tracked changes: who made them
            for creator in node.iter(DC + "creator"):
                result.add(f"{where} tracked change author", creator.text, "metadata")
        elif node.tag in (SVG + "title", SVG + "desc"):
            result.add(f"{where} drawing alt text", _text(node), "alt-text")
        elif node.tag == TABLE + "table" and node.get(TABLE + "name"):
            result.add(f"{where} sheet name", node.get(TABLE + "name"), "schema")


def extract(path: Path, limits: Limits) -> Extraction:
    kind = path.suffix.lower().lstrip(".")
    result = Extraction(kind)
    with open_zip(path, limits) as archive:
        for part, where in (("content.xml", "content"), ("styles.xml", "headers and footers")):
            root = zip_xml(archive, part)
            if root is not None:
                _walk(result, root, where)
        meta = zip_xml(archive, "meta.xml")
        if meta is not None:
            for node in meta.iter():
                tag = node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""
                if tag in ("creator", "initial-creator", "title", "subject", "description", "keyword"):
                    result.add(f"document properties: {tag}", node.text, "metadata")
                elif tag == "user-defined":
                    result.add(f"custom property: {node.get(META + 'name')}", node.text, "metadata")
        sweep_read_parts(archive, result, frozenset(), frozenset({TEXT + "p", TEXT + "h"}))
        for name in archive.namelist():
            if _HELD.match(name) and not name.endswith("/"):
                result.hold(name, "macro" if name.startswith("Basic/") else
                            "image" if name.startswith("Pictures/") else "embedded-object")
        read_other_parts(archive, result, archive.read_names, _HELD)
    return result


_HELD = re.compile(r"(Pictures|ObjectReplacements|Object \d+|Basic)/")
