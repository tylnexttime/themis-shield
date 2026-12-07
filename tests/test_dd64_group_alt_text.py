"""DEV-DEBT DD-64 (the rest of DD-63): alt text of a drawing that shows two or more pictures.

Such alt text is tagged with every picture the drawing shows and follows the most restrictive decision among them:
released only if every one is cleared, withheld if any is withheld (and in block mode), held while any is undecided
(review, assist). Groups: a Word drawing group (wpg), a PowerPoint group (p:grpSp), an ODF draw:g. Alternates of one
image: an ODF draw:frame with several draw:image children (an SVG and its PNG fallback), a PowerPoint a:blip with an
asvg:svgBlip extension; each is a picture unit with its own decision, and the alt text follows the stricter of the two.
Every file is built here from scratch; every value is invented.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest

from themis_shield import vetting
from themis_shield.formats import extract
from themis_shield.formats.base import Extraction, picture_shas

from test_dd63_alt_text import A_NS, ALT, CLEAN, CT, LEAKS, R_NS, REL, TITLE, _run, _zip
from test_picture_modes import _decide

# Bytes that are no picture signature: units all the same (held image-not-decodable), and OCR is never started.
PIC_A = b"synthetic picture A for DD-64, not decodable"
PIC_B = b"synthetic picture B for DD-64, not decodable"
SHA_A, SHA_B = hashlib.sha256(PIC_A).hexdigest(), hashlib.sha256(PIC_B).hexdigest()
BOTH = tuple(sorted((SHA_A, SHA_B)))
RELS_AB = REL.format('<Relationship Id="rIdA" Target="media/a.png"/><Relationship Id="rIdB" Target="media/b.png"/>')


def _docx_group() -> bytes:
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
          'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
          'xmlns:wpg="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup" '
          f'{A_NS} {R_NS}')

    def pic(n: int, rid: str) -> str:
        return (f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="Picture {n}"/><pic:cNvPicPr/></pic:nvPicPr>'
                f'<pic:blipFill><a:blip r:embed="{rid}"/></pic:blipFill></pic:pic>')

    group = (f'<w:p><w:r><w:drawing><wp:anchor><wp:docPr id="1" name="Group 1" descr="{ALT}" title="{TITLE}"/>'
             '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup">'
             f'<wpg:wgp><wpg:cNvGrpSpPr/>{pic(2, "rIdA")}{pic(3, "rIdB")}</wpg:wgp></a:graphicData></a:graphic>'
             '</wp:anchor></w:drawing></w:r></w:p>')
    return _zip({
        "[Content_Types].xml": CT,
        "word/document.xml": f'<w:document {ns}><w:body><w:p><w:r><w:t>{CLEAN}</w:t></w:r></w:p>{group}'
                             '</w:body></w:document>',
        "word/_rels/document.xml.rels": RELS_AB,
        "word/media/a.png": PIC_A,
        "word/media/b.png": PIC_B,
    })


def _pptx(body: str, rels: str, media: dict[str, bytes]) -> bytes:
    p = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    slide = (f'<p:sld {p} {A_NS} {R_NS}><p:cSld><p:spTree>'
             '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/>'
             f'<p:txBody><a:p><a:r><a:t>{CLEAN}</a:t></a:r></a:p></p:txBody></p:sp>{body}</p:spTree></p:cSld></p:sld>')
    parts = {
        "[Content_Types].xml": CT,
        "ppt/presentation.xml": f'<p:presentation {p} {R_NS}><p:sldIdLst><p:sldId id="256" r:id="rId1"/>'
                                '</p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": REL.format('<Relationship Id="rId1" Target="slides/slide1.xml"/>'),
        "ppt/slides/slide1.xml": slide,
        "ppt/slides/_rels/slide1.xml.rels": rels,
    }
    parts.update({f"ppt/media/{name}": data for name, data in media.items()})
    return _zip(parts)


def _pptx_group() -> bytes:
    def pic(n: int, rid: str) -> str:
        return (f'<p:pic><p:nvPicPr><p:cNvPr id="{n}" name="Picture {n}"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
                f'<p:blipFill><a:blip r:embed="{rid}"/></p:blipFill><p:spPr/></p:pic>')

    group = (f'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="3" name="Group 2" descr="{ALT}" title="{TITLE}"/><p:cNvGrpSpPr/>'
             f'<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{pic(4, "rIdA")}{pic(5, "rIdB")}</p:grpSp>')
    rels = REL.format('<Relationship Id="rIdA" Target="../media/a.png"/>'
                      '<Relationship Id="rIdB" Target="../media/b.png"/>')
    return _pptx(group, rels, {"a.png": PIC_A, "b.png": PIC_B})


def _pptx_svg_alternate() -> bytes:
    """A PNG (a:blip r:embed) with its SVG alternate (asvg:svgBlip r:embed in the blip's extension list), as Office
    writes an inserted SVG. PIC_A is the PNG, PIC_B the SVG."""
    picture = (f'<p:pic><p:nvPicPr><p:cNvPr id="3" name="Graphic 2" descr="{ALT}" title="{TITLE}"/><p:cNvPicPr/>'
               '<p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rIdA"><a:extLst>'
               '<a:ext uri="{96DAC541-7B7A-43D3-8B79-37D633B846F1}">'
               '<asvg:svgBlip xmlns:asvg="http://schemas.microsoft.com/office/drawing/2016/SVG/main" r:embed="rIdB"/>'
               '</a:ext></a:extLst></a:blip></p:blipFill><p:spPr/></p:pic>')
    rels = REL.format('<Relationship Id="rIdA" Target="../media/a.png"/>'
                      '<Relationship Id="rIdB" Target="../media/b.svg"/>')
    return _pptx(picture, rels, {"a.png": PIC_A, "b.svg": PIC_B})


ODF_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
          'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
          'xmlns:xlink="http://www.w3.org/1999/xlink"')
ODF_ALT = f'<svg:title>{TITLE}</svg:title><svg:desc>{ALT}</svg:desc>'


def _odt(drawing: str, pictures: dict[str, bytes]) -> bytes:
    content = (f'<office:document-content {ODF_NS}><office:body><office:text><text:p>{CLEAN}</text:p>'
               f'<text:p>{drawing}</text:p></office:text></office:body></office:document-content>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        for name, data in pictures.items():
            z.writestr(f"Pictures/{name}", data)
    return out.getvalue()


def _odt_group() -> bytes:
    frames = "".join(f'<draw:frame draw:name="Image{n}"><draw:image xlink:href="Pictures/{name}"/></draw:frame>'
                     for n, name in ((1, "a.png"), (2, "b.png")))
    return _odt(f'<draw:g>{ODF_ALT}{frames}</draw:g>', {"a.png": PIC_A, "b.png": PIC_B})


def _odt_svg_alternate() -> bytes:
    """One draw:frame, several draw:image children: alternative representations of one image (an SVG and its PNG
    fallback, as LibreOffice writes an inserted SVG). PIC_B is the SVG, PIC_A the PNG."""
    frame = ('<draw:frame draw:name="Image1"><draw:image xlink:href="Pictures/b.svg"/>'
             f'<draw:image xlink:href="Pictures/a.png"/>{ODF_ALT}</draw:frame>')
    return _odt(frame, {"b.svg": PIC_B, "a.png": PIC_A})


BUILDERS = {
    "group.docx": _docx_group, "group.pptx": _pptx_group, "group.odt": _odt_group,
    "svg-alternate.pptx": _pptx_svg_alternate, "svg-alternate.odt": _odt_svg_alternate,
}
NAMES = list(BUILDERS)


def _file(name: str) -> str:
    return name.split("-")[0].split(".")[0] + "." + name.rsplit(".", 1)[1]     # group.docx, svg.pptx, ...


def _tagged_with_both(tmp_path, name):
    """The adapter tags the alt text with both pictures, and no untagged surface holds any of it."""
    path = tmp_path / f"probe-{name}"
    path.write_bytes(BUILDERS[name]())
    extraction = extract(path)
    assert sorted(p.sha256 for p in extraction.pictures) == sorted((SHA_A, SHA_B))
    alt = [s for s in extraction.surfaces if ALT in s.text or TITLE in s.text]
    assert alt and all(s.kind == "alt-text" and picture_shas(s.picture) == BOTH for s in alt)
    for surface in extraction.surfaces:
        if not picture_shas(surface.picture):
            assert not any(leak in surface.text for leak in LEAKS), (surface.address, surface.kind)


def _vet(tmp_path, name, mode, decisions):
    return _run(tmp_path, {_file(name): BUILDERS[name]()}, mode=mode,
                decisions=_decide(**decisions) if decisions else None)


def _assert_withheld(members, released):
    assert json.loads(members["manifest.json"])["documents"][0]["released"] is True
    assert CLEAN in released and "picture withheld" in released
    everything = released + "\n" + "\n".join(members.values())
    for leak in LEAKS:
        assert leak not in everything
    assert vetting.WITHHELD_SENTINEL not in everything


def _assert_held(members, released):
    doc = json.loads(members["manifest.json"])["documents"][0]
    assert doc["released"] is False and doc["decision"] == "ASK"
    assert released == "" and members["surfaces.jsonl"] == ""
    everything = "\n".join(members.values())
    for leak in LEAKS:
        assert leak not in everything


# ------------------------------------------------------------------------------------------- the rule, mode by mode
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("mode", ["review", "assist"])
@pytest.mark.parametrize("decisions", [{SHA_A: "clear", SHA_B: "withhold"}, {SHA_A: "withhold", SHA_B: "clear"}])
def test_one_withheld_picture_withholds_the_alt_text(tmp_path, name, mode, decisions):
    _tagged_with_both(tmp_path, name)
    record, members, released = _vet(tmp_path, name, mode, decisions)
    _assert_withheld(members, released)


@pytest.mark.parametrize("name", NAMES)
def test_block_mode_withholds_the_alt_text(tmp_path, name):
    _tagged_with_both(tmp_path, name)
    record, members, released = _vet(tmp_path, name, "block", None)
    _assert_withheld(members, released)
    assert "⟦IMG:1⟧" in released and "⟦IMG:2⟧" in released


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("mode", ["review", "assist"])
def test_one_undecided_picture_holds_the_document_and_the_alt_text(tmp_path, name, mode):
    _tagged_with_both(tmp_path, name)
    record, members, released = _vet(tmp_path, name, mode, {SHA_A: "clear"})
    _assert_held(members, released)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("mode", ["review", "assist"])
def test_every_picture_cleared_releases_the_alt_text_de_identified(tmp_path, name, mode):
    _tagged_with_both(tmp_path, name)
    record, members, released = _vet(tmp_path, name, mode, {SHA_A: "clear", SHA_B: "clear"})
    assert json.loads(members["manifest.json"])["documents"][0]["released"] is True
    assert "at the gate" in released and TITLE in released
    assert "Mara Lindahl" not in released and "⟦P:" in released
    assert "Mara Lindahl" not in "\n".join(members.values())
    assert "IMG:" not in released


# ------------------------------------------------------------------------------------------------- fail closed
def test_text_tagged_with_a_picture_that_is_no_unit_holds_the_document_in_every_mode():
    from themis_shield.formats.base import Surface
    extraction = Extraction("docx")
    extraction.add_picture(SHA_A, len(PIC_A), "word/media/a.png")
    extraction.surfaces.append(Surface("document drawing descr", ALT, "alt-text", (SHA_A, SHA_B)))
    for applied in ("block", "review"):
        held = vetting._picture_units(extraction, applied, _decide(**{SHA_A: "clear"}))[3]
        assert "ASK:picture-held:undecided" in held


def test_a_surface_of_several_pictures_crosses_the_pdf_child_boundary():
    from themis_shield.formats import pdf_child
    from themis_shield.formats.base import FormatError
    assert pdf_child._sha([[SHA_A, SHA_B]]) == (SHA_A, SHA_B)
    assert pdf_child._sha([SHA_A]) == SHA_A and pdf_child._sha([None]) is None
    for bad in ([[SHA_A, None]], [[SHA_A, "x"]], [[SHA_A, [SHA_B]]]):
        with pytest.raises(FormatError):
            pdf_child._sha(bad)
