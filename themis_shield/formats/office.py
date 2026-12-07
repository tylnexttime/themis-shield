"""Office Open XML: Word (docx), Excel (xlsx), PowerPoint (pptx). Google Docs, Sheets and Slides export to these.

Everything a person can leave personal data in is read, not only the body: comments and their authors, tracked
changes and their authors, headers, footers, footnotes, endnotes, text boxes, alt text, speaker notes, hidden sheets,
formulas, cell comments, threaded comments and their people, defined names, document properties (core, app,
custom). Media, embedded objects and macros are reported unreadable, so a file holding them is held.
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from pathlib import Path

import bisect

from .base import (Extraction, FormatError, Limits, StopStream, open_zip, read_other_parts, stream_xml,
                   sweep_read_parts, zip_xml)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CP = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"
DC = "{http://purl.org/dc/elements/1.1/}"
DCT = "{http://purl.org/dc/terms/}"
EP = "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}"
CU = "{http://schemas.openxmlformats.org/officeDocument/2006/custom-properties}"
VT = "{http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes}"
TC = "{http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
# Text the adapters read themselves; sweep_read_parts adds everything else in the parts they read.
_COVERED = frozenset({W + "t", W + "delText", W + "instrText", M + "t", A + "t", S + "t", S + "v", S + "f"})

_MEDIA = re.compile(r"(^|/)(media|embeddings|activeX|oleObject)[^/]*/|\.bin$|vbaProject", re.IGNORECASE)


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _parents(root):
    return {child: parent for parent in root.iter() for child in parent}


def _rels(archive: zipfile.ZipFile, part: str) -> dict[str, str]:
    """Relationship id -> target part name (resolved against the part's folder)."""
    folder, name = posixpath.split(part)
    root = zip_xml(archive, posixpath.join(folder, "_rels", name + ".rels"))
    out = {}
    if root is None:
        return out
    for rel in root.iter(REL + "Relationship"):
        if rel.get("TargetMode") == "External":
            continue
        target = rel.get("Target", "")
        out[rel.get("Id")] = posixpath.normpath(posixpath.join(folder, target)).lstrip("/") if not target.startswith(
            "/") else target.lstrip("/")
    return out


def properties(archive: zipfile.ZipFile, result: Extraction) -> None:
    core = zip_xml(archive, "docProps/core.xml")
    if core is not None:
        for element in core:
            if element.text and element.text.strip() and _local(element.tag) not in ("created", "modified"):
                result.add(f"document properties: {_local(element.tag)}", element.text.strip(), "metadata")
    app = zip_xml(archive, "docProps/app.xml")
    if app is not None:
        for name in ("Company", "Manager", "HyperlinkBase"):
            element = app.find(EP + name)
            if element is not None and element.text:
                result.add(f"document properties: {name}", element.text, "metadata")
    custom = zip_xml(archive, "docProps/custom.xml")
    if custom is not None:
        for prop in custom.iter(CU + "property"):
            values = [child.text for child in prop if child.text]
            if values:
                result.add(f"custom property: {prop.get('name')}", " ".join(values), "metadata")
                result.add(f"custom property name", prop.get("name", ""), "metadata")


def unreadable_parts(archive: zipfile.ZipFile, result: Extraction) -> None:
    for name in archive.namelist():
        if name.endswith("/"):
            continue
        if _MEDIA.search(name):
            reason = ("macro" if "vbaProject" in name else
                      "image" if re.search(r"\.(png|jpe?g|gif|bmp|tiff?|emf|wmf|svg|webp)$", name, re.I) else
                      "embedded-object")
            result.hold(name, reason)


def _text_of(element, parents, para_tag: str, text_tags: tuple[str, ...]) -> str:
    """Text of one paragraph, excluding text that belongs to a paragraph nested inside it (text boxes)."""
    out = []
    for node in element.iter():
        if node.tag in text_tags and node.text:
            owner = parents.get(node)
            while owner is not None and owner.tag != para_tag:
                owner = parents.get(owner)
            if owner is element:
                out.append(node.text)
        elif node.tag in (W + "tab", A + "tab"):
            out.append("\t")
        elif node.tag in (W + "br", A + "br", W + "cr"):
            out.append("\n")
        elif node.tag == W + "noBreakHyphen":
            out.append("-")
        elif node.tag == W + "sym":                 # a symbol-font character: keep the number apart from its neighbours
            try:
                out.append(chr(int(node.get(W + "char", "20"), 16)))
            except (ValueError, OverflowError):
                out.append(" ")
    return "".join(out)


# --------------------------------------------------------------------------------------------------------------- Word
def _word_part(result: Extraction, root, address: str, kind: str) -> None:
    parents = _parents(root)
    authors = set()
    for number, para in enumerate(root.iter(W + "p"), start=1):
        # Current and deleted text apart: glued together, a number changed into another reads as one long number
        # that no pattern matches (R2-08).
        text = _text_of(para, parents, W + "p", (W + "t", W + "instrText", M + "t"))
        deleted = _text_of(para, parents, W + "p", (W + "delText",))
        owner, inside = parents.get(para), []
        while owner is not None:
            if owner.tag in (W + "tc", W + "txbxContent", W + "ins", W + "del"):
                inside.append(_local(owner.tag))
            owner = parents.get(owner)
        k = "revision" if any(t in ("ins", "del") for t in inside) else kind
        where = " (table cell)" if "tc" in inside else " (text box)" if "txbxContent" in inside else ""
        result.add(f"{address} paragraph {number}{where}", text, k)
        if deleted.strip():
            result.add(f"{address} paragraph {number}{where} (deleted text)", deleted, "revision")
    for node in root.iter():
        for attr in (W + "author", W + "initials"):        # every revision kind carries them, formatting changes too
            if node.get(attr):
                authors.add(node.get(attr))
        if _local(node.tag) == "docPr":
            for attr in ("descr", "title", "name"):
                if node.get(attr) and not re.fullmatch(r"(Picture|Image|Text Box|Graphic|Chart) \d+", node.get(attr)):
                    result.add(f"{address} drawing {attr}", node.get(attr), "alt-text")
    for author in sorted(authors):
        result.add(f"{address}: comment and revision author", author, "metadata")


def extract_docx(path: Path, limits: Limits) -> Extraction:
    result = Extraction("docx")
    with open_zip(path, limits) as archive:
        names = archive.namelist()
        body = zip_xml(archive, "word/document.xml")
        if body is not None:
            _word_part(result, body, "document", "body")
        order = (("header", "header"), ("footer", "footer"), ("footnotes", "note"), ("endnotes", "note"),
                 ("comments", "comment"), ("commentsExtended", "comment"))
        for stem, kind in order:
            for name in sorted(n for n in names if re.fullmatch(rf"word/{stem}\d*\.xml", n)):
                root = zip_xml(archive, name)
                if root is not None:
                    _word_part(result, root, posixpath.basename(name)[:-4], kind)
        people = zip_xml(archive, "word/people.xml")
        if people is not None:
            for person in people.iter(W15 + "person"):
                result.add("people (comment authors)", person.get(W15 + "author"), "metadata")
        properties(archive, result)
        unreadable_parts(archive, result)
        sweep_read_parts(archive, result, _COVERED)
        read_other_parts(archive, result, archive.read_names, _MEDIA)
    return result


# -------------------------------------------------------------------------------------------------------------- Excel
def _cell_ref(ref: str) -> tuple[str, int]:
    m = re.fullmatch(r"([A-Z]+)(\d+)", ref or "")
    return (m.group(1), int(m.group(2))) if m else ("?", 0)


def extract_xlsx(path: Path, limits: Limits) -> Extraction:
    result = Extraction("xlsx")
    with open_zip(path, limits) as archive:
        workbook = zip_xml(archive, "xl/workbook.xml")
        rels = _rels(archive, "xl/workbook.xml")
        shared = _shared_strings(archive, limits)
        for dn in workbook.iter(S + "definedName"):
            result.add(f"defined name {dn.get('name')}", dn.text, "formula")
            result.add("defined name", dn.get("name"), "schema")
        counter = _CellCounter()
        used: set[int] = set()
        seen_parts: set[str] = set()
        streamed: set[str] = {"xl/sharedStrings.xml"}
        for sheet in workbook.iter(S + "sheet"):
            name, state = sheet.get("name", "?"), sheet.get("state", "visible")
            label = f'sheet "{name}"' + ("" if state == "visible" else f" ({state})")
            result.add(f"{label} name", name, "hidden" if state != "visible" else "schema")
            part = rels.get(sheet.get(R + "id"))
            if part in seen_parts:          # a sheet part listed many times is read once (R2-04)
                result.hold(label, "duplicate-part-reference")
                continue
            seen_parts.add(part)
            if not part or part not in archive.namelist():
                result.hold(label, "sheet-missing")
                continue
            streamed.add(part)
            _stream_sheet(archive, part, label, state, shared, used, counter, result, limits)
            for rid, target in _rels(archive, part).items():
                if "comments" in target and target in archive.namelist():
                    _xlsx_comments(archive, target, label, result)
        for name in archive.namelist():
            if name.startswith("xl/threadedComments/"):
                root = zip_xml(archive, name)
                for tc in root.iter(TC + "threadedComment") if root is not None else ():
                    text = "".join(t.text or "" for t in tc.iter(TC + "text"))
                    result.add(f"threaded comment {tc.get('ref')}", text, "comment")
            elif name.startswith("xl/persons/"):
                root = zip_xml(archive, name)
                for person in root.iter() if root is not None else ():
                    if person.get("displayName"):
                        result.add("people (comment authors)", person.get("displayName"), "metadata")
        for index, text in enumerate(shared):       # strings no cell uses still hold what was once typed (R2-11)
            if index not in used and text.strip():
                result.add(f"shared string {index} (no cell uses it)", text, "copy")
        properties(archive, result)
        unreadable_parts(archive, result)
        # Streamed parts are swept while they stream (_stream_sheet); never parsed whole a second time.
        sweep_read_parts(archive, result, _COVERED, skip=frozenset(streamed))
        read_other_parts(archive, result, archive.read_names, _MEDIA)
    return result


class _CellCounter:
    cells = 0


def _shared_strings(archive, limits: Limits) -> list[str]:
    """The shared string table, streamed (it can be most of a large workbook); its total is bounded like text."""
    shared: list[str] = []
    if "xl/sharedStrings.xml" not in archive.namelist():
        return shared
    total = [0]

    def on_end(element, _stack):
        if element.tag == S + "si":
            text = "".join(t.text or "" for t in element.iter(S + "t"))
            shared.append(text)
            total[0] += len(text)
            if total[0] > limits.max_text_chars:
                raise FormatError("too-much-text")

    stream_xml(archive, "xl/sharedStrings.xml", lambda e, s: None, on_end, keep={S + "si"})
    return shared


def _stream_sheet(archive, part, label, state, shared, used, counter, result, limits) -> None:
    """One worksheet, streamed row by row and cell by cell (DD-44): memory depends on the largest cell, not the sheet.
    What is outside the cells (headers and footers, validation lists, filters, hyperlinks: review 2, R2-11) is swept
    as it streams, into one surface for the part, as sweep_read_parts does for parts read whole."""
    from .base import ELEMENT_ATTRS, NAME_ATTRS
    raw_hidden: list[tuple[int, int]] = []
    hidden_cols: list = [None]                       # merged lazily (cols come before the rows)
    header: dict[str, str] = {}
    row: dict = {"hidden": False, "r": None, "parts": [], "chars": 0}
    other: list[str] = []
    other_chars = [0]

    def keep_other(text: str) -> None:
        other.append(text)
        other_chars[0] += len(text)
        if other_chars[0] > limits.max_text_chars:
            raise FormatError("too-much-text")

    def on_start(element, stack):
        local = element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""
        for key, value in element.attrib.items():
            name = key.rsplit("}", 1)[-1]
            if (name in NAME_ATTRS or name in ELEMENT_ATTRS.get(local, ())) and value.strip():
                keep_other(value.strip())
        if element.tag == S + "row":
            row.update(hidden=element.get("hidden") in ("1", "true"), r=element.get("r"), parts=[], chars=0)
        elif element.tag == S + "col" and element.get("hidden") in ("1", "true"):
            raw_hidden.append((_int(element.get("min")), _int(element.get("max"))))
            hidden_cols[0] = None

    def on_end(element, stack):
        if element.tag != S + "c" and not any(e.tag == S + "c" for e in stack) and element.tag not in _COVERED:
            if element.text and element.text.strip():
                keep_other(element.text.strip())
        if element.tag == S + "c":
            counter.cells += 1
            if counter.cells > limits.max_cells:
                if row["parts"]:
                    _emit(row)
                result.hold(f"{label} from row {row['r']}", "over-limit")
                raise StopStream
            col, number = _cell_ref(element.get("r"))
            value = _cell_value(element, shared, used)
            formula = element.find(S + "f")
            if formula is not None and formula.text:
                result.add(f"{label}!{element.get('r')} formula", formula.text, "formula")
            if value is None or not value.strip():
                return
            if number == 1:
                header[col] = value
            if hidden_cols[0] is None:
                hidden_cols[0] = _merge_ranges(raw_hidden)
            hidden = row["hidden"] or _in_ranges(_col_index(col), hidden_cols[0])
            text = f"{element.get('r')} {header.get(col, col)}: {value}" + (" (hidden)" if hidden else "")
            row["parts"].append(text)
            row["chars"] += len(text)
            if row["chars"] > limits.max_text_chars:        # one row cannot grow past the text bound either
                raise FormatError("too-much-text")
        elif element.tag == S + "row":
            _emit(row)

    def _emit(current):
        if current["parts"]:
            result.add(f"{label}!row {current['r']}", " | ".join(current["parts"]),
                       "hidden" if state != "visible" or current["hidden"] else "body")
            current["parts"] = []

    try:
        stream_xml(archive, part, on_start, on_end, keep={S + "c"})
    finally:
        if other:
            result.add(f"part {part} (text and names not read above)", "\n".join(other), "other")


def _merge_ranges(ranges) -> tuple[list[int], list[int]]:
    """Sorted, merged (low, high) ranges as two lists, for a bisect per cell (R2-17: a scan per cell was quadratic)."""
    merged: list[list[int]] = []
    for low, high in sorted(r for r in ranges if r[0] <= r[1]):
        if merged and low <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    return [m[0] for m in merged], [m[1] for m in merged]


def _in_ranges(index: int, ranges: tuple[list[int], list[int]]) -> bool:
    lows, highs = ranges
    at = bisect.bisect_right(lows, index) - 1
    return at >= 0 and index <= highs[at]


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _col_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def _cell_value(c, shared: list[str], used: set[int] | None = None) -> str | None:
    kind = c.get("t")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter(S + "t"))
    v = c.find(S + "v")
    if v is None or v.text is None:
        return None
    if kind == "s":
        try:
            index = int(v.text)
            text = shared[index]
        except (ValueError, IndexError):
            return None
        if used is not None:
            used.add(index)
        return text
    if kind == "b":
        return None
    return v.text


def _xlsx_comments(archive, part, label, result):
    root = zip_xml(archive, part)
    if root is None:
        return
    authors = [a.text for a in root.iter(S + "author") if a.text]
    for author in authors:
        result.add(f"{label} comment author", author, "metadata")
    for comment in root.iter(S + "comment"):
        text = "".join(t.text or "" for t in comment.iter(S + "t"))
        result.add(f"{label}!{comment.get('ref')} comment", text, "comment")


# --------------------------------------------------------------------------------------------------------- PowerPoint
def _slide_text(result: Extraction, root, address: str, kind: str) -> None:
    parents = _parents(root)
    for number, para in enumerate(root.iter(A + "p"), start=1):
        result.add(f"{address} paragraph {number}", _text_of(para, parents, A + "p", (A + "t",)), kind)
    for node in root.iter():
        if _local(node.tag) == "cNvPr":
            for attr in ("descr", "title"):
                if node.get(attr):
                    result.add(f"{address} shape {attr}", node.get(attr), "alt-text")


def extract_pptx(path: Path, limits: Limits) -> Extraction:
    result = Extraction("pptx")
    with open_zip(path, limits) as archive:
        presentation = zip_xml(archive, "ppt/presentation.xml")
        rels = _rels(archive, "ppt/presentation.xml")
        authors = zip_xml(archive, "ppt/commentAuthors.xml")
        names = {}
        if authors is not None:
            for author in authors.iter(P + "cmAuthor"):
                names[author.get("id")] = author.get("name")
                result.add("comment author", author.get("name"), "metadata")
                result.add("comment author initials", author.get("initials"), "metadata")
        modern = zip_xml(archive, "ppt/authors.xml")           # Microsoft 365 comment authors
        for author in modern.iter() if modern is not None else ():
            if author.get("name"):
                names[author.get("id")] = author.get("name")
                result.add("comment author", author.get("name"), "metadata")
        slides = [rels.get(s.get(R + "id")) for s in presentation.iter(P + "sldId")]
        seen_parts: set[str] = set()
        for number, part in enumerate(slides, start=1):
            if part in seen_parts:          # one slide part listed many times is parsed once (R2-04)
                result.hold(f"slide {number}", "duplicate-part-reference")
                continue
            seen_parts.add(part)
            root = zip_xml(archive, part) if part else None
            if root is None:
                result.hold(f"slide {number}", "slide-missing")
                continue
            hidden = root.get("show") == "0"
            _slide_text(result, root, f"slide {number}" + (" (hidden)" if hidden else ""),
                        "hidden" if hidden else "body")
            for target in _rels(archive, part).values():
                if "notesSlide" in target:
                    notes = zip_xml(archive, target)
                    if notes is not None:
                        _slide_text(result, notes, f"slide {number} speaker notes", "note")
                elif "/comments/" in target or "comment" in posixpath.basename(target).lower():
                    comments = zip_xml(archive, target)
                    for cm in comments.iter() if comments is not None else ():
                        if _local(cm.tag) == "cm":
                            # Legacy comments keep their text in p:text; Microsoft 365 ("modern") comments and their
                            # replies in a:t under a text body (R2-10).
                            text = " ".join((t.text or "").strip() for t in cm.iter()
                                            if (_local(t.tag) == "text" or t.tag == A + "t") and t.text)
                            result.add(f"slide {number} comment", text, "comment")
                            if cm.get("authorId") in names:
                                result.add(f"slide {number} comment author", names[cm.get("authorId")], "metadata")
        properties(archive, result)
        unreadable_parts(archive, result)
        sweep_read_parts(archive, result, _COVERED)
        read_other_parts(archive, result, archive.read_names, _MEDIA)
    return result
