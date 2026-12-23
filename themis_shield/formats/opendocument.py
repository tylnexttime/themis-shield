"""OpenDocument: text (odt), spreadsheet (ods), presentation (odp). Google Docs, Sheets and Slides export to these.

content.xml (paragraphs, headings, table cells, frames, annotations with their authors, speaker notes),
styles.xml (headers and footers), meta.xml (creator, initial creator, title, subject, keywords, user-defined fields).
Pictures and embedded objects are reported unreadable.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from urllib.parse import unquote

from .base import Extraction, Limits, member_sha256, open_zip, read_other_parts, sweep_read_parts, zip_xml

TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
PRES = "{urn:oasis:names:tc:opendocument:xmlns:presentation:1.0}"
META = "{urn:oasis:names:tc:opendocument:xmlns:meta:1.0}"
DC = "{http://purl.org/dc/elements/1.1/}"
SVG = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"
XLINK = "{http://www.w3.org/1999/xlink}"


def _alt_links(archive, root, cache: dict) -> dict:
    """svg:title / svg:desc element -> sha256 of the one picture it describes (DEV-DEBT DD-63): the alt text of a
    draw:frame (or of a draw:image itself) goes with the picture its draw:image shows, a Pictures/ part, whose unit
    has the sha256 of its bytes (ocr_embedded_images). A frame with no picture (a text box, a chart) keeps its alt text
    untagged, as before. Several pictures (DD-64): a draw:frame's several draw:image children are alternative
    representations of one image (an SVG and its PNG fallback; ODF 1.2 part 1, draw:frame); a draw:g groups pictures.
    Either way the alt text is tagged with all of them and follows the most restrictive decision among them."""
    parents = {child: parent for parent in root.iter() for child in parent}
    links = {}
    for node in root.iter():
        if node.tag not in (SVG + "title", SVG + "desc"):
            continue
        owner = parents.get(node)
        if owner is None:
            continue
        states = [_resolve(archive, image.get(XLINK + "href"), cache) for image in owner.iter(DRAW + "image")]
        shas = {sha for state, sha in states if state == "picture"}
        if any(state == "unresolved" for state, _ in states):
            shas.update(_all_pictures(archive, cache))     # R5-04 fallback: every picture of the file
        if shas:
            links[node] = shas.pop() if len(shas) == 1 else tuple(sorted(shas))
    return links


def _resolve(archive, href: str | None, cache: dict) -> tuple[str, str | None]:
    """("picture", its sha256), or ("other" | "external" | "unresolved" | "none", None). An xlink:href is an IRI, so
    a conforming writer percent-encodes a space ("Pictures/photo%201.png" for the member "Pictures/photo 1.png"): the
    href is matched exactly, else percent-decoded and with backslashes as slashes, else ignoring case (R5-04)."""
    if not href or not href.strip():
        return "none", None
    if "://" in href or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", href):
        return "external", None
    names = archive.NameToInfo
    candidates = []
    for raw in dict.fromkeys((href, unquote(href))):
        for form in dict.fromkeys((raw, raw.replace("\\", "/"))):
            candidates.append(posixpath.normpath(form).lstrip("/"))
    name = next((c for c in candidates if c in names), None)
    if name is None:
        lower = cache.get("#lower")
        if lower is None:
            lower = cache["#lower"] = {}
            for member in names:
                lower.setdefault(member.lower(), member)
        name = next((lower[c.lower()] for c in candidates if c.lower() in lower), None)
    if name is None:
        return "unresolved", None
    if not name.startswith("Pictures/") or name.endswith("/"):
        return "other", None
    return "picture", _sha(archive, name, cache)


def _sha(archive, name: str, cache: dict) -> str:
    if name not in cache:
        cache[name] = member_sha256(archive, name)
    return cache[name]


def _all_pictures(archive, cache: dict) -> tuple[str, ...]:
    """sha256 of every picture unit of the file (each Pictures/ member)."""
    if "#all" not in cache:
        cache["#all"] = tuple(sorted({_sha(archive, name, cache) for name in archive.namelist()
                                      if name.startswith("Pictures/") and not name.endswith("/")}))
    return cache["#all"]


def _picture_sha(archive, href: str | None, cache: dict) -> str | None:
    state, sha = _resolve(archive, href, cache)
    return sha if state == "picture" else None


# What stands inside a paragraph with lines of its own. LibreOffice keeps a text box, a table in a frame, a shape and a
# note in the paragraph they are anchored to.
_BLOCKS = frozenset(TEXT + name for name in ("p", "h", "note", "note-citation", "note-body", "list", "list-item",
                                             "list-header", "section", "ruby-text"))


def _text(element) -> str:
    """A paragraph's text with its line breaks, tabs and spaces (glued, "Mara Lindahl<line-break/>0412..." hid the
    number from every pattern: R2-08). An annotation inside it is left out: it is read as its own comment. So is a
    frame's alt text (svg:title, svg:desc): it is read as its own surface, tagged with its picture (DD-63)."""
    out: list[str] = []

    blocks: list[list[str]] = []

    def walk(node, out: list[str]) -> None:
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
            elif tag not in (OFFICE + "annotation", OFFICE + "annotation-end", SVG + "title", SVG + "desc"):
                if tag in _BLOCKS or tag.startswith((DRAW, TABLE)):
                    # Glued to its neighbours it hid a number from every pattern ("0491 570 156Room 7"). It comes after
                    # the paragraph's own text, so a name round a note or a box is not cut in two either.
                    if child.get(TEXT + "anchor-type") == "as-char":      # it stands in the line, between two words
                        out.append(" ")
                    blocks.append([])
                    walk(child, blocks[-1])
                else:
                    walk(child, out)
            if child.tail:
                out.append(child.tail)

    walk(element, out)
    return "\n".join(["".join(out), *("".join(block) for block in blocks if block)])


def _walk(result: Extraction, root, where: str, links=None) -> None:
    links = links or {}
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
            result.add(f"{where} drawing alt text", _text(node), "alt-text", links.get(node))
        elif node.tag == TABLE + "table" and node.get(TABLE + "name"):
            result.add(f"{where} sheet name", node.get(TABLE + "name"), "schema")


def extract(path: Path, limits: Limits) -> Extraction:
    kind = path.suffix.lower().lstrip(".")
    result = Extraction(kind)
    with open_zip(path, limits) as archive:
        cache: dict[str, str] = {}
        for part, where in (("content.xml", "content"), ("styles.xml", "headers and footers")):
            root = zip_xml(archive, part)
            if root is not None:
                _walk(result, root, where, _alt_links(archive, root, cache))
        meta = zip_xml(archive, "meta.xml")
        if meta is not None:
            for node in meta.iter():
                tag = node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""
                if tag in ("creator", "initial-creator", "title", "subject", "description", "keyword"):
                    result.add(f"document properties: {tag}", node.text, "metadata")
                elif tag == "user-defined":
                    result.add(f"custom property: {node.get(META + 'name')}", node.text, "metadata")
        # Alt text tagged with its picture is not swept again untagged (DD-63).
        sweep_read_parts(archive, result, frozenset(), frozenset({TEXT + "p", TEXT + "h"}),
                         exclude=lambda _part, root: dict.fromkeys(_alt_links(archive, root, cache),
                                                                   frozenset({"#text"})))
        for name in archive.namelist():
            if _HELD.match(name) and not name.endswith("/"):
                result.hold(name, "macro" if name.startswith("Basic/") else
                            "image" if name.startswith("Pictures/") else "embedded-object")
        read_other_parts(archive, result, archive.read_names, _HELD)
    return result


_HELD = re.compile(r"(Pictures|ObjectReplacements|Object \d+|Basic)/")
