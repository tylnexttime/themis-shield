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
from urllib.parse import unquote

import bisect
from datetime import date, timedelta
from decimal import Decimal

from .base import (STRUCTURAL_PARTS, Extraction, FormatError, Limits, StopStream, member_sha256, open_zip, parse_xml,
                   read_other_parts, stream_xml, sweep_read_parts, zip_xml)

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
_IMAGE_NAME = re.compile(r"\.(png|jpe?g|gif|bmp|tiff?|emf|wmf|svg|webp)$", re.IGNORECASE)
V = "{urn:schemas-microsoft-com:vml}"
_RELS_NAME = re.compile(r"(^|/)_rels/[^/]*\.rels$")
_XML_NAME = re.compile(r"\.(xml|vml)$", re.IGNORECASE)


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
            reason = "macro" if "vbaProject" in name else "image" if _IMAGE_NAME.search(name) else "embedded-object"
            result.hold(name, reason)


# ---------------------------------------------------------------------------------- alt text goes with its picture
# DEV-DEBT DD-63: a picture's alt text (descr, title, a VML alt) is tagged with the picture's sha256, so it is held
# or released with the picture in every picture mode. A drawing is linked to its picture through the part's
# relationships (a:blip r:embed, v:imagedata r:id) to a media part held as "image": that part becomes the picture
# unit, with the sha256 of its bytes (ocr_embedded_images). A drawing with no picture (a shape, a chart) keeps its
# alt text untagged, as before; one that shows several (a group, an SVG and its raster: DD-64) is tagged with all of
# them and follows the most restrictive decision among them.
#
# Review 5: a relationship Target is matched to its zip member exactly, else percent-decoded, with backslashes read as
# slashes, or ignoring case (R5-04). Fail-closed fallback (R5-03, R5-04, R5-16): text carried by an element or part
# that references a picture which cannot be resolved (a relationship id with no relationship, or a Target that names
# no member) follows the strictest decision among ALL the file's picture units, never untagged. A reference that
# resolves to another part (a chart, a diagram) or is external is no picture of this file: no tag, as before.
class _Pictures:
    """The media parts drawings show, by relationship id; sha256 computed once per part."""

    def __init__(self, archive: zipfile.ZipFile):
        self.archive = archive
        self._relations: dict[str, dict[str, tuple[str, bool]]] = {}
        self._sha: dict[str, str] = {}
        self._lower: dict[str, str] | None = None
        self._all: tuple[str, ...] | None = None

    def relations(self, part: str) -> dict[str, tuple[str, bool]]:
        """Relationship id -> (its Target as written, whether it is external)."""
        if part not in self._relations:
            folder, name = posixpath.split(part)
            root = zip_xml(self.archive, posixpath.join(folder, "_rels", name + ".rels"))
            out = {}
            for rel in root.iter(REL + "Relationship") if root is not None else ():
                out[rel.get("Id")] = (rel.get("Target", ""), rel.get("TargetMode") == "External")
            self._relations[part] = out
        return self._relations[part]

    def member(self, part: str, target: str) -> str | None:
        """The zip member a Target names: exactly, else percent-decoded and with backslashes as slashes, else ignoring
        case (R5-04). None when it names none."""
        if not target or not target.strip():
            return None
        folder = posixpath.split(part)[0]
        names = self.archive.NameToInfo
        candidates = []
        for raw in dict.fromkeys((target, unquote(target))):
            for form in dict.fromkeys((raw, raw.replace("\\", "/"))):
                joined = form.lstrip("/") if form.startswith("/") else posixpath.join(folder, form)
                candidates.append(posixpath.normpath(joined).lstrip("/"))
        for candidate in candidates:
            if candidate in names:
                return candidate
        if self._lower is None:
            self._lower = {}
            for name in names:
                self._lower.setdefault(name.lower(), name)
        for candidate in candidates:
            if candidate.lower() in self._lower:
                return self._lower[candidate.lower()]
        return None

    def is_picture(self, target: str) -> bool:
        return (bool(_MEDIA.search(target)) and "vbaProject" not in target and bool(_IMAGE_NAME.search(target))
                and target in self.archive.NameToInfo)

    def _sha_of(self, name: str) -> str:
        if name not in self._sha:
            self._sha[name] = member_sha256(self.archive, name)
        return self._sha[name]

    def resolve(self, part: str, rid: str | None) -> tuple[str, str | None]:
        """("picture", its sha256), or ("other" | "external" | "unresolved" | "none", None)."""
        if not rid or not rid.strip():
            return "none", None
        relation = self.relations(part).get(rid)
        if relation is None:
            return "unresolved", None
        target, external = relation
        if external:
            return "external", None
        name = self.member(part, target)
        if name is None:
            return "unresolved", None
        if not self.is_picture(name):
            return "other", None
        return "picture", self._sha_of(name)

    def sha256(self, part: str, rid: str | None) -> str | None:
        state, sha = self.resolve(part, rid)
        return sha if state == "picture" else None

    def shows_picture(self, part: str) -> bool:
        return any(self.resolve(part, rid)[0] == "picture" for rid in self.relations(part))

    def all_shas(self) -> tuple[str, ...]:
        """sha256 of every picture unit of the file (each media picture part), sorted."""
        if self._all is None:
            self._all = tuple(sorted({self._sha_of(name) for name in self.archive.namelist()
                                      if not name.endswith("/") and self.is_picture(name)}))
        return self._all

    def fallback(self):
        """The tag for text whose picture cannot be resolved: every picture unit of the file (the strictest decision
        among them), or None when the file has none."""
        shas = self.all_shas()
        return None if not shas else shas[0] if len(shas) == 1 else shas


_ALT_ATTRS = ("descr", "title", "name")
O_RELID = "{urn:schemas-microsoft-com:office:office}relid"     # VML's own relationship reference (o:relid)


def _references(element):
    """The relationship ids an element carries (r:embed, r:id, r:link, r:pict, VML o:relid ...)."""
    for key, value in element.attrib.items():
        if key.startswith(R) or key == O_RELID:
            yield value


def _alt_links(pictures: _Pictures, part: str, root) -> dict:
    """Alt-text carrying element -> (its alt attribute keys, the sha256 of the one picture it describes)."""
    parents = _parents(root)
    links = {}
    for node in root.iter():
        local = _local(node.tag)
        if local == "docPr":                                    # wp:docPr: its drawing is wp:inline / wp:anchor
            owner = parents.get(node)
        elif local == "cNvPr":                                  # pic:/p:/xdr:cNvPr under nv*Pr, under the shape
            owner = parents.get(parents.get(node)) if parents.get(node) is not None else None
        elif node.tag == V + "shape":                           # legacy VML picture: v:shape alt, v:imagedata
            owner = node
        elif node.tag == V + "imagedata":
            owner = parents.get(node)
        else:
            continue
        if owner is None:
            continue
        # Every picture the drawing shows: any relationship reference (r:embed, r:id) below it that resolves to a
        # picture part: a:blip, its SVG alternate (asvg:svgBlip r:embed in the blip's extension list), v:imagedata,
        # v:fill, and each picture of a group. External pictures (r:link) resolve to no part (_rels skips them).
        shas, unresolved = set(), False
        for element in owner.iter():
            for value in _references(element):
                state, sha = pictures.resolve(part, value)
                if state == "picture":
                    shas.add(sha)
                elif state == "unresolved":
                    unresolved = True
        if unresolved:                       # R5-04 fallback: every picture of the file (none: nothing to follow)
            shas.update(pictures.all_shas())
        if not shas:
            continue
        # One picture: its sha256. Several (a group, or an SVG with its raster): all of them, sorted; the alt text
        # follows the most restrictive decision among them (DD-64).
        tag = next(iter(shas)) if len(shas) == 1 else tuple(sorted(shas))
        keys = tuple(key for key in node.attrib if _local(key) in _ALT_ATTRS + ("alt",))
        if keys:
            links[node] = (keys, tag)
        # R5-16: the picture's hyperlink tooltip (a:hlinkClick / a:hlinkHover under the docPr or cNvPr) describes it
        # too.
        for child in node.iter():
            if child is not node and child not in links:
                tips = tuple(key for key in child.attrib if _local(key) == "tooltip")
                if tips:
                    links[child] = (tips, tag)
    return links


def _add_linked(result: Extraction, links: dict, address: str, label: str, keep=lambda value: True) -> None:
    seen = set()
    for node, (keys, sha) in links.items():
        for key in keys:
            value = node.get(key)
            if value and value.strip() and keep(value) and (sha, value) not in seen:
                seen.add((sha, value))
                result.add(f"{address} {label} {_local(key)}", value, "alt-text", sha)


def _sweep_exclude(pictures: _Pictures):
    """For sweep_read_parts: the alt attributes the adapter tagged are not swept again untagged."""
    return lambda part, root: {node: frozenset(_local(k) for k in keys)
                               for node, (keys, _) in _alt_links(pictures, part, root).items()}


def _generic_text(root, skip: dict) -> str:
    """What read_other_parts would take from a part (element text, tails, attribute values that can carry text),
    less the alt attributes tagged with their picture."""
    from .base import _attr_text
    lines = []
    for element in root.iter():
        dropped = skip.get(element, ())
        for key, value in element.attrib.items():
            if _local(key) not in dropped and _attr_text(key, value):
                lines.append(value.strip())
        for text in (element.text, element.tail):
            if text and text.strip():
                lines.append(text.strip())
    return "\n".join(lines)


def linked_other_parts(archive: zipfile.ZipFile, result: Extraction, pictures: _Pictures) -> None:
    """Parts no adapter reads that show a picture (an Excel drawing, a slide layout or master, a VML drawing): read
    here, before read_other_parts, so their alt text is tagged with its picture. Such a part is never left to the
    untagged generic reader (R5-05): one too large to parse is held ("picture-part-too-large"), one that is not
    well-formed XML (a legacy VML drawing) is read as text between the tags, tagged with every picture of the file.
    A part that also references a picture which does not resolve is read here too (R5-04 fallback). A part refused
    for another reason (declarations, too deep) is left to read_other_parts, which refuses the file as before."""
    limits = getattr(archive, "limits", None)
    for name in sorted(archive.namelist()):
        if (name.endswith("/") or name in getattr(archive, "read_names", ()) or _RELS_NAME.search(name)
                or STRUCTURAL_PARTS.search(name) or _MEDIA.search(name) or not _XML_NAME.search(name)):
            continue
        states = {pictures.resolve(name, rid)[0] for rid in pictures.relations(name)}
        if "picture" not in states and not ("unresolved" in states and pictures.all_shas()):
            continue
        info = archive.getinfo(name)
        if limits is not None and info.file_size > limits.max_parsed_bytes:
            result.hold(f"part {name}", "picture-part-too-large")
            archive.read_names.add(name)
            continue
        with zipfile.ZipFile.open(archive, name) as handle:
            data = handle.read()
        try:
            root = parse_xml(data)
        except FormatError as error:
            if str(error) != "bad-xml":
                continue
            from .base import _part_text
            result.add(f"part {name}", _part_text(data), "other", pictures.fallback())
            archive.read_names.add(name)
            continue
        links = _alt_links(pictures, name, root)
        if not links:
            continue
        _add_linked(result, links, f"part {name}", "drawing")
        skip = {node: frozenset(_local(k) for k in keys) for node, (keys, _) in links.items()}
        result.add(f"part {name}", _generic_text(root, skip), "other")
        archive.read_names.add(name)


_RICH_VALUES = "xl/richData/rdrichvalue.xml"
_RICH_STRUCTURES = "xl/richData/rdrichvaluestructure.xml"
_RICH_RELS = "xl/richData/richValueRel.xml"
_LOCAL_IMAGE_KEY = "_rvRel:LocalImageIdentifier"


def _parsed_member(archive: zipfile.ZipFile, name: str):
    """A member parsed without marking it read (it stays for read_other_parts); None if absent, too large or not
    well-formed."""
    limits = getattr(archive, "limits", None)
    if name not in archive.NameToInfo or (limits is not None
                                          and archive.getinfo(name).file_size > limits.max_parsed_bytes):
        return None
    with zipfile.ZipFile.open(archive, name) as handle:
        data = handle.read()
    try:
        return parse_xml(data)
    except FormatError:
        return None


def rich_value_pictures(archive: zipfile.ZipFile, result: Extraction, pictures: _Pictures) -> None:
    """R5-03: Excel 365 "Place in cell" pictures are rich values. Each value of a structure with a
    "_rvRel:LocalImageIdentifier" key names, by that index, a relationship of richValueRel.xml, and through it the
    picture; its "Text" value is the picture's alt text. Every value of such a rich value is tagged with its picture;
    one whose picture cannot be resolved (no structure, a bad index, a missing relationship) with every picture of the
    file (the fail-closed fallback). A rich value of another structure is no picture: untagged. A file with no picture
    unit is left to read_other_parts, as before. Call after sweep_read_parts (the value part is marked read here)."""
    if _RICH_VALUES not in archive.NameToInfo or _RICH_VALUES in getattr(archive, "read_names", ()):
        return
    fallback = pictures.fallback()
    if fallback is None:
        return
    limits = getattr(archive, "limits", None)
    if limits is not None and archive.getinfo(_RICH_VALUES).file_size > limits.max_parsed_bytes:
        result.hold(f"part {_RICH_VALUES}", "picture-part-too-large")
        archive.read_names.add(_RICH_VALUES)
        return
    with zipfile.ZipFile.open(archive, _RICH_VALUES) as handle:
        data = handle.read()
    try:
        root = parse_xml(data)
    except FormatError as error:
        if str(error) != "bad-xml":
            return                               # left to read_other_parts, which refuses the file as before
        from .base import _part_text
        result.add(f"part {_RICH_VALUES}", _part_text(data), "other", fallback)
        archive.read_names.add(_RICH_VALUES)
        return
    by_index: list[str | None] = []
    rels = _parsed_member(archive, _RICH_RELS)
    for element in rels if rels is not None else ():
        if _local(element.tag) == "rel":
            state, sha = pictures.resolve(_RICH_RELS, element.get(R + "id"))
            by_index.append(sha if state == "picture" else None)
    structures: list[list[str]] | None = None
    tree = _parsed_member(archive, _RICH_STRUCTURES)
    if tree is not None:
        structures = [[key.get("n", "") for key in item if _local(key.tag) == "k"]
                      for item in tree if _local(item.tag) == "s"]
    number = 0
    for element in root:
        if _local(element.tag) != "rv":
            text = _generic_text(element, {})
            if text:
                result.add(f"part {_RICH_VALUES}", text, "other")
            continue
        number += 1
        values = [item.text or "" for item in element if _local(item.tag) == "v"]
        try:
            keys = structures[int(element.get("s", ""))] if structures is not None else None
        except (ValueError, IndexError):
            keys = None
        tag = fallback
        if keys is not None and _LOCAL_IMAGE_KEY not in keys:
            tag = None                               # not a picture
        elif keys is not None:
            try:
                index = int(values[keys.index(_LOCAL_IMAGE_KEY)])
                tag = (by_index[index] if index >= 0 else None) or fallback
            except (ValueError, IndexError):
                tag = fallback
        text = _generic_text(element, {})
        if text:
            result.add(f"rich value {number}", text, "alt-text" if tag else "other", tag)
    archive.read_names.add(_RICH_VALUES)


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
def _word_part(result: Extraction, root, address: str, kind: str, links=None) -> None:
    links = links or {}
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
        if _local(node.tag) == "docPr" and node not in links:
            for attr in ("descr", "title", "name"):
                if node.get(attr) and not re.fullmatch(r"(Picture|Image|Text Box|Graphic|Chart) \d+", node.get(attr)):
                    result.add(f"{address} drawing {attr}", node.get(attr), "alt-text")
    _add_linked(result, links, address, "drawing",
                lambda value: not re.fullmatch(r"(Picture|Image|Text Box|Graphic|Chart) \d+", value))
    for author in sorted(authors):
        result.add(f"{address}: comment and revision author", author, "metadata")


def extract_docx(path: Path, limits: Limits) -> Extraction:
    result = Extraction("docx")
    with open_zip(path, limits) as archive:
        names = archive.namelist()
        pictures = _Pictures(archive)
        body = zip_xml(archive, "word/document.xml")
        if body is not None:
            _word_part(result, body, "document", "body", _alt_links(pictures, "word/document.xml", body))
        order = (("header", "header"), ("footer", "footer"), ("footnotes", "note"), ("endnotes", "note"),
                 ("comments", "comment"), ("commentsExtended", "comment"))
        for stem, kind in order:
            for name in sorted(n for n in names if re.fullmatch(rf"word/{stem}\d*\.xml", n)):
                root = zip_xml(archive, name)
                if root is not None:
                    _word_part(result, root, posixpath.basename(name)[:-4], kind, _alt_links(pictures, name, root))
        people = zip_xml(archive, "word/people.xml")
        if people is not None:
            for person in people.iter(W15 + "person"):
                result.add("people (comment authors)", person.get(W15 + "author"), "metadata")
        properties(archive, result)
        unreadable_parts(archive, result)
        sweep_read_parts(archive, result, _COVERED, exclude=_sweep_exclude(pictures))
        linked_other_parts(archive, result, pictures)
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
        if workbook.tag != S + "workbook":
            # "Strict Open XML Spreadsheet" (or an unknown variant): the same elements under other names, so no sheet, no
            # cell and no string would be found below, and what is left reads like a workbook of bare numbers.
            result.hold("workbook (Strict Open XML, or a form this reader does not know)", "unknown-part")
        rels = _rels(archive, "xl/workbook.xml")
        shared = _shared_strings(archive, limits)
        for dn in workbook.iter(S + "definedName"):
            result.add(f"defined name {dn.get('name')}", dn.text, "formula")
            result.add("defined name", dn.get("name"), "schema")
        counter = _CellCounter()
        dates = _Dates(archive, workbook, result)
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
            _stream_sheet(archive, part, label, state, shared, used, counter, result, limits, dates)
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
        pictures = _Pictures(archive)
        sweep_read_parts(archive, result, _COVERED, skip=frozenset(streamed), exclude=_sweep_exclude(pictures))
        rich_value_pictures(archive, result, pictures)         # in-cell pictures: alt text tagged (R5-03)
        linked_other_parts(archive, result, pictures)          # drawings: alt text tagged with its picture (DD-63)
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


def _stream_sheet(archive, part, label, state, shared, used, counter, result, limits, dates) -> None:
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
            value = dates.shown(element, value)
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


# Excel's own date and time formats (ECMA-376 part 1, 18.8.30). 14 and 22 follow the reader's region, 27 to 36 and 50 to
# 58 are East Asian: the date is then given year first, which no one can misread.
_BUILT_IN_DATES = {14: "yyyy-mm-dd", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm", 19: "h:mm:ss", 20: "h:mm",
                   21: "h:mm:ss", 22: "yyyy-mm-dd h:mm", 45: "mm:ss", 46: "[h]:mm:ss", 47: "mm:ss",
                   **dict.fromkeys((*range(27, 37), *range(50, 59)), "yyyy-mm-dd h:mm")}
# What in a number format is not a placeholder: quoted text, an escaped or repeated character, AM/PM, a colour, region
# or condition in brackets ([h], [m] and [s] are placeholders: hours, minutes or seconds that go on past a day).
_NOT_PLACEHOLDER = re.compile(r'"[^"]*"|\\.|[_*].|am/pm|a/p|\[(?!(?:h+|m+|s+)\])[^\]]*\]', re.IGNORECASE)
_TIME = re.compile(r"\[?h+\]?[^dy;]*?m+(?:[^dy;]*?s+)?|\[?m+\]?:s+|\[?[hs]+\]?", re.IGNORECASE)
_MAX_CELL_STYLES = 100_000                               # Excel itself allows about 65,000
_YEAR_2100 = 73_051                                      # the day number of 1/1/2100


class _Dates:
    """Excel keeps a date as the number of days since 1900 (or 1904) and only the cell's style says that it is one. The
    sheet shows 22/02/1978 where the file says 28543, which nothing recognises as a date of birth, so the date is given.

    The number is not given beside it: with the date replaced by a placeholder, the number would still tell it. The
    text loses nothing, it holds the day and the time to the second."""

    def __init__(self, archive, workbook, result):
        self.codes: dict[str, str] = {}                  # cell style index -> the number format of a date or a time
        settings = workbook.find(S + "workbookPr")
        self.from_1904 = settings is not None and settings.get("date1904") in ("1", "true", "on")
        custom: dict[str, str] = {}
        styles: list[str] = []

        def on_start(element, stack):
            tag = _local(element.tag)
            if tag == "numFmt":
                custom[element.get("numFmtId")] = element.get("formatCode", "")
            elif tag == "xf" and len(stack) > 1 and _local(stack[-2].tag) == "cellXfs" and len(styles) <= _MAX_CELL_STYLES:
                styles.append(element.get("numFmtId", "0"))

        part = self._part(archive)
        if part is None:
            return
        try:
            stream_xml(archive, part, on_start, lambda _element, _stack: None)
        except FormatError as error:
            if str(error) not in ("bad-xml", "xml-declarations", "too-deep"):
                raise
            result.hold("cell styles (which numbers are dates)", "unknown-part")
            return
        finally:
            archive.read_names.discard(part)             # looked at for its dates only: its text is still to be read
        if len(styles) > _MAX_CELL_STYLES:
            result.hold("cell styles (which numbers are dates)", "over-limit")
        for index, number in enumerate(styles):
            code = custom.get(number) or _BUILT_IN_DATES.get(_int(number), "")
            code = _NOT_PLACEHOLDER.sub(" ", code)
            if re.search(r"[dmyhs]", code, re.IGNORECASE):
                self.codes[str(index)] = code.lower()

    @staticmethod
    def _part(archive) -> str | None:
        """The style part by its relationship, wherever it is; "xl/styles.xml" is only the usual name."""
        rels = zip_xml(archive, "xl/_rels/workbook.xml.rels")
        targets = _rels(archive, "xl/workbook.xml")
        for rel in rels.iter() if rels is not None else ():
            if str(rel.get("Type", "")).endswith("/styles") and targets.get(rel.get("Id")) in archive.namelist():
                return targets[rel.get("Id")]
        return "xl/styles.xml" if "xl/styles.xml" in archive.namelist() else None

    def shown(self, cell, value: str) -> str:
        code = self.codes.get(cell.get("s", ""))
        if code is None or cell.get("t", "n") != "n":
            return value
        text = _date_text(value, code, self.from_1904)
        # From 2100 on it is hardly a date of anyone's, rather an identifier in a cell with a date's format: both.
        return value if not text else f"{text} ({value})" if float(value) >= _YEAR_2100 else text


def _date_text(value: str, code: str, from_1904: bool) -> str:
    """A day number as the date, the time or both that ``code`` (a number format, lower case, placeholders only) shows;
    "" when it is none. What the format leaves out of either is given all the same: it is in the file."""
    try:
        number = float(value)
    except ValueError:
        return ""
    if not 0 <= number < 2_958_466:                      # the day after 31/12/9999; Excel shows ##### for these
        return ""
    days, seconds = divmod(round(number * 86_400), 86_400)
    clock = f"{seconds // 3600:02}:{seconds // 60 % 60:02}" + (f":{seconds % 60:02}" if seconds % 60 else "")
    if "[" in code:
        minutes = (days * 86_400 + seconds) // 60
        return f"{minutes // 60}:{minutes % 60:02}" + (f":{seconds % 60:02}" if seconds % 60 else "")
    if from_1904:
        first = date(1904, 1, 1)
    elif days == 0:
        return clock                                     # a time of day and no date
    else:
        first = date(1899, 12, 31) if days < 60 else date(1899, 12, 30)
    try:
        day = first + timedelta(days=days)
    except OverflowError:
        return ""
    year, month, number_of_day = f"{day.year:04}", f"{day.month:02}", f"{day.day:02}"
    if days == 60 and not from_1904:
        month, number_of_day = "02", "29"                # Excel counts a 29 February 1900
    rest = _TIME.sub(" ", code)
    places = [rest.find(letter) for letter in "dmy"]
    if -1 < places[0] < places[1] < places[2]:
        text = f"{number_of_day}/{month}/{year}"
    elif -1 < places[1] < places[0] < places[2]:
        text = f"{month}/{number_of_day}/{year}"
    else:
        text = f"{year}-{month}-{number_of_day}"
    return f"{text} {clock}" if seconds or _TIME.search(code) else text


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
    return _in_full(v.text) if kind in (None, "n") else v.text


_EXPONENT = re.compile(r"\s*[-+]?\d{1,40}(?:\.\d{1,40})?[eE][-+]?\d{1,3}\s*")


def _in_full(number: str) -> str:
    """A number written with an exponent, as the sheet shows it. Some programs, Java ones above all, store 491570156 as
    4.91570156E8, and no pattern knows a phone number in that. Far beyond any number a person has: left as it is."""
    if not _EXPONENT.fullmatch(number):
        return number
    value = Decimal(number.strip())
    if not -30 <= value.adjusted() <= 30:
        return number
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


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
def _slide_text(result: Extraction, root, address: str, kind: str, links=None) -> None:
    links = links or {}
    parents = _parents(root)
    for number, para in enumerate(root.iter(A + "p"), start=1):
        result.add(f"{address} paragraph {number}", _text_of(para, parents, A + "p", (A + "t",)), kind)
    for node in root.iter():
        if node in links:
            keys, sha = links[node]
            for attr in ("descr", "title", "tooltip"):        # tooltip: a picture's hyperlink (R5-16)
                if node.get(attr):
                    result.add(f"{address} shape {attr}", node.get(attr), "alt-text", sha)
        elif _local(node.tag) == "cNvPr":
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
        pictures = _Pictures(archive)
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
                        "hidden" if hidden else "body", _alt_links(pictures, part, root))
            for target in _rels(archive, part).values():
                if "notesSlide" in target:
                    notes = zip_xml(archive, target)
                    if notes is not None:
                        _slide_text(result, notes, f"slide {number} speaker notes", "note",
                                    _alt_links(pictures, target, notes))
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
        sweep_read_parts(archive, result, _COVERED, exclude=_sweep_exclude(pictures))
        linked_other_parts(archive, result, pictures)
        read_other_parts(archive, result, archive.read_names, _MEDIA)
    return result
