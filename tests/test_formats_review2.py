"""File adapters: the second, independent release review (07/12/2026, themis-work/candidate-0.6/review2/REVIEW2.md).

One test per finding fixed (R2-NN in the name). Every file is built here from invented values. Run these, like every
hostile-input test, inside a memory cap (themis-work/candidate-0.6/tools/jobcap.py).
"""

from __future__ import annotations

import io
import os
import re
import sqlite3
import struct
import time
import zipfile
from pathlib import Path

import pytest

from themis_shield.formats import FormatError, Limits, extract

CT = '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
PKG = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
ODF = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
       'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/" '
       'xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0"')
PHONE = re.compile(r"(?<!\w)04\d\d \d\d\d \d\d\d(?!\w)")


def _zip(path: Path, parts: dict) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


def _doc(body: str) -> str:
    return f"<w:document {W}><w:body>{body}</w:body></w:document>"


def _docx(path: Path, body: str = "<w:p><w:r><w:t>Agenda.</w:t></w:r></w:p>", **extra) -> Path:
    return _zip(path, {"[Content_Types].xml": CT, "word/document.xml": _doc(body), **extra})


def _xlsx(path: Path, sheet: str, workbook_extra: str = "", sheets: int = 1, **extra) -> Path:
    listing = "".join(f'<sheet name="S{i}" sheetId="{i}" r:id="rId1"/>' for i in range(1, sheets + 1))
    return _zip(path, {
        "[Content_Types].xml": CT,
        "xl/workbook.xml": f"<workbook {S} {R}>{workbook_extra}<sheets>{listing}</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships {PKG}><Relationship Id="rId1" Target="worksheets/sheet1.xml" '
                                      'Type="x"/></Relationships>',
        "xl/worksheets/sheet1.xml": sheet,
        **extra,
    })


def _odt(path: Path, content_body: str, meta: str = "") -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", f"<office:document-content {ODF}><office:body><office:text>{content_body}"
                                  "</office:text></office:body></office:document-content>")
        if meta:
            z.writestr("meta.xml", f"<office:document-meta {ODF}><office:meta>{meta}</office:meta>"
                                   "</office:document-meta>")
    return path


def _texts(extraction) -> str:
    return "\n".join(f"{s.address} :: {s.text}" for s in extraction.surfaces)


# --------------------------------------------------------------------------------------------------------- decoding
def test_r2_01_text_with_a_nul_between_letters_is_never_read_as_text(tmp_path):
    text = "Staff contact: mara.lindahl@example.org, 0412 555 123\n"
    odd = tmp_path / "settings.yaml"
    odd.write_bytes(text.encode("utf-16-le") + b"\x41")             # BOM-less UTF-16 with one stray byte
    with pytest.raises(FormatError, match="text-encoding"):
        extract(odd)
    utf32 = tmp_path / "notes.md"
    utf32.write_bytes(text.encode("utf-32"))                         # FF FE 00 00: not UTF-16
    assert "mara.lindahl@example.org" in _texts(extract(utf32))
    from themis_shield.vetting import read_release
    release = tmp_path / "rel"
    release.mkdir()
    (release / "notes.txt").write_bytes(text.encode("utf-16-le"))   # the plain-text path of themis vet
    assert read_release(release) == [("notes.txt", None, ("text-encoding",))]


def test_r2_07_one_bad_byte_keeps_utf8_and_holds_the_file(tmp_path):
    path = tmp_path / "contact.md"
    path.write_bytes("Kontakt: Åsa Bjørklund\n".encode() * 50 + b"\xff\n")
    result = extract(path)
    assert "Åsa Bjørklund" in _texts(result)
    assert [u.reason for u in result.unreadable] == ["text-encoding-damaged"]


def test_r2_30_a_binary_renamed_to_text_is_refused(tmp_path):
    for head in (b"%PDF-1.7\n", b"\x1f\x8b\x08\x00", b"PK\x03\x04", b"\x89PNG\r\n"):
        path = tmp_path / "notes.log"
        path.write_bytes(head + b"rest of the file")
        with pytest.raises(FormatError):
            extract(path)
    picture = tmp_path / "page.md"
    picture.write_text("![x](data:image/png;base64,iVBORw0KGgo=)", encoding="utf-8")
    assert any(u.reason == "embedded-picture" for u in extract(picture).unreadable)


# ------------------------------------------------------------------------------------------------ time and memory
def test_r2_02_an_unparseable_part_is_read_in_linear_time(tmp_path):
    path = _docx(tmp_path / "lt.docx", **{"word/notes1.xml": "<" * 160_000})
    started = time.perf_counter()
    extract(path)
    assert time.perf_counter() - started < 3                    # 10 s before the fix


def test_r2_03_nesting_past_the_limit_is_refused_quickly(tmp_path):
    body = "<w:p>" * 8000 + "<w:r><w:t>x</w:t></w:r>" + "</w:p>" * 8000
    started = time.perf_counter()
    with pytest.raises(FormatError, match="too-deep"):
        extract(_docx(tmp_path / "deep.docx", body))
    assert time.perf_counter() - started < 3


def test_r2_04_a_sheet_listed_many_times_is_read_once(tmp_path):
    rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c></row>' for i in range(1, 2000))
    path = _xlsx(tmp_path / "rep.xlsx", f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>", sheets=500)
    started = time.perf_counter()
    result = extract(path)
    assert time.perf_counter() - started < 5
    assert [u.reason for u in result.unreadable].count("duplicate-part-reference") == 499


def test_r2_06_the_entry_count_is_checked_before_the_directory_is_built(tmp_path):
    from themis_shield.formats.base import check_zip_directory
    path = _zip(tmp_path / "many.docx", {f"x/{i}.txt": "" for i in range(50)})
    with pytest.raises(FormatError, match="zip-too-many-entries"):
        check_zip_directory(path, Limits(max_zip_entries=10))
    check_zip_directory(path, Limits())


def test_r2_17_hidden_column_lookup_is_not_quadratic(tmp_path):
    cols = "".join(f'<col min="{2 * i}" max="{2 * i}" hidden="1"/>' for i in range(1, 10_001))
    cells = "".join(f'<c r="A{i}"><v>{i}</v></c>' for i in range(1, 10_001))
    sheet = f'<worksheet {S}><cols>{cols}</cols><sheetData><row r="1">{cells}</row></sheetData></worksheet>'
    started = time.perf_counter()
    extract(_xlsx(tmp_path / "cols.xlsx", sheet))
    assert time.perf_counter() - started < 3                    # 3.8 s for 10,000 x 10,000 before the fix


def test_r2_19_sqlite_reading_has_a_time_budget(tmp_path):
    path = tmp_path / "slow.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (name TEXT)")
    con.executemany("INSERT INTO t VALUES (?)", [(f"Person {i}",) for i in range(20_000)])
    con.commit()
    con.close()
    result = extract(path, Limits(max_sql_seconds=0))
    assert any(u.reason == "over-time" for u in result.unreadable)


# ------------------------------------------------------------------------------------- text glued, values hidden
def test_r2_08_odf_breaks_and_word_deletions_keep_values_apart(tmp_path):
    odt = _odt(tmp_path / "t.odt", "<text:p>Mara Lindahl<text:line-break/>0412 555 123<text:tab/>mara@example.org"
                                    "<office:annotation><dc:creator>Ravi Example</dc:creator><text:p>check</text:p>"
                                    "</office:annotation></text:p>")
    text = _texts(extract(odt))
    assert PHONE.search(text) and "Mara Lindahl\n0412 555 123\tmara@example.org" in text
    assert "comment" in [s.kind for s in extract(odt).surfaces]
    body = ('<w:p><w:r><w:t xml:space="preserve">Call </w:t></w:r><w:del w:author="A"><w:r>'
            '<w:delText>0412 555 123</w:delText></w:r></w:del><w:ins w:author="A"><w:r><w:t>0413 666 999</w:t>'
            '</w:r></w:ins><w:r><w:t xml:space="preserve"> today</w:t></w:r></w:p>')
    text = _texts(extract(_docx(tmp_path / "d.docx", body)))
    assert len(PHONE.findall(text)) == 2


# ---------------------------------------------------------------------------------- values the adapters did not take
def test_r2_09_r2_22_sqlite_labels_stay_right_and_decimals_are_kept(tmp_path):
    path = tmp_path / "people.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE people (id INTEGER, note TEXT, shout TEXT GENERATED ALWAYS AS (upper(note)) VIRTUAL, "
                "email TEXT, lat REAL)")
    con.execute("INSERT INTO people (id, note, email, lat) VALUES (1, 'likes tea', 'kofi.boateng@example.org', "
                "-36.354812)")
    con.commit()
    con.close()
    text = _texts(extract(path))
    assert "table people row 1 :: id: 1 | note: likes tea | email: kofi.boateng@example.org | lat: -36.354812" in text


def test_r2_10_modern_powerpoint_comments_and_replies_are_read(tmp_path):
    P = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    P188 = 'xmlns:p188="http://schemas.microsoft.com/office/powerpoint/2018/8/main"'
    comment = (f'<p188:cmLst {P188} {A}><p188:cm id="1" authorId="7"><p188:txBody><a:p><a:r>'
               '<a:t>Ivo Brennan was off sick</a:t></a:r></a:p></p188:txBody><p188:replyLst><p188:reply id="2">'
               '<p188:txBody><a:p><a:r><a:t>He lives at 14 Wattle Lane</a:t></a:r></a:p></p188:txBody>'
               '</p188:reply></p188:replyLst></p188:cm></p188:cmLst>')
    path = _zip(tmp_path / "c.pptx", {
        "[Content_Types].xml": CT,
        "ppt/presentation.xml": f'<p:presentation {P} {R}><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
                                "</p:presentation>",
        "ppt/_rels/presentation.xml.rels": f'<Relationships {PKG}><Relationship Id="rId1" Target="slides/slide1.xml" '
                                          'Type="x"/></Relationships>',
        "ppt/slides/slide1.xml": f"<p:sld {P}/>",
        "ppt/slides/_rels/slide1.xml.rels": f'<Relationships {PKG}><Relationship Id="rId2" '
                                            'Target="../comments/modernComment_1.xml" Type="x"/></Relationships>',
        "ppt/comments/modernComment_1.xml": comment,
        "ppt/authors.xml": f'<p188:authorLst {P188}><p188:author id="7" name="Nils Holm" userId="nils@example.org"/>'
                           "</p188:authorLst>",
    })
    text = _texts(extract(path))
    for value in ("Ivo Brennan was off sick", "14 Wattle Lane", "Nils Holm", "nils@example.org"):
        assert value in text, value


def test_r2_11_excel_values_outside_cells_are_read(tmp_path):
    sheet = (f'<worksheet {S}><sheetData/><dataValidations><dataValidation prompt="Ask Ruth Abara" type="list">'
             '<formula1>"Ruth Abara,Colm Feeney"</formula1></dataValidation></dataValidations>'
             '<headerFooter><oddFooter>&amp;LPrepared by Mirela Popescu</oddFooter></headerFooter></worksheet>')
    strings = f'<sst {S}><si><t>Left behind by Ana Example</t></si></sst>'
    extra = '<fileSharing userName="Tomas Varga"/><customWorkbookViews><customWorkbookView name="Lena Ström - Personal View"/></customWorkbookViews>'
    text = _texts(extract(_xlsx(tmp_path / "x.xlsx", sheet, workbook_extra=extra,
                                **{"xl/sharedStrings.xml": strings})))
    for value in ("Ask Ruth Abara", "Colm Feeney", "Prepared by Mirela Popescu", "Left behind by Ana Example",
                  "Tomas Varga", "Lena Ström"):
        assert value in text, value


def test_r2_13_word_names_in_attributes_and_maths_are_read(tmp_path):
    M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
    body = (f'<w:p {M}><w:pPr><w:rPr><w:rPrChange w:author="Dmitri Volkov"/></w:rPr></w:pPr>'
            '<w:fldSimple w:instr="HYPERLINK &quot;mailto:aroha@example.org&quot;"/>'
            '<w:sdt><w:sdtPr><w:dropDownList><w:listItem w:displayText="Hemi Walker"/></w:dropDownList></w:sdtPr></w:sdt>'
            '<m:oMath><m:r><m:t>Rangi Parata</m:t></m:r></m:oMath></w:p>')
    text = _texts(extract(_docx(tmp_path / "a.docx", body)))
    for value in ("Dmitri Volkov", "mailto:aroha@example.org", "Hemi Walker", "Rangi Parata"):
        assert value in text, value


def test_r2_14_odf_links_and_printed_by_are_read(tmp_path):
    path = _odt(tmp_path / "a.odt", '<text:p>Write to <text:a xlink:href="mailto:wanjiru@example.org">her</text:a>'
                                    "</text:p>", meta="<meta:printed-by>Kenji Watanabe</meta:printed-by>")
    text = _texts(extract(path))
    assert "mailto:wanjiru@example.org" in text and "Kenji Watanabe" in text


def test_r2_15_parts_are_not_skipped_by_name_alone(tmp_path):
    path = _docx(tmp_path / "n.docx", **{
        "customXml/styles.xml": "<root><Owner>Imran Qureshi</Owner></root>",
        "word/theme/header1.xml": f"<w:hdr {W}><w:p><w:r><w:t>Oskar Lund</w:t></w:r></w:p></w:hdr>",
        "docProps/thumbnail.xml": "<x>Beatriz Souza</x>",
    })
    result = extract(path)
    text = _texts(result)
    for value in ("Imran Qureshi", "Oskar Lund", "Beatriz Souza"):     # a "thumbnail" that is XML is read as XML
        assert value in text, value
    fake = _docx(tmp_path / "t.docx", **{"docProps/thumbnail.jpeg": b"not a picture: Beatriz Souza"})
    assert any(u.address == "docProps/thumbnail.jpeg" for u in extract(fake).unreadable)


def test_r2_16_r2_27_duplicate_names_and_folders_with_data_are_refused(tmp_path):
    path = tmp_path / "dup.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("word/document.xml", _doc("<w:p><w:r><w:t>Wanjiru Kamau</w:t></w:r></w:p>"))
        with pytest.warns(UserWarning):
            z.writestr("word/document.xml", _doc("<w:p><w:r><w:t>harmless</w:t></w:r></w:p>"))
    with pytest.raises(FormatError, match="zip-duplicate-name"):
        extract(path)
    folder = _docx(tmp_path / "dir.docx", **{"word/notes/": "Kenji Watanabe"})
    with pytest.raises(FormatError, match="zip-folder-with-data"):
        extract(folder)


def test_r2_20_percent_encoded_link_targets_are_decoded_too(tmp_path):
    rels = (f'<Relationships {PKG}><Relationship Id="rId9" Type="hyperlink" TargetMode="External" '
            'Target="mailto:mara.lindahl%40example.org"/></Relationships>')
    text = _texts(extract(_docx(tmp_path / "l.docx", **{"word/_rels/document.xml.rels": rels})))
    assert "mailto:mara.lindahl@example.org" in text


def test_r2_21_pivot_cache_numbers_and_ids_are_kept(tmp_path):
    records = (f'<pivotCacheRecords {S}><r><n v="123456782"/><s v="PA1234567"/><n v="61412555123"/></r>'
               "</pivotCacheRecords>")
    text = _texts(extract(_xlsx(tmp_path / "p.xlsx", f"<worksheet {S}><sheetData/></worksheet>",
                                **{"xl/pivotCache/pivotCacheRecords1.xml": records})))
    for value in ("123456782", "PA1234567", "61412555123"):
        assert value in text, value


def test_r2_24_other_query_package_members_are_read_or_held(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("Formulas/Section1.m", "let Source = 1 in Source")
        z.writestr("Config/Package.xml", "<Package><Author>Tane Wiremu</Author></Package>")
        z.writestr("Config/blob.bin", b"\x00\x01")
    blob = struct.pack("<II", 0, len(inner.getvalue())) + inner.getvalue()
    result = extract(_zip(tmp_path / "q.pbit", {"DataMashup": blob}))
    assert "Tane Wiremu" in _texts(result)
    assert any(u.reason == "unknown-part" and "blob.bin" in u.address for u in result.unreadable)


def test_r2_25_json_keys_duplicates_and_xml_comments_are_read(tmp_path):
    path = tmp_path / "access.json"
    path.write_text('{"mlindahl": true, "owner": "Anya Sokolova", "owner": "someone else", "rkaur": null}',
                    encoding="utf-8")
    text = _texts(extract(path))
    for value in ("mlindahl", "rkaur", "Anya Sokolova"):
        assert value in text, value
    xml = tmp_path / "c.xml"
    xml.write_text("<a><!-- reviewed by Anya Sokolova --><b>x</b></a>", encoding="utf-8")
    assert "Anya Sokolova" in _texts(extract(xml))


# ------------------------------------------------------------------------------------------------------- themis vet
def _junction(target: Path, link: Path) -> bool:
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return True
    except (ImportError, OSError):
        return False


def test_r2_18_a_junction_back_into_the_release_is_reported_not_walked(tmp_path):
    from themis_shield.vetting import read_release
    release = tmp_path / "rel"
    release.mkdir()
    (release / "a.txt").write_text("Agenda.", encoding="utf-8")
    if not _junction(release, release / "loop"):
        pytest.skip("directory junctions are a Windows feature")
    assert read_release(release) == [("a.txt", "Agenda.", ()), ("loop", None, ("link",))]


def test_r2_28_a_hard_link_is_reported_not_read(tmp_path):
    from themis_shield.vetting import read_release
    outside = tmp_path / "outside.txt"
    outside.write_text("Outside the release: Mara Lindahl", encoding="utf-8")
    release = tmp_path / "rel"
    release.mkdir()
    try:
        os.link(outside, release / "hard.txt")
    except OSError:
        pytest.skip("hard links are not available here")
    assert read_release(release) == [("hard.txt", None, ("hard-link",))]


def test_r2_23_frames_after_the_first_are_held(tmp_path):
    from themis_shield.formats import ocr
    if ocr.available() is not None:
        pytest.skip("OCR extras not installed")
    from PIL import Image
    path = tmp_path / "scan.tif"
    first, second = Image.new("RGB", (200, 80), "white"), Image.new("RGB", (200, 80), "white")
    first.save(path, save_all=True, append_images=[second])
    assert any(u.reason == "picture-frames-not-read" for u in extract(path).unreadable)


# ----------------------------------------------------------------------------------- DEV-DEBT closed overnight 07/12
def _slow_clock(monkeypatch, step: float):
    """time.monotonic as seen by the adapters, advancing ``step`` seconds per call: a slow file without the wait."""
    from themis_shield.formats import base
    now = [1000.0]

    def tick():
        now[0] += step
        return now[0]
    monkeypatch.setattr(base.time, "monotonic", tick)


@pytest.mark.parametrize("name", ["a.docx", "a.csv", "a.json", "a.xlsx", "a.db"])
def test_dd_49_every_format_has_a_time_budget(tmp_path, monkeypatch, name):
    path = tmp_path / name
    if name.endswith(".docx"):
        _docx(path, "".join(f"<w:p><w:r><w:t>Paragraph {i}</w:t></w:r></w:p>" for i in range(50)))
    elif name.endswith(".csv"):
        path.write_text("name\n" + "".join(f"Person {i}\n" for i in range(50)), encoding="utf-8")
    elif name.endswith(".json"):
        path.write_text("[" + ",".join(f'"Person {i}"' for i in range(50)) + "]", encoding="utf-8")
    elif name.endswith(".xlsx"):
        rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c></row>' for i in range(1, 50))
        _xlsx(path, f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>")
    else:
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE t (name TEXT)")
        con.executemany("INSERT INTO t VALUES (?)", [(f"Person {i}",) for i in range(50)])
        con.commit()
        con.close()
    assert extract(path).surfaces                                   # fine with a normal clock
    _slow_clock(monkeypatch, 1.0)                                   # every check costs a "second"
    with pytest.raises(FormatError, match="over-time"):
        extract(path, Limits(max_seconds=20))


@pytest.mark.skipif(os.name != "nt", reason="the held-open guard is Windows-only; elsewhere a swap is only seen")
def test_dd_51_a_release_file_cannot_be_swapped_while_it_is_read(tmp_path, monkeypatch):
    import themis_shield.formats as formats
    from themis_shield.vetting import read_release
    release = tmp_path / "rel"
    release.mkdir()
    (release / "report.bin").write_bytes(b"\x00\x01 data")
    (release / "notes.txt").write_text("Agenda.", encoding="utf-8")
    attempts = []

    def swap_then_fail(path, *args, **kwargs):
        # Another process tries to put something else (a link to ~/.ssh, say) in the file's place mid-read.
        try:
            os.replace(path, path.with_name("moved.bin"))
            attempts.append("swapped")
        except PermissionError:
            attempts.append("refused")
        raise formats.FormatError("unknown-format")

    monkeypatch.setattr(formats, "extract", swap_then_fail)
    items = read_release(release)
    assert attempts == ["refused"]
    assert ("notes.txt", "Agenda.", ()) in items
