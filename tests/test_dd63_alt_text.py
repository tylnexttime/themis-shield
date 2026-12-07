"""DEV-DEBT DD-63: a picture's alt text goes with its picture.

Withholding a picture withholds its OCR text; its alt text (Word ``wp:docPr`` / ``pic:cNvPr`` descr and title,
PowerPoint ``p:cNvPr`` descr and title, an Excel drawing's ``xdr:cNvPr``, an ODF frame's ``svg:title`` / ``svg:desc``)
is tagged with the picture's sha256 too, so it is held or released with the picture in every picture mode, and the
generic sweep of the same part does not release an untagged copy. Alt text of a drawing with no picture is untagged,
as before. Every file is built here from scratch; every value is invented.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from themis_shield.formats import extract
from themis_shield.vetting import read_release, vet_release

from router_fakes import NOW, Finders, harness
from test_picture_modes import RELEASE, _decide

CLEAN = "The committee meets on the first Tuesday of each month to review the timetable."
# Bytes that are no picture signature: a unit all the same (held image-not-decodable), and OCR is never started.
PICTURE = b"synthetic picture bytes for DD-63, not decodable"
SHA = hashlib.sha256(PICTURE).hexdigest()
ALT = "Photo of Mara Lindahl at the gate"            # the fake finders find "Mara Lindahl"
TITLE = "Gate visit portrait"
SHAPE_ALT = "Arrow sketch toward the north stairwell"   # a drawing with no picture
LEAKS = ("at the gate", "Mara Lindahl", "Gate visit portrait")

A_NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
REL = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'
CT = '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'


def _zip(parts: dict[str, str | bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


def _docx(with_shape: bool = True) -> bytes:
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
          'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
          'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
          f'{A_NS} {R_NS}')
    picture = (f'<w:p><w:r><w:drawing><wp:inline><wp:extent cx="100" cy="100"/>'
               f'<wp:docPr id="1" name="Picture 1" descr="{ALT}" title="{TITLE}"/>'
               '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
               f'<pic:nvPicPr><pic:cNvPr id="0" name="Picture 1" descr="{ALT}" title="{TITLE}"/><pic:cNvPicPr/>'
               '</pic:nvPicPr><pic:blipFill><a:blip r:embed="rId5"/></pic:blipFill></pic:pic></a:graphicData>'
               '</a:graphic></wp:inline></w:drawing></w:r></w:p>')
    shape = (f'<w:p><w:r><w:drawing><wp:inline><wp:docPr id="2" name="Shape 2" descr="{SHAPE_ALT}"/>'
             '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
             '<wps:wsp><wps:cNvPr id="3" name="Shape 2"/></wps:wsp></a:graphicData></a:graphic></wp:inline>'
             '</w:drawing></w:r></w:p>') if with_shape else ""
    return _zip({
        "[Content_Types].xml": CT,
        "word/document.xml": f'<w:document {ns}><w:body><w:p><w:r><w:t>{CLEAN}</w:t></w:r></w:p>{picture}{shape}'
                             '</w:body></w:document>',
        "word/_rels/document.xml.rels": REL.format('<Relationship Id="rId5" Target="media/image1.png" '
                                                   'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                                                   'relationships/image"/>'),
        "word/media/image1.png": PICTURE,
    })


def _pptx(with_shape: bool = True) -> bytes:
    p = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    shape = (f'<p:sp><p:nvSpPr><p:cNvPr id="4" name="Arrow 3" descr="{SHAPE_ALT}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
             '<p:spPr/></p:sp>') if with_shape else ""
    slide = (f'<p:sld {p} {A_NS} {R_NS}><p:cSld><p:spTree>'
             '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/>'
             f'<p:txBody><a:p><a:r><a:t>{CLEAN}</a:t></a:r></a:p></p:txBody></p:sp>'
             f'<p:pic><p:nvPicPr><p:cNvPr id="3" name="Picture 2" descr="{ALT}" title="{TITLE}"/><p:cNvPicPr/>'
             '<p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rId3"/></p:blipFill><p:spPr/></p:pic>'
             f'{shape}</p:spTree></p:cSld></p:sld>')
    return _zip({
        "[Content_Types].xml": CT,
        "ppt/presentation.xml": f'<p:presentation {p} {R_NS}><p:sldIdLst><p:sldId id="256" r:id="rId1"/>'
                                '</p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": REL.format('<Relationship Id="rId1" Target="slides/slide1.xml"/>'),
        "ppt/slides/slide1.xml": slide,
        "ppt/slides/_rels/slide1.xml.rels": REL.format('<Relationship Id="rId3" Target="../media/image1.png"/>'),
        "ppt/media/image1.png": PICTURE,
    })


def _odt(with_shape: bool = True) -> bytes:
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
          'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
          'xmlns:xlink="http://www.w3.org/1999/xlink"')
    shape = ('<text:p><draw:frame draw:name="Frame2"><draw:text-box><text:p>Stairwell</text:p></draw:text-box>'
             f'<svg:desc>{SHAPE_ALT}</svg:desc></draw:frame></text:p>') if with_shape else ""
    content = (f'<office:document-content {ns}><office:body><office:text><text:p>{CLEAN}</text:p>'
               '<text:p><draw:frame draw:name="Image1"><draw:image xlink:href="Pictures/photo1.png" '
               f'xlink:type="simple"/><svg:title>{TITLE}</svg:title><svg:desc>{ALT}</svg:desc></draw:frame></text:p>'
               f'{shape}</office:text></office:body></office:document-content>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        z.writestr("Pictures/photo1.png", PICTURE)
    return out.getvalue()


def _xlsx() -> bytes:
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    xdr = 'xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"'
    return _zip({
        "[Content_Types].xml": CT,
        "xl/workbook.xml": f'<workbook {s} {R_NS}><sheets><sheet name="Rota" sheetId="1" r:id="rId1"/></sheets>'
                           '</workbook>',
        "xl/_rels/workbook.xml.rels": REL.format('<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'),
        "xl/worksheets/sheet1.xml": f'<worksheet {s} {R_NS}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>'
                                    f'{CLEAN}</t></is></c></row></sheetData><drawing r:id="rId1"/></worksheet>',
        "xl/worksheets/_rels/sheet1.xml.rels": REL.format('<Relationship Id="rId1" Target="../drawings/drawing1.xml"/>'),
        "xl/drawings/drawing1.xml": f'<xdr:wsDr {xdr} {A_NS} {R_NS}><xdr:oneCellAnchor><xdr:pic><xdr:nvPicPr>'
                                    f'<xdr:cNvPr id="2" name="Picture 1" descr="{ALT}" title="{TITLE}"/>'
                                    '<xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId1"/>'
                                    '</xdr:blipFill></xdr:pic></xdr:oneCellAnchor>'
                                    f'<xdr:oneCellAnchor><xdr:sp><xdr:nvSpPr><xdr:cNvPr id="3" name="Arrow 2" '
                                    f'descr="{SHAPE_ALT}"/></xdr:nvSpPr></xdr:sp></xdr:oneCellAnchor></xdr:wsDr>',
        "xl/drawings/_rels/drawing1.xml.rels": REL.format('<Relationship Id="rId1" Target="../media/image1.png"/>'),
        "xl/media/image1.png": PICTURE,
    })


BUILDERS = {"minutes.docx": _docx, "deck.pptx": _pptx, "minutes.odt": _odt}


# ---------------------------------------------------------------------------------------------------- the adapters
@pytest.mark.parametrize("name", [*BUILDERS, "rota.xlsx"])
def test_alt_text_is_tagged_with_its_picture_and_never_untagged(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(_xlsx() if name.endswith(".xlsx") else BUILDERS[name]())
    extraction = extract(path)
    assert [p.sha256 for p in extraction.pictures] == [SHA]
    tagged = [s for s in extraction.surfaces if s.picture == SHA]
    assert any(ALT in s.text for s in tagged) and any(TITLE in s.text for s in tagged)
    assert all(s.kind == "alt-text" for s in tagged)
    for surface in extraction.surfaces:
        if surface.picture is None:              # no untagged copy anywhere: not the adapter's, not the sweep's
            for leak in LEAKS:
                assert leak not in surface.text, (surface.address, surface.kind)
    # A drawing with no picture keeps its alt text, untagged, as before.
    assert any(SHAPE_ALT in s.text and s.picture is None for s in extraction.surfaces)


# ------------------------------------------------------------------------------------------------------- themis vet
def _run(tmp_path, files, *, mode, decisions=None, out="out"):
    folder = tmp_path / f"rel-{out}"
    folder.mkdir()
    for name, data in files.items():
        (folder / name).write_bytes(data)
    layouts: dict = {}
    docs = read_release(folder, layouts)
    h = harness(tmp_path / f"h-{out}")
    h.router.targets = replace(h.router.targets, llm_client=Finders())
    target = tmp_path / out
    record = vet_release(h.router, docs, RELEASE, target, now=NOW, pictures_mode=mode, picture_decisions=decisions,
                         layouts=layouts, package=True)
    with zipfile.ZipFile(target / "clean-package.zip") as archive:
        members = {member: archive.read(member).decode("utf-8") for member in archive.namelist()}
    released = "\n".join(path.read_text(encoding="utf-8") for path in sorted((target / "release").glob("doc-*.txt"))
                         ) if (target / "release").exists() else ""
    return record, members, released


@pytest.mark.parametrize("name", list(BUILDERS))
@pytest.mark.parametrize("mode, decision", [("block", None), ("review", "withhold"), ("assist", "withhold")])
def test_a_withheld_pictures_alt_text_is_in_no_release_and_no_member_of_the_package(tmp_path, name, mode, decision):
    record, members, released = _run(tmp_path, {name: BUILDERS[name]()}, mode=mode,
                                     decisions=_decide(**{SHA: decision}) if decision else None)
    doc = json.loads(members["manifest.json"])["documents"][0]
    assert doc["released"] is True
    assert CLEAN in released and "⟦IMG:1⟧ picture withheld" in released
    everything = released + "\n" + "\n".join(members.values())
    for leak in LEAKS:
        assert leak not in everything
    assert "⟦IMG:1⟧ picture withheld" in members["clean.md"]
    # The shape with no picture is no part of the picture: its alt text is released (checked as any text).
    assert SHAPE_ALT in released


@pytest.mark.parametrize("name", list(BUILDERS))
def test_a_cleared_pictures_alt_text_is_released_de_identified(tmp_path, name):
    record, members, released = _run(tmp_path, {name: BUILDERS[name]()}, mode="review",
                                     decisions=_decide(**{SHA: "clear"}))
    assert json.loads(members["manifest.json"])["documents"][0]["released"] is True
    assert "at the gate" in released and TITLE in released         # released with its picture
    assert "Mara Lindahl" not in released and "⟦P:" in released    # found and replaced like any text
    assert "Mara Lindahl" not in "\n".join(members.values())
    assert "IMG:" not in released


@pytest.mark.parametrize("name", list(BUILDERS))
def test_an_undecided_picture_holds_the_document_and_its_alt_text(tmp_path, name):
    record, members, released = _run(tmp_path, {name: BUILDERS[name]()}, mode="review")
    doc = json.loads(members["manifest.json"])["documents"][0]
    assert doc["released"] is False and doc["decision"] == "ASK"
    assert released == "" and members["surfaces.jsonl"] == ""
    everything = "\n".join(members.values())
    for leak in LEAKS:
        assert leak not in everything


@pytest.mark.parametrize("name", list(BUILDERS))
def test_alt_text_of_a_shape_with_no_picture_is_unchanged(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(BUILDERS[name]())
    shape = [s for s in extract(path).surfaces if SHAPE_ALT in s.text]
    assert shape and all(s.picture is None for s in shape)
    assert any(s.kind == "alt-text" for s in shape)


def test_a_legacy_vml_pictures_alt_text_is_tagged_too(tmp_path):
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:v="urn:schemas-microsoft-com:vml" '
          f'xmlns:o="urn:schemas-microsoft-com:office:office" {R_NS}')
    path = tmp_path / "old.docx"
    path.write_bytes(_zip({
        "[Content_Types].xml": CT,
        "word/document.xml": f'<w:document {ns}><w:body><w:p><w:r><w:t>{CLEAN}</w:t></w:r></w:p><w:p><w:r><w:pict>'
                             f'<v:shape id="s1" alt="{ALT}"><v:imagedata r:id="rId7" o:title="{TITLE}"/></v:shape>'
                             '</w:pict></w:r></w:p></w:body></w:document>',
        "word/_rels/document.xml.rels": REL.format('<Relationship Id="rId7" Target="media/image1.png"/>'),
        "word/media/image1.png": PICTURE,
    }))
    extraction = extract(path)
    assert any(ALT in s.text and s.picture == SHA for s in extraction.surfaces)
    assert any(TITLE in s.text and s.picture == SHA for s in extraction.surfaces)
    for surface in extraction.surfaces:
        if surface.picture is None:
            assert not any(leak in surface.text for leak in LEAKS), surface.address
