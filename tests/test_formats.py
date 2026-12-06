"""File adapters (docs/FORMATS.md). Every file is built here, from scratch, with invented values only.

The cases that matter most are the ones a body-only reader would release: personal data only in a comment, only in
the author property, only on a hidden sheet, only in speaker notes, only in a deleted SQLite row, only in a Power BI
filter value. Each must appear as a surface or hold the file.
"""

from __future__ import annotations

import io
import json
import sqlite3
import struct
import zipfile
from pathlib import Path

import pytest

from themis_shield.formats import FormatError, Limits, extract, render

CT = '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CORE = ('<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>{creator}</dc:creator>'
        '<cp:lastModifiedBy>{modified}</cp:lastModifiedBy></cp:coreProperties>')


def _zip(path: Path, parts: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


def _texts(extraction) -> str:
    return "\n".join(f"{s.address} :: {s.text}" for s in extraction.surfaces)


# ------------------------------------------------------------------------------------------------------- text family
def test_csv_keeps_column_names_and_header(tmp_path):
    p = tmp_path / "staff.csv"
    p.write_text("Name,Email,Notes\nJane Okafor,jane@example.org,on parole\n", encoding="utf-8")
    e = extract(p)
    assert "row 2" in _texts(e) and "Email: jane@example.org" in _texts(e) and "Notes: on parole" in _texts(e)
    assert any(s.kind == "schema" for s in e.surfaces) and e.complete


def test_json_keys_values_and_nested_json(tmp_path):
    p = tmp_path / "export.json"
    p.write_text(json.dumps({"jane.doe@example.org": {"phone": 491570156, "note": json.dumps({"hiv": "positive"})}}))
    t = _texts(extract(p))
    assert "jane.doe@example.org" in t and "491570156" in t and "positive" in t


def test_xml_refuses_entity_declarations(tmp_path):
    p = tmp_path / "bomb.xml"
    p.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
    with pytest.raises(FormatError, match="xml-declarations"):
        extract(p)


def test_extension_must_match_bytes(tmp_path):
    p = tmp_path / "notes.txt"
    _zip(p, {"a.txt": "x"})
    with pytest.raises(FormatError, match="extension-mismatch"):
        extract(p)
    q = tmp_path / "data.csv"
    q.write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)
    with pytest.raises(FormatError, match="extension-mismatch"):
        extract(q)


@pytest.mark.parametrize("name,reason", [("x.gdoc", "google-shortcut-export-first"),
                                          ("x.pdf", "extension-mismatch"),          # not a PDF inside
                                          ("x.doc", "legacy-binary-office")])
def test_refused_formats_say_why(tmp_path, name, reason):
    p = tmp_path / name
    p.write_text('{"url": "https://docs.google.com/document/d/abc"}')
    with pytest.raises(FormatError, match=reason):
        extract(p)


def test_file_name_is_a_surface(tmp_path):
    p = tmp_path / "okafor_dana_rehab_2026.txt"
    p.write_text("nothing here")
    assert extract(p).surfaces[0].text == "okafor_dana_rehab_2026.txt"


# --------------------------------------------------------------------------------------------------------------- docx
def _docx(path, body_xml, extra=None, creator="", modified=""):
    parts = {"[Content_Types].xml": CT, "word/document.xml": f'<w:document {W_NS}><w:body>{body_xml}</w:body></w:document>',
             "docProps/core.xml": CORE.format(creator=creator, modified=modified)}
    parts.update(extra or {})
    return _zip(path, parts)


def test_docx_author_only(tmp_path):
    e = extract(_docx(tmp_path / "memo.docx", "<w:p><w:r><w:t>Roster attached.</w:t></w:r></w:p>",
                      creator="Priya Naidoo", modified="Tom Hale"))
    t = _texts(e)
    assert "Priya Naidoo" in t and "Tom Hale" in t and e.complete


def test_docx_comment_and_tracked_change_and_author(tmp_path):
    body = ('<w:p><w:ins w:author="Sam Rivera"><w:r><w:t>approved</w:t></w:r></w:ins>'
            '<w:del w:author="Sam Rivera"><w:r><w:delText>after her AVO hearing</w:delText></w:r></w:del></w:p>')
    comments = (f'<w:comments {W_NS}><w:comment w:author="Lee Chan" w:id="1"><w:p><w:r><w:t>She is staying at '
                'the refuge</w:t></w:r></w:p></w:comment></w:comments>')
    t = _texts(extract(_docx(tmp_path / "c.docx", body, {"word/comments.xml": comments})))
    assert "after her AVO hearing" in t and "Sam Rivera" in t and "staying at the refuge" in t and "Lee Chan" in t


def test_docx_header_and_text_box_not_duplicated(tmp_path):
    body = ('<w:p><w:r><w:t>Outer </w:t></w:r><w:r><w:txbxContent><w:p><w:r><w:t>inside box</w:t></w:r></w:p>'
            '</w:txbxContent></w:r></w:p>')
    header = f'<w:hdr {W_NS}><w:p><w:r><w:t>Prepared by Jo Bloggs</w:t></w:r></w:p></w:hdr>'
    e = extract(_docx(tmp_path / "h.docx", body, {"word/header1.xml": header}))
    t = _texts(e)
    assert t.count("inside box") == 1 and "Prepared by Jo Bloggs" in t


def test_docx_with_image_is_held(tmp_path):
    e = extract(_docx(tmp_path / "i.docx", "<w:p/>", {"word/media/image1.png": b"\x89PNG"}))
    # a broken picture is still held; a readable one is OCR'd and still held (the picture itself is not checked)
    assert not e.complete and e.unreadable[0].reason in ("image-not-decodable", "picture-not-checked",
                                                          "ocr-unavailable") and "parts not read" in render(e)


# --------------------------------------------------------------------------------------------------------------- xlsx
S_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _xlsx(path, sheets, comments=None):
    wb_sheets, rels, parts = [], [], {"[Content_Types].xml": CT}
    for i, (name, state, rows) in enumerate(sheets, start=1):
        st = f' state="{state}"' if state else ""
        wb_sheets.append(f'<sheet name="{name}" sheetId="{i}"{st} r:id="rId{i}"/>')
        rels.append(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml" Type="x"/>')
        xml_rows = "".join(f'<row r="{r}">' + "".join(
            f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>' for ref, v in cells) + "</row>"
            for r, cells in rows)
        parts[f"xl/worksheets/sheet{i}.xml"] = f"<worksheet {S_NS}><sheetData>{xml_rows}</sheetData></worksheet>"
    parts["xl/workbook.xml"] = f'<workbook {S_NS} {R_NS}><sheets>{"".join(wb_sheets)}</sheets></workbook>'
    parts["xl/_rels/workbook.xml.rels"] = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                                           f'relationships">{"".join(rels)}</Relationships>')
    if comments:
        parts["xl/worksheets/_rels/sheet1.xml.rels"] = (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="c1" Target="../comments1.xml" Type="x"/></Relationships>')
        parts["xl/comments1.xml"] = (f'<comments {S_NS}><authors><author>{comments[0]}</author></authors>'
                                     f'<commentList><comment ref="A2" authorId="0"><text><t>{comments[1]}</t></text>'
                                     '</comment></commentList></comments>')
    return _zip(path, parts)


def test_xlsx_hidden_sheet_header_and_comment(tmp_path):
    e = extract(_xlsx(tmp_path / "pay.xlsx", [
        ("Summary", None, [(1, [("A1", "Total")])]),
        ("Raw", "veryHidden", [(1, [("A1", "Name"), ("B1", "Union")]), (2, [("A2", "Mia Tran"), ("B2", "delegate")])]),
    ], comments=("Ola Berg", "check her sick leave")))
    t = _texts(e)
    assert "veryHidden" in t and "A2 Name: Mia Tran" in t and "B2 Union: delegate" in t
    assert "Ola Berg" in t and "check her sick leave" in t


# --------------------------------------------------------------------------------------------------------------- pptx
def test_pptx_speaker_notes_only(tmp_path):
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    p = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    rel = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'
    parts = {
        "[Content_Types].xml": CT,
        "ppt/presentation.xml": f'<p:presentation {p} {R_NS}><p:sldIdLst><p:sldId id="256" r:id="rId1"/>'
                                '</p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": rel.format('<Relationship Id="rId1" Target="slides/slide1.xml"/>'),
        "ppt/slides/slide1.xml": f'<p:sld {p} {a}><a:p><a:r><a:t>Q3 results</a:t></a:r></a:p></p:sld>',
        "ppt/slides/_rels/slide1.xml.rels": rel.format(
            '<Relationship Id="n" Target="../notesSlides/notesSlide1.xml"/>'),
        "ppt/notesSlides/notesSlide1.xml": f'<p:notes {p} {a}><a:p><a:r><a:t>Mention that Dev Patel is off on '
                                           'stress leave</a:t></a:r></a:p></p:notes>',
    }
    e = extract(_zip(tmp_path / "deck.pptx", parts))
    notes = [s for s in e.surfaces if s.kind == "note"]
    assert notes and "Dev Patel is off on stress leave" in notes[0].text


# -------------------------------------------------------------------------------------------------------- OpenDocument
def test_odt_annotation_and_creator(tmp_path):
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/"')
    content = (f'<office:document-content {ns}><office:body><office:text><text:p>Draft roster'
               '<office:annotation><dc:creator>Kim Lee</dc:creator><text:p>he is back from rehab</text:p>'
               '</office:annotation></text:p></office:text></office:body></office:document-content>')
    meta = (f'<office:document-meta {ns} xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0">'
            '<office:meta><meta:initial-creator>Ana Silva</meta:initial-creator></office:meta></office:document-meta>')
    p = _zip(tmp_path / "d.odt", {"mimetype": "application/vnd.oasis.opendocument.text", "content.xml": content,
                                  "meta.xml": meta})
    t = _texts(extract(p))
    assert "he is back from rehab" in t and "Kim Lee" in t and "Ana Silva" in t


# ------------------------------------------------------------------------------------------------------------- SQLite
def test_sqlite_rows_schema_blob_and_deleted_rows(tmp_path):
    p = tmp_path / "app.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE people (id INTEGER, full_name TEXT, notes TEXT, vec BLOB)")
    con.execute("INSERT INTO people VALUES (1, 'Rua Kahu', 'on methadone program', x'0102')")
    con.executemany("INSERT INTO people VALUES (?, ?, ?, NULL)", [(i, f"person {i}", "x" * 3000) for i in range(2, 60)])
    con.commit()
    con.execute("DELETE FROM people WHERE id > 1")
    con.commit()
    con.close()
    e = extract(p)
    t = _texts(e)
    assert "full_name: Rua Kahu" in t and "on methadone program" in t and "full_name" in t
    reasons = {u.reason for u in e.unreadable}
    assert "blob" in reasons and "residue-deleted-data" in reasons and not e.complete


def test_sqlite_fts_index_held_and_content_marked_copy(tmp_path):
    p = tmp_path / "mem.sqlite"
    con = sqlite3.connect(p)
    con.execute("CREATE VIRTUAL TABLE notes USING fts5(body)")
    con.execute("INSERT INTO notes VALUES ('Jade Wu disclosed a cancer diagnosis')")
    con.commit()
    con.close()
    e = extract(p)
    copies = [s for s in e.surfaces if s.kind == "copy"]
    assert copies and "cancer diagnosis" in copies[0].text
    assert any(u.reason == "fts-index" for u in e.unreadable)


def test_sqlite_is_not_modified(tmp_path):
    p = tmp_path / "x.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (a TEXT)")
    con.execute("INSERT INTO t VALUES ('Leo Park')")
    con.commit()
    con.close()
    before = p.read_bytes()
    extract(p)
    assert p.read_bytes() == before and not (tmp_path / "x.db-wal").exists()


# ----------------------------------------------------------------------------------------------------------- Power BI
def test_pbix_filter_value_query_and_data_model_held(tmp_path):
    visual = json.dumps({"title": "Sick leave", "filters": [{"Values": ["Jane Doe"]}]})
    layout = json.dumps({"sections": [{"displayName": "HR", "visualContainers": [{"config": visual}]}]})
    m_zip = io.BytesIO()
    with zipfile.ZipFile(m_zip, "w") as z:
        z.writestr("Formulas/Section1.m", 'Source = Excel.Workbook(File.Contents("C:\\Users\\jdoe\\hr.xlsx"))')
    inner = m_zip.getvalue()
    mashup = struct.pack("<II", 0, len(inner)) + inner
    p = _zip(tmp_path / "hr.pbix", {"Report/Layout": layout.encode("utf-16-le"), "DataMashup": mashup,
                                    "DataModel": b"\x00" * 64})
    e = extract(p)
    t = _texts(e)
    assert "Jane Doe" in t and "jdoe" in t and any(u.reason == "data-model" for u in e.unreadable)


# ---------------------------------------------------------------------------------------------------------- limits
def test_zip_bomb_ratio_refused(tmp_path):
    p = tmp_path / "bomb.docx"
    _docx(p, "<w:p/>", {"word/big.xml": "a" * (3 * 1024 * 1024)})
    with pytest.raises(FormatError, match="zip-ratio"):
        extract(p, Limits(max_ratio=10))


def test_ocr_device_cpu_keeps_ocr_off_directml(monkeypatch):
    from themis_shield.formats import ocr
    providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    assert ocr.use_gpu(providers) is True
    assert ocr.use_gpu(["CPUExecutionProvider"]) is False
    monkeypatch.setenv(ocr.OCR_DEVICE_ENV, " CPU ")
    assert ocr.use_gpu(providers) is False
    monkeypatch.setenv(ocr.OCR_DEVICE_ENV, "auto")
    assert ocr.use_gpu(providers) is True
