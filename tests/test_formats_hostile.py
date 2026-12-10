"""File adapters against hostile or unusual files (candidate 0.6 release review, 07/12/2026).

Each test is one finding of the review: a file that crashed the caller, a defence that could be walked around, or a
part of a package that was neither read nor held (so its content would have left unseen). Every file is built here,
from scratch, with invented values only.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import struct
import time
import zipfile
from pathlib import Path

import pytest

from themis_shield.formats import FormatError, Limits, extract
from themis_shield.formats import ocr

CT = '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
PKG = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
DOC = f'<w:document {W}><w:body><w:p><w:r><w:t>Agenda for the meeting.</w:t></w:r></w:p></w:body></w:document>'


def _zip(path: Path, parts: dict) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


def _docx(path: Path, **extra) -> Path:
    return _zip(path, {"[Content_Types].xml": CT, "word/document.xml": DOC, **extra})


def _texts(extraction) -> str:
    return "\n".join(f"{s.address} :: {s.text}" for s in extraction.surfaces)


def _xlsx(path: Path, sheet: str, **extra) -> Path:
    return _zip(path, {
        "[Content_Types].xml": CT,
        "xl/workbook.xml": f'<workbook {S} {R}><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships {PKG}><Relationship Id="rId1" Target="worksheets/sheet1.xml" '
                                      'Type="x"/></Relationships>',
        "xl/worksheets/sheet1.xml": sheet,
        **extra,
    })


# ---------------------------------------------------------------------------------------------------------------- XML
def test_utf16_xml_cannot_walk_around_the_declaration_refusal(tmp_path):
    doc = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a [<!ENTITY e "Expanded Value">]><a>&e;</a>'
    path = tmp_path / "f.xml"
    path.write_bytes(doc.encode("utf-16"))
    with pytest.raises(FormatError, match="xml-declarations"):
        extract(path)
    # The same inside a Word package: the document part is refused, so the file is refused.
    _docx(tmp_path / "f.docx", **{"word/document.xml": doc.replace("<a>&e;</a>", DOC).encode("utf-16")})
    with pytest.raises(FormatError):
        extract(tmp_path / "f.docx")


def test_deep_xml_is_held_not_a_crash(tmp_path):
    path = tmp_path / "deep.xml"
    path.write_text("<a>" * 100 + "Mara Lindahl" + "</a>" * 100, encoding="utf-8")
    result = extract(path)                           # deeper than the walk (64): held
    assert any(u.reason == "too-deep" for u in result.unreadable)
    path.write_text("<a>" * 5000 + "Mara Lindahl" + "</a>" * 5000, encoding="utf-8")
    with pytest.raises(FormatError, match="too-deep"):  # deeper than any part may be (256): refused (R2-03)
        extract(path)


# --------------------------------------------------------------------------------------------------------------- JSON
def test_json_deeper_than_the_parser_is_refused_not_a_crash(tmp_path):
    path = tmp_path / "deep.json"
    path.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
    with pytest.raises(FormatError, match="too-deep"):
        extract(path)
    lines = tmp_path / "deep.jsonl"
    lines.write_text('{"name": "Mara Lindahl"}\n' + "[" * 200_000 + "]" * 200_000 + "\n", encoding="utf-8")
    result = extract(lines)
    assert "Mara Lindahl" in _texts(result)
    assert any(u.reason == "too-deep" for u in result.unreadable)


# ---------------------------------------------------------------------------------------------------------------- zip
def test_a_zip_member_larger_than_its_header_says_is_refused(tmp_path):
    path = _docx(tmp_path / "liar.docx")
    data = bytearray(path.read_bytes())
    real = len(DOC.encode())
    # Shrink the declared uncompressed size of word/document.xml in its local and central headers.
    for signature, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        start = 0
        while (start := data.find(signature, start)) != -1:
            name_offset = 30 if signature == b"PK\x03\x04" else 46
            name_length = struct.unpack_from("<H", data, start + (26 if signature == b"PK\x03\x04" else 28))[0]
            name = bytes(data[start + name_offset:start + name_offset + name_length])
            if name == b"word/document.xml":
                assert struct.unpack_from("<I", data, start + offset)[0] == real
                struct.pack_into("<I", data, start + offset, 20)
            start += 4
    path.write_bytes(bytes(data))
    with pytest.raises(FormatError):           # CRC error part-way through: a refusal, never a crash or a pass
        extract(path)


def test_any_unexpected_adapter_error_is_a_refusal(tmp_path, monkeypatch):
    import themis_shield.formats as formats
    path = tmp_path / "a.txt"
    path.write_text("hello", encoding="utf-8")

    def boom(_path, _limits):
        raise RuntimeError("Mara Lindahl")      # an adapter's message never leaks into the reason

    monkeypatch.setattr(formats, "_adapters", lambda: {"text": boom})
    with pytest.raises(FormatError) as error:
        extract(path)
    assert str(error.value) == "adapter-error"


# -------------------------------------------------------------------------------------------------------------- Excel
def test_hidden_column_range_cannot_exhaust_memory(tmp_path):
    sheet = (f'<worksheet {S}><cols><col min="1" max="2000000000" hidden="1"/></cols><sheetData>'
             '<row r="1"><c r="B1" t="inlineStr"><is><t>Mara Lindahl</t></is></c></row></sheetData></worksheet>')
    path = _xlsx(tmp_path / "cols.xlsx", sheet)
    started = time.perf_counter()
    result = extract(path)
    assert time.perf_counter() - started < 5
    assert "Mara Lindahl (hidden)" in _texts(result)
    bad = sheet.replace('min="1"', 'min="x"')
    assert "Mara Lindahl" in _texts(extract(_xlsx(tmp_path / "bad.xlsx", bad)))


def test_cell_limit_holds_once_per_sheet(tmp_path):
    rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c><c r="B{i}"><v>{i}</v></c></row>' for i in range(1, 50))
    path = _xlsx(tmp_path / "many.xlsx", f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>")
    result = extract(path, Limits(max_cells=10))
    assert [u.reason for u in result.unreadable].count("over-limit") == 1


def test_pivot_cache_records_are_read(tmp_path):
    # A pivot table keeps a full copy of its source rows, even after the source sheet is deleted.
    records = ('<pivotCacheRecords xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
               '<r><s v="Mara Lindahl"/><n v="0491570157"/></r></pivotCacheRecords>')
    path = _xlsx(tmp_path / "pivot.xlsx", f"<worksheet {S}><sheetData/></worksheet>",
                 **{"xl/pivotCache/pivotCacheRecords1.xml": records})
    text = _texts(extract(path))
    assert "part xl/pivotCache/pivotCacheRecords1.xml :: Mara Lindahl" in text


# --------------------------------------------------------------------------------------------------------------- Word
def test_word_parts_no_one_reads_are_read_or_held(tmp_path):
    settings = f'<w:settings {W}><w:docVars><w:docVar w:name="Client" w:val="Mara Lindahl"/></w:docVars></w:settings>'
    rels = (f'<Relationships {PKG}><Relationship Id="rId9" Type="hyperlink" Target="mailto:mara@example.org" '
            'TargetMode="External"/></Relationships>')
    path = _docx(tmp_path / "parts.docx", **{
        "word/settings.xml": settings,
        "word/_rels/document.xml.rels": rels,
        "customXml/item1.xml": "<root><Owner>Ravi Example</Owner></root>",
        "word/fonts/font1.odttf": b"\x00\x01binary font",
        "word/glossary/document.xml": f'<w:document {W}><w:body><w:p><w:r><w:t>Signed: Ana Example</w:t></w:r>'
                                      '</w:p></w:body></w:document>',
        "word/vbaData.unknown": b"\x00\x01\x02",
        "word/styles.xml": f'<w:styles {W}><w:style w:styleId="Heading1"/></w:styles>',
    })
    result = extract(path)
    text = _texts(result)
    for value in ("Mara Lindahl", "mailto:mara@example.org", "Ravi Example", "Signed: Ana Example"):
        assert value in text, value
    reasons = {u.address: u.reason for u in result.unreadable}
    assert reasons == {"word/vbaData.unknown": "unknown-part"}       # fonts and styles are structural
    assert "Heading1" not in text


def test_legacy_vml_that_is_not_well_formed_is_still_read(tmp_path):
    vml = '<xml><v:shape><x:ClientData><x:Note/></x:ClientData><div>Call Mara Lindahl<br></div></v:shape></xml>'
    path = _xlsx(tmp_path / "vml.xlsx", f"<worksheet {S}><sheetData/></worksheet>",
                 **{"xl/drawings/vmlDrawing1.vml": vml})
    assert "Call Mara Lindahl" in _texts(extract(path))


# -------------------------------------------------------------------------------------------------------- OpenDocument
def test_odt_tracked_change_author_and_settings_are_read(tmp_path):
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/"')
    content = (f'<office:document-content {ns}><office:body><office:text><text:tracked-changes>'
               '<text:changed-region><text:deletion><office:change-info><dc:creator>Ravi Example</dc:creator>'
               '</office:change-info></text:deletion></text:changed-region></text:tracked-changes>'
               '<text:p>Minutes.</text:p></office:text></office:body></office:document-content>')
    settings = ('<office:document-settings xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0">'
                '<config>Printer of Mara Lindahl</config></office:document-settings>')
    path = tmp_path / "t.odt"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        z.writestr("settings.xml", settings)
        z.writestr("META-INF/manifest.xml", "<manifest/>")
        z.writestr("Thumbnails/thumbnail.png", b"\x89PNG")
    result = extract(path)
    text = _texts(result)
    assert "tracked change author :: Ravi Example" in text and "Printer of Mara Lindahl" in text
    assert not result.unreadable


# ----------------------------------------------------------------------------------------------------------- Power BI
def test_power_bi_query_package_bomb_is_held(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Formulas/Section1.m", "a" * (8 * 1024 * 1024))     # 8 MB of one letter: ratio far over 200
    blob = struct.pack("<II", 0, len(inner.getvalue())) + inner.getvalue()
    path = _zip(tmp_path / "r.pbit", {"DataMashup": blob, "Report/Layout": json.dumps({"sections": []})})
    result = extract(path)
    assert any(u.reason == "unreadable-query-package" for u in result.unreadable)
    assert "aaaa" not in _texts(result)


# ------------------------------------------------------------------------------------------------------------- SQLite
def test_sqlite_generated_column_cannot_allocate_without_bound(tmp_path):
    path = tmp_path / "gen.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, "
                "big BLOB GENERATED ALWAYS AS (zeroblob(900000000)) VIRTUAL)")
    con.execute("INSERT INTO t (name) VALUES ('Mara Lindahl')")
    con.commit()
    con.close()
    result = extract(path)
    # Review 2 (R2-09, R2-19): a VIRTUAL generated column is never computed; its expression is read as text.
    text = _texts(result)
    assert "table t row 1 :: id: 1 | name: Mara Lindahl" in text and "zeroblob(900000000)" in text
    assert not result.unreadable
    # sqlite_sequence (AUTOINCREMENT) is read like any table, not skipped.
    assert "table sqlite_sequence row 1" in text


# ------------------------------------------------------------------------------------------------- pictures and PDFs
needs_ocr = pytest.mark.skipif(ocr.available() is not None, reason="OCR extras not installed")


@needs_ocr
def test_picture_over_the_pixel_limit_is_held_before_decoding(tmp_path):
    from PIL import Image
    path = tmp_path / "big.png"
    Image.new("1", (400, 300), 1).save(path)
    result = extract(path, Limits(max_image_pixels=100_000))
    assert [u.reason for u in result.unreadable] == ["image-too-large"]


def _pdf(path: Path, pages: int, box: str = "0 0 612 792", xfa: bytes | None = None) -> Path:
    kids = " ".join(f"{3 + i} 0 R" for i in range(pages))
    form = f" /AcroForm << /Fields [] /XFA {3 + pages} 0 R >>" if xfa is not None else ""
    objects = [f"<< /Type /Catalog /Pages 2 0 R{form} >>".encode(),
               f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode()]
    objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [{box}] >>".encode() for _ in range(pages)]
    if xfa is not None:
        objects.append(b"<< /Length %d >>\nstream\n" % len(xfa) + xfa + b"\nendstream")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


@needs_ocr
@pytest.mark.capped_child_ocr
def test_pdf_page_too_large_to_render_is_held_and_pages_are_capped(tmp_path):
    result = extract(_pdf(tmp_path / "huge.pdf", 1, "0 0 14400 14400"))
    assert [u.reason for u in result.unreadable] == ["page-too-large"]
    result = extract(_pdf(tmp_path / "many.pdf", 3), Limits(max_pdf_pages=1))
    assert any(u.address == "pages 2 to 3" and u.reason == "over-limit" for u in result.unreadable)


@needs_ocr
@pytest.mark.capped_child_ocr
def test_pdf_xfa_form_is_held(tmp_path):
    # PDFium shows an XFA form's pages as a placeholder; the fields and their data live in the XFA stream.
    data = (b'<xdp:xdp xmlns:xdp="http://ns.adobe.com/xdp/"><template/><xfa:datasets '
            b'xmlns:xfa="http://www.xfa.org/schema/xfa-data/1.0/"><xfa:data><Name>Mara Lindahl</Name></xfa:data>'
            b'</xfa:datasets></xdp:xdp>')
    result = extract(_pdf(tmp_path / "form.pdf", 1, xfa=data))
    assert any(u.reason == "xfa-form" for u in result.unreadable)
    assert not any(u.reason == "xfa-form" for u in extract(_pdf(tmp_path / "plain.pdf", 1)).unreadable)


# ------------------------------------------------------------------------------------------------------------ vetting
def test_vet_never_follows_a_link_out_of_the_release_folder(tmp_path):
    from themis_shield.vetting import read_release
    secret = tmp_path / "outside.txt"
    secret.write_text("Mara Lindahl 0491 570 157", encoding="utf-8")
    release = tmp_path / "rel"
    release.mkdir()
    (release / "a.txt").write_text("Agenda.", encoding="utf-8")
    try:
        os.symlink(secret, release / "b.txt")
    except (OSError, NotImplementedError):
        pytest.skip("this account cannot create symbolic links")
    assert read_release(release) == [("a.txt", "Agenda.", ()), ("b.txt", None, ("link-outside-release",))]


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are a Windows feature")
def test_vet_never_reads_through_a_junction_out_of_the_release_folder(tmp_path):
    import _winapi
    from themis_shield.vetting import read_release
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("Mara Lindahl 0491 570 157", encoding="utf-8")
    release = tmp_path / "rel"
    release.mkdir()
    (release / "a.txt").write_text("Agenda.", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(release / "linked"))   # no admin right needed, unlike a symlink
    items = read_release(release)
    assert all(text is None or "Mara" not in text for _, text, _ in items)
    # The junction itself is reported and never entered (review 2, R2-18), not the files behind it.
    assert items == [("a.txt", "Agenda.", ()), ("linked", None, ("link-outside-release",))]


def test_odf_mimetype_is_bounded_before_it_is_read(tmp_path):
    # detect_format reads the mimetype member before open_zip's limits run: a huge one must not be read.
    path = tmp_path / "bomb.odt"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", b"application/vnd.oasis.opendocument.text" + b" " * (4 * 1024 * 1024))
        z.writestr("content.xml", "<x/>")
    with pytest.raises(FormatError, match="extension-mismatch"):
        extract(path)


# ---------------------------------------------------------------------------------- memory bounds (07/12/2026)
# A run of the pre-fix hidden-column test reached 67.6 GB of commit on the shared laptop. These limits keep any one
# file's extraction bounded; they are tested with small limits here, and measured at the defaults under a 2 GB job
# memory cap (C:/dev/themis-work/candidate-0.6/tools/jobcap.py).
def test_a_part_over_the_parsed_limit_is_refused_before_it_is_parsed(tmp_path):
    body = "".join(f"<w:p><w:r><w:t>Paragraph {i}</w:t></w:r></w:p>" for i in range(200))
    path = _docx(tmp_path / "big.docx", **{"word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"})
    assert extract(path).surfaces                                  # fine at the default limit
    with pytest.raises(FormatError, match="part-too-large"):
        extract(path, Limits(max_parsed_bytes=2_000))


# ------------------------------------------------------------------------------ streamed parts (DD-44, 07/12/2026)
def test_sheets_shared_strings_and_other_parts_are_streamed_past_the_parsed_limit(tmp_path):
    rows = "".join(f'<row r="{i}"><c r="A{i}" t="s"><v>{i % 3}</v></c><c r="B{i}"><v>{i}</v></c></row>'
                   for i in range(1, 400))
    strings = ('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
               + "".join(f"<si><t>Person {i}</t></si>" for i in range(3)) + "</sst>")
    records = ('<pivotCacheRecords xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
               + "".join(f'<r><s v="Mara Lindahl {i}"/></r>' for i in range(300)) + "</pivotCacheRecords>")
    path = _xlsx(tmp_path / "big.xlsx", f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>",
                 **{"xl/sharedStrings.xml": strings, "xl/pivotCache/pivotCacheRecords1.xml": records})
    small = Limits(max_parsed_bytes=2_000)                          # every one of the three parts is larger
    text = _texts(extract(path, small))
    assert 'sheet "Data"!row 399 :: A399 Person 1: Person 0 | B399 1: 399' in text
    assert "Mara Lindahl 299" in text
    assert text == _texts(extract(path))                           # the same result at the default limits


def test_a_streamed_sheet_still_refuses_declarations_and_bounds_text(tmp_path):
    doc = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a [<!ENTITY e "x">]>' + f"<worksheet {S}><sheetData/></worksheet>"
    with pytest.raises(FormatError, match="xml-declarations"):
        extract(_xlsx(tmp_path / "decl.xlsx", doc.encode("utf-16")))
    row = "".join(f'<c r="A{i}" t="inlineStr"><is><t>{"x" * 50}</t></is></c>' for i in range(1, 100))
    path = _xlsx(tmp_path / "wide.xlsx", f'<worksheet {S}><sheetData><row r="1">{row}</row></sheetData></worksheet>')
    with pytest.raises(FormatError, match="too-much-text"):          # one row cannot grow past the bound
        extract(path, Limits(max_text_chars=1_000))
    strings = ('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
               + "".join(f"<si><t>{'y' * 50}</t></si>" for i in range(100)) + "</sst>")
    path = _xlsx(tmp_path / "sst.xlsx", f"<worksheet {S}><sheetData/></worksheet>", **{"xl/sharedStrings.xml": strings})
    with pytest.raises(FormatError, match="too-much-text"):
        extract(path, Limits(max_text_chars=1_000))


def test_a_text_file_over_the_parsed_limit_is_refused(tmp_path):
    for name in ("a.txt", "a.csv", "a.json", "a.xml"):
        path = tmp_path / name
        path.write_text('{"a": "' + "x" * 5_000 + '"}' if name.endswith("json") else
                        "<a>" + "x" * 5_000 + "</a>" if name.endswith("xml") else "x" * 5_000, encoding="utf-8")
        assert extract(path).surfaces
        with pytest.raises(FormatError, match="text-too-large"):
            extract(path, Limits(max_parsed_bytes=1_000))


def test_text_and_surface_totals_stop_extraction_early(tmp_path, monkeypatch):
    from themis_shield.formats import base
    path = tmp_path / "rows.csv"
    path.write_text("name\n" + "".join(f"Person {i}\n" for i in range(10_000)), encoding="utf-8")
    added = []
    original = base.Extraction.add

    def counting(self, *args, **kwargs):
        added.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(base.Extraction, "add", counting)
    with pytest.raises(FormatError, match="too-many-surfaces"):
        extract(path, Limits(max_surfaces=100))
    assert len(added) <= 102                       # stopped at the limit, not after reading all 10,000 rows
    added.clear()
    with pytest.raises(FormatError, match="too-much-text"):
        extract(path, Limits(max_text_chars=500))
    assert len(added) < 100


def test_power_bi_query_over_the_parsed_limit_is_held(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_STORED) as z:
        z.writestr("Formulas/Section1.m", "let Source = 1 in Source " * 200)
    blob = struct.pack("<II", 0, len(inner.getvalue())) + inner.getvalue()
    path = _zip(tmp_path / "q.pbit", {"DataMashup": blob})
    assert "Power Query" in _texts(extract(path))
    result = extract(path, Limits(max_parsed_bytes=1_000))
    assert any(u.reason == "unreadable-query-package" for u in result.unreadable)
