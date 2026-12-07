"""Review 5, R5-03, R5-04, R5-05 and R5-16 (DD-63/DD-64): paths where a withheld picture's alt text still reached the
release, now closed.

- R5-03: an Excel "Place in cell" picture (a rich value) has its alt text tagged with its picture.
- R5-04: a percent-encoded (or backslash, or other-case) picture reference resolves; one that does not resolve at all
  tags the alt text with every picture of the file (the fail-closed fallback), never untagged.
- R5-05: a picture-linked part over max_parsed_bytes is held ("picture-part-too-large"), never read untagged.
- R5-16: a picture's hyperlink tooltip is tagged with the picture.

Every case runs in every picture mode (review, block, assist). Every file is built here; every value is invented.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import zipfile

import pytest

from themis_shield.formats import extract
from themis_shield.formats.base import Limits, picture_shas

from test_dd63_alt_text import A_NS, ALT, CLEAN, CT, PICTURE, R_NS, REL, SHA, _docx, _run, _zip
from test_picture_modes import _decide

LEAK = "at the gate"                      # part of ALT; the fake finders leave it alone
TOOLTIP = "Second photo, taken at the gate on arrival"
OTHER_PICTURE = b"a second synthetic picture for review 5, not decodable"
OTHER_SHA = hashlib.sha256(OTHER_PICTURE).hexdigest()
MODES = ["review", "block", "assist"]


def _rewrite(data: bytes, edit) -> bytes:
    """A copy of a zip with ``edit(name, body) -> (name, body)`` applied to each member."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in src.namelist():
            new_name, body = edit(name, src.read(name))
            z.writestr(new_name, body)
    return out.getvalue()


def _untagged_leaks(extraction, leak=LEAK):
    return [(s.address, s.kind) for s in extraction.surfaces if s.picture is None and leak in s.text]


def _vet_withheld(tmp_path, name, data, mode, shas, leaks=(LEAK,)):
    """Vet with every picture withheld (block, or a withhold decision in review and assist): the document is released
    with the marker and no leak anywhere."""
    decisions = None if mode == "block" else _decide(**{sha: "withhold" for sha in shas})
    record, members, released = _run(tmp_path, {name: data}, mode=mode, decisions=decisions)
    doc = json.loads(members["manifest.json"])["documents"][0]
    assert doc["released"] is True, record["part3_run"]["documents"][0]["reasons"]
    assert CLEAN in released and "picture withheld" in released
    everything = released + "\n" + "\n".join(members.values())
    for leak in leaks:
        assert leak not in everything


def _vet_undecided(tmp_path, name, data, mode, leaks=(LEAK,)):
    """No decision in review or assist: the document and its alt text are held."""
    record, members, released = _run(tmp_path, {name: data}, mode=mode, out="undecided")
    doc = json.loads(members["manifest.json"])["documents"][0]
    assert doc["released"] is False
    everything = released + "\n" + "\n".join(members.values())
    for leak in leaks:
        assert leak not in everything


# ------------------------------------------------------------------------------ R5-03 Excel "Place in cell" pictures
def _xlsx_in_cell(structure: bool = True, second: bool = False, index: str = "0") -> bytes:
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rv = 'xmlns="http://schemas.microsoft.com/office/spreadsheetml/2017/richdata"'
    rel = 'xmlns="http://schemas.microsoft.com/office/spreadsheetml/2022/richvaluerel"'
    values = f'<rv s="0"><v>{index}</v><v>5</v><v>{ALT}</v></rv>'
    rels = '<Relationship Id="rId1" Target="../media/image1.png"/>'
    rel_list = '<rel r:id="rId1"/>'
    if second:
        values += '<rv s="0"><v>1</v><v>5</v><v>Plan of the north stairwell</v></rv>'
        rels += '<Relationship Id="rId2" Target="../media/image2.png"/>'
        rel_list += '<rel r:id="rId2"/>'
    parts = {
        "[Content_Types].xml": CT,
        "xl/workbook.xml": f'<workbook {s} {R_NS}><sheets><sheet name="Staff" sheetId="1" r:id="rId1"/></sheets>'
                           '</workbook>',
        "xl/_rels/workbook.xml.rels": REL.format('<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'),
        "xl/worksheets/sheet1.xml": f'<worksheet {s} {R_NS}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>'
                                    f'{CLEAN}</t></is></c><c r="B1" t="e" vm="1"><v>#VALUE!</v></c></row></sheetData>'
                                    '</worksheet>',
        "xl/richData/rdrichvaluestructure.xml": f'<rvStructures {rv} count="1"><s t="_localImage">'
                                                '<k n="_rvRel:LocalImageIdentifier" t="i"/><k n="CalcOrigin" t="i"/>'
                                                '<k n="Text" t="s"/></s></rvStructures>',
        "xl/richData/rdrichvalue.xml": f'<rvData {rv}>{values}</rvData>',
        "xl/richData/richValueRel.xml": f'<richValueRels {rel} {R_NS}>{rel_list}</richValueRels>',
        "xl/richData/_rels/richValueRel.xml.rels": REL.format(rels),
        "xl/media/image1.png": PICTURE,
    }
    if second:
        parts["xl/media/image2.png"] = OTHER_PICTURE
    if not structure:
        # The test harness's fake finders flag "_rvRel:LocalImageIdentifier" as a secret: the vet runs leave the
        # structure part out (the fallback then tags every value with every picture).
        del parts["xl/richData/rdrichvaluestructure.xml"]
    return _zip(parts)


def test_in_cell_pictures_alt_text_is_tagged_with_its_own_picture(tmp_path):
    path = tmp_path / "staff.xlsx"
    path.write_bytes(_xlsx_in_cell(second=True))
    extraction = extract(path)
    assert sorted(p.sha256 for p in extraction.pictures) == sorted([SHA, OTHER_SHA])
    assert any(LEAK in s.text and s.picture == SHA for s in extraction.surfaces)
    assert any("north stairwell" in s.text and s.picture == OTHER_SHA for s in extraction.surfaces)
    assert not _untagged_leaks(extraction) and not _untagged_leaks(extraction, "north stairwell")


@pytest.mark.parametrize("variant", ["no-structure", "bad-index"])
def test_an_in_cell_picture_that_cannot_be_linked_follows_every_picture(tmp_path, variant):
    path = tmp_path / "staff.xlsx"
    path.write_bytes(_xlsx_in_cell(structure=variant != "no-structure", second=True,
                                   index="7" if variant == "bad-index" else "0"))
    extraction = extract(path)
    tagged = [s for s in extraction.surfaces if LEAK in s.text]
    assert tagged and all(set(picture_shas(s.picture)) == {SHA, OTHER_SHA} for s in tagged)


@pytest.mark.parametrize("mode", MODES)
def test_in_cell_pictures_alt_text_is_withheld_with_it(tmp_path, mode):
    _vet_withheld(tmp_path, "staff.xlsx", _xlsx_in_cell(structure=False), mode, [SHA])


@pytest.mark.parametrize("mode", ["review", "assist"])
def test_in_cell_pictures_alt_text_is_held_while_undecided(tmp_path, mode):
    _vet_undecided(tmp_path, "staff.xlsx", _xlsx_in_cell(structure=False), mode)


# ------------------------------------------------------------------- R5-04 picture references that do not match exactly
def _odt(href: str, member: str = "Pictures/photo 1.png", extra: dict | None = None) -> bytes:
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
          'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
          'xmlns:xlink="http://www.w3.org/1999/xlink"')
    content = (f'<office:document-content {ns}><office:body><office:text><text:p>{CLEAN}</text:p>'
               f'<text:p><draw:frame draw:name="Image1"><draw:image xlink:href="{href}" '
               f'xlink:type="simple"/><svg:desc>{ALT}</svg:desc></draw:frame></text:p>'
               '</office:text></office:body></office:document-content>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        z.writestr(member, PICTURE)
        for name, body in (extra or {}).items():
            z.writestr(name, body)
    return out.getvalue()


def _docx_target(target: str, member: str = "word/media/image 1.png", extra: dict | None = None) -> bytes:
    def edit(name, body):
        if name == "word/_rels/document.xml.rels":
            body = body.replace(b"media/image1.png", target.encode())
        if name == "word/media/image1.png":
            name = member
        return name, body
    data = _rewrite(_docx(with_shape=False), edit)
    if extra:
        data = _rewrite(data, lambda n, b: (n, b))
        src = zipfile.ZipFile(io.BytesIO(data))
        parts = {n: src.read(n) for n in src.namelist()}
        parts.update(extra)
        data = _zip(parts)
    return data


ODT_HREFS = {"percent": "Pictures/photo%201.png", "case": "pictures/PHOTO 1.png", "backslash": "Pictures\\photo 1.png"}
DOCX_TARGETS = {"percent": "media/image%201.png", "case": "MEDIA/Image 1.PNG", "backslash": "media\\image 1.png"}


@pytest.mark.parametrize("variant", list(ODT_HREFS))
def test_odf_picture_reference_resolves_when_encoded_or_cased_differently(tmp_path, variant):
    path = tmp_path / "minutes.odt"
    path.write_bytes(_odt(ODT_HREFS[variant]))
    extraction = extract(path)
    assert [p.sha256 for p in extraction.pictures] == [SHA]
    assert any(LEAK in s.text and s.picture == SHA for s in extraction.surfaces)
    assert not _untagged_leaks(extraction)


@pytest.mark.parametrize("variant", list(DOCX_TARGETS))
def test_ooxml_picture_target_resolves_when_encoded_or_cased_differently(tmp_path, variant):
    path = tmp_path / "minutes.docx"
    path.write_bytes(_docx_target(DOCX_TARGETS[variant]))
    extraction = extract(path)
    assert [p.sha256 for p in extraction.pictures] == [SHA]
    assert any(LEAK in s.text and s.picture == SHA for s in extraction.surfaces)
    assert not _untagged_leaks(extraction)


def test_a_reference_that_does_not_resolve_follows_every_picture_of_the_file(tmp_path):
    """The drawing names a picture that is not in the file; the file has two others: the alt text follows both."""
    docx = _docx_target("media/missing.png", member="word/media/image1.png",
                        extra={"word/media/image2.png": OTHER_PICTURE})
    odt = _odt("Pictures/missing.png", member="Pictures/photo1.png", extra={"Pictures/photo2.png": OTHER_PICTURE})
    for name, data in (("minutes.docx", docx), ("minutes.odt", odt)):
        path = tmp_path / name
        path.write_bytes(data)
        extraction = extract(path)
        tagged = [s for s in extraction.surfaces if LEAK in s.text]
        assert tagged and all(set(picture_shas(s.picture)) == {SHA, OTHER_SHA} for s in tagged), name
        assert not _untagged_leaks(extraction)


def test_a_relationship_id_with_no_relationship_follows_every_picture(tmp_path):
    def edit(name, body):
        if name == "word/document.xml":
            body = body.replace(b'r:embed="rId5"', b'r:embed="rId77"')
        return name, body
    path = tmp_path / "minutes.docx"
    path.write_bytes(_rewrite(_docx(with_shape=False), edit))
    extraction = extract(path)
    assert any(LEAK in s.text and s.picture == SHA for s in extraction.surfaces)
    assert not _untagged_leaks(extraction)


def test_a_shape_with_no_picture_and_a_chart_stay_untagged(tmp_path):
    """The fallback is for unresolved picture references only: a reference to another part (a chart) or an external
    one is no picture of this file."""
    def edit(name, body):
        if name == "word/document.xml":
            body = body.replace(b'r:embed="rId5"', b'r:embed="rId8"')
        if name == "word/_rels/document.xml.rels":
            body = body.replace(b"</Relationships>", b'<Relationship Id="rId8" Target="charts/chart1.xml"/>'
                                b'<Relationship Id="rId9" Target="media/image1.png"/></Relationships>')
        return name, body
    data = _rewrite(_docx(with_shape=True), edit)
    src = zipfile.ZipFile(io.BytesIO(data))
    parts = {n: src.read(n) for n in src.namelist()}
    parts["word/charts/chart1.xml"] = b'<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"/>'
    path = tmp_path / "minutes.docx"
    path.write_bytes(_zip(parts))
    extraction = extract(path)
    assert any(LEAK in s.text and s.picture is None for s in extraction.surfaces)


VARIANTS = [("minutes.odt", lambda: _odt(ODT_HREFS["percent"]), [SHA]),
            ("minutes.docx", lambda: _docx_target(DOCX_TARGETS["percent"]), [SHA]),
            ("minutes2.docx", lambda: _docx_target("media/missing.png", member="word/media/image1.png",
                                                   extra={"word/media/image2.png": OTHER_PICTURE}), [SHA, OTHER_SHA]),
            ("minutes2.odt", lambda: _odt("Pictures/missing.png", member="Pictures/photo1.png",
                                          extra={"Pictures/photo2.png": OTHER_PICTURE}), [SHA, OTHER_SHA])]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name, build, shas", VARIANTS, ids=[v[0] for v in VARIANTS])
def test_unmatched_references_alt_text_is_withheld_with_the_pictures(tmp_path, name, build, shas, mode):
    _vet_withheld(tmp_path, name, build(), mode, shas)


@pytest.mark.parametrize("mode", ["review", "assist"])
@pytest.mark.parametrize("name, build, shas", VARIANTS, ids=[v[0] for v in VARIANTS])
def test_unmatched_references_alt_text_is_held_while_undecided(tmp_path, name, build, shas, mode):
    _vet_undecided(tmp_path, name, build(), mode)


# ------------------------------------------------------------------------- R5-05 a picture-linked part too large to parse
def _xlsx_with_drawing(padding: int) -> bytes:
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    xdr = 'xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"'
    pad = "<!--" + base64.b64encode(os.urandom(padding * 3 // 4)).decode("ascii") + "-->" if padding else ""
    drawing = (f'<xdr:wsDr {xdr} {A_NS} {R_NS}>{pad}<xdr:oneCellAnchor><xdr:pic><xdr:nvPicPr>'
               f'<xdr:cNvPr id="2" name="Picture 1" descr="{ALT}"/>'
               '<xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId1"/>'
               '</xdr:blipFill></xdr:pic></xdr:oneCellAnchor></xdr:wsDr>')
    return _zip({
        "[Content_Types].xml": CT,
        "xl/workbook.xml": f'<workbook {s} {R_NS}><sheets><sheet name="Rota" sheetId="1" r:id="rId1"/></sheets>'
                           '</workbook>',
        "xl/_rels/workbook.xml.rels": REL.format('<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'),
        "xl/worksheets/sheet1.xml": f'<worksheet {s} {R_NS}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>'
                                    f'{CLEAN}</t></is></c></row></sheetData><drawing r:id="rId1"/></worksheet>',
        "xl/worksheets/_rels/sheet1.xml.rels": REL.format('<Relationship Id="rId1" Target="../drawings/drawing1.xml"/>'),
        "xl/drawings/drawing1.xml": drawing,
        "xl/drawings/_rels/drawing1.xml.rels": REL.format('<Relationship Id="rId1" Target="../media/image1.png"/>'),
        "xl/media/image1.png": PICTURE,
    })


def test_a_picture_linked_part_over_the_parse_limit_is_held_not_read_untagged(tmp_path):
    path = tmp_path / "rota.xlsx"
    path.write_bytes(_xlsx_with_drawing(2 * 1024 * 1024))
    extraction = extract(path, Limits(max_parsed_bytes=1024 * 1024))
    assert not _untagged_leaks(extraction)
    assert ("part xl/drawings/drawing1.xml", "picture-part-too-large") in [(u.address, u.reason)
                                                                          for u in extraction.unreadable]


@pytest.mark.parametrize("mode", MODES)
def test_a_picture_linked_part_over_the_default_limit_holds_the_document(tmp_path, mode):
    """Default limits (64 MB), every mode, every picture decided: the document is held for the part not read, and
    the alt text is in no release and no member of the package."""
    data = _xlsx_with_drawing(65 * 1024 * 1024 + 4096)
    decisions = None if mode == "block" else _decide(**{SHA: "withhold"})
    record, members, released = _run(tmp_path, {"rota.xlsx": data}, mode=mode, decisions=decisions)
    doc = json.loads(members["manifest.json"])["documents"][0]
    assert doc["released"] is False
    assert LEAK not in released + "\n" + "\n".join(members.values())


# ----------------------------------------------------------------------------------- R5-16 a picture's hyperlink tooltip
def _docx_tooltip() -> bytes:
    def edit(name, body):
        if name == "word/document.xml":
            body = body.replace(b'title="Gate visit portrait"/>', b'title="Gate visit portrait"><a:hlinkClick '
                                b'r:id="rId9" tooltip="' + TOOLTIP.encode() + b'"/></wp:docPr>', 1)
        if name == "word/_rels/document.xml.rels":
            body = body.replace(b"</Relationships>", b'<Relationship Id="rId9" TargetMode="External" '
                                b'Target="https://example.org/album"/></Relationships>')
        return name, body
    return _rewrite(_docx(with_shape=False), edit)


def test_a_pictures_hyperlink_tooltip_is_tagged_with_it(tmp_path):
    path = tmp_path / "minutes.docx"
    path.write_bytes(_docx_tooltip())
    extraction = extract(path)
    assert any(TOOLTIP in s.text and s.picture == SHA for s in extraction.surfaces)
    assert not _untagged_leaks(extraction, TOOLTIP)


@pytest.mark.parametrize("mode", MODES)
def test_a_pictures_hyperlink_tooltip_is_withheld_with_it(tmp_path, mode):
    _vet_withheld(tmp_path, "minutes.docx", _docx_tooltip(), mode, [SHA], leaks=(LEAK, "taken at the gate"))


@pytest.mark.parametrize("mode", ["review", "assist"])
def test_a_pictures_hyperlink_tooltip_is_held_while_undecided(tmp_path, mode):
    _vet_undecided(tmp_path, "minutes.docx", _docx_tooltip(), mode, leaks=(LEAK, "taken at the gate"))
