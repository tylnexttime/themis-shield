"""Excel keeps a date as a day number and some programs keep a whole number with an exponent; both were read as stored, so
a date of birth left as 28543 and a phone number as 4.91570156E8. They are read as the sheet shows them. Every workbook
is built here; every value is invented."""

from __future__ import annotations

import zipfile

import pytest

from themis_shield.formats import extract

MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _book(tmp_path, cell: str, *, code: str | None = None, number_format: int = 164, styles: str | None = None,
          properties: str = "", styles_part: str = "xl/styles.xml"):
    """One sheet: "Value" in B1, ``cell`` (the attributes and content of B2); cell style 1 has the number format."""
    if styles is None:
        custom = f'<numFmts><numFmt numFmtId="{number_format}" formatCode="{code}"/></numFmts>' if code else ""
        styles = f'<styleSheet {MAIN}>{custom}<cellStyleXfs><xf numFmtId="14"/></cellStyleXfs><cellXfs>' \
                 f'<xf numFmtId="0"/><xf numFmtId="{number_format}"/></cellXfs></styleSheet>'
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "xl/workbook.xml": f'<workbook {MAIN} xmlns:r="{RELS}">{properties}<sheets><sheet name="Data" sheetId="1" '
                           f'r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{RELS}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{RELS}/styles" Target="{styles_part.removeprefix("xl/")}"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet {MAIN}><sheetData><row r="1"><c r="B1" t="inlineStr"><is><t>Value</t>'
                                    f'</is></c></row><row r="2"><c r="B2" {cell}</c></row></sheetData></worksheet>',
        styles_part: styles}
    path = tmp_path / "book.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


def _read(path) -> str:
    (row,) = [surface.text for surface in extract(path).surfaces if surface.address == 'sheet "Data"!row 2']
    return row.removeprefix("B2 Value: ")


# ---------------------------------------------------------------------------------------------------------------- dates
@pytest.mark.parametrize("code, number, shown", [
    ("dd/mm/yyyy", "28543", "22/02/1978"),
    ("d/m/yy;@", "28543", "22/02/1978"),                         # the year in full: 78 could be anything
    ("m/d/yyyy", "28543", "02/22/1978"),
    ("yyyy\\-mm\\-dd", "28543", "1978-02-22"),
    ("[$-C09]dddd, d mmmm yyyy;@", "28543", "22/02/1978"),
    ("mmm-yy", "28543", "1978-02-22"),                           # the day is hidden, not gone
    ("&quot;born &quot;dd/mm/yyyy", "28543", "22/02/1978"),
    ("dd/mm/yyyy hh:mm", "28543.6875", "22/02/1978 16:30"),
    ("hh:mm:ss dd/mm/yyyy", "28543.5001", "22/02/1978 12:00:09"),
    ("h:mm AM/PM", "0.75", "18:00"),
    ("[h]:mm", "1.5", "36:00"),
    ("dd/mm/yyyy", "1", "01/01/1900"), ("dd/mm/yyyy", "59", "28/02/1900"),
    ("dd/mm/yyyy", "60", "29/02/1900"),                             # Excel shows a day that never was
    ("dd/mm/yyyy", "61", "01/03/1900"),
    ("h:mm AM/PM dd/mm/yyyy", "28543.75", "22/02/1978 18:00")])
def test_a_date_is_read_as_the_sheet_shows_it(tmp_path, code, number, shown):
    assert _read(_book(tmp_path, f's="1"><v>{number}</v>', code=code)) == shown


@pytest.mark.parametrize("number_format, shown", [
    (14, "1978-02-22 12:00"), (15, "22/02/1978 12:00"), (17, "1978-02-22 12:00"), (22, "1978-02-22 12:00"),
    (20, "1978-02-22 12:00"), (31, "1978-02-22 12:00"), (57, "1978-02-22 12:00")])
def test_the_built_in_formats(tmp_path, number_format, shown):
    assert _read(_book(tmp_path, 's="1"><v>28543.5</v>', number_format=number_format)) == shown


@pytest.mark.parametrize("cell", ['s="1"><f>TODAY()</f><v>28543</v>', 's="1" t="n"><v>28543</v>'])
def test_a_formula_and_a_typed_number_are_no_different(tmp_path, cell):
    assert _read(_book(tmp_path, cell, code="dd/mm/yyyy")) == "22/02/1978"


def test_the_day_number_does_not_stand_beside_the_date(tmp_path):
    """With the date replaced by a placeholder, the number beside it would still say which day it was."""
    text = "\n".join(surface.text for surface in extract(_book(tmp_path, 's="1"><v>28543</v>', code="dd/mm/yyyy")).surfaces)
    assert "22/02/1978" in text and "28543" not in text


def test_a_number_that_is_hardly_a_date_is_given_too(tmp_path):
    """An identifier in a cell with a date's format: Excel shows a day in the year 5280, and the number is what counts."""
    assert _read(_book(tmp_path, 's="1"><v>1234567</v>', code="dd/mm/yyyy")).endswith(" (1234567)")


def test_the_1904_date_system(tmp_path):
    path = _book(tmp_path, 's="1"><v>27081</v>', code="dd/mm/yyyy", properties='<workbookPr date1904="1"/>')
    assert _read(path) == "22/02/1978"


@pytest.mark.parametrize("code, number", [
    ("General", "28543"), ("0.00E+00", "28543"), ("#,##0.00", "28543"), ("[Red]0", "28543"), ("0\\d", "28543"),
    ("0 &quot;days&quot;", "28543"), ("_-* #,##0_-", "28543"), ("[$SEK] 0", "28543"), ("@", "28543"),
    ("dd/mm/yyyy", "-5"), ("dd/mm/yyyy", "99999999")])
def test_control_other_numbers_are_read_as_before(tmp_path, code, number):
    assert _read(_book(tmp_path, f's="1"><v>{number}</v>', code=code)) == number


def test_control_a_string_with_a_date_style_and_a_cell_without_one(tmp_path):
    assert _read(_book(tmp_path, 's="1" t="str"><v>28543</v>', code="dd/mm/yyyy")) == "28543"
    assert _read(_book(tmp_path, '><v>28543</v>', code="dd/mm/yyyy")) == "28543"
    assert _read(_book(tmp_path, 's="0"><v>28543</v>', code="dd/mm/yyyy")) == "28543"      # not the cellStyleXfs entry


def test_the_style_part_is_found_by_its_relationship(tmp_path):
    path = _book(tmp_path, 's="1"><v>28543</v>', styles_part="xl/looks/styles7.xml",
                 code="dd/mm/yyyy&quot; Mereana Tipene&quot;")
    assert _read(path) == "22/02/1978"
    assert any("Mereana Tipene" in surface.text for surface in extract(path).surfaces)       # its text is still read


# ------------------------------------------------------------------------------------------------- numbers in full
@pytest.mark.parametrize("stored, shown", [
    ("4.91570156E8", "491570156"), ("4.91570156E+8", "491570156"), ("4.91570156e08", "491570156"),
    ("6.1491570156E10", "61491570156"), ("1.2345678E7", "12345678"), ("-4.5E9", "-4500000000"),
    ("4.915701565E8", "491570156.5"), ("1.5E-3", "0.0015"), ("1E0", "1")])
def test_a_number_with_an_exponent_is_read_in_full(tmp_path, stored, shown):
    assert _read(_book(tmp_path, f"><v>{stored}</v>")) == shown


@pytest.mark.parametrize("cell, shown", [
    ("><v>1E300</v>", "1E300"), ("><v>1E-300</v>", "1E-300"),                # no phone number has 300 digits
    ('t="str"><v>4E8</v>', "4E8"), ('t="inlineStr"><is><t>4E8</t></is>', "4E8"),       # text stays as typed
    ("><v>491570156</v>", "491570156"), ("><v>0.5</v>", "0.5")])
def test_control_what_is_no_such_number_is_read_as_before(tmp_path, cell, shown):
    assert _read(_book(tmp_path, cell)) == shown


def test_a_date_with_an_exponent(tmp_path):
    assert _read(_book(tmp_path, 's="1"><v>2.8543E4</v>', code="dd/mm/yyyy")) == "22/02/1978"


def test_styles_that_cannot_be_read_hold_the_file(tmp_path):
    extraction = extract(_book(tmp_path, 's="1"><v>28543</v>', styles="<styleSheet><cellXfs>"))
    assert not extraction.complete
    assert any("dates" in item.address for item in extraction.unreadable)
