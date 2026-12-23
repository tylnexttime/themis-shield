"""Strict Open XML: the same workbook in other XML namespaces (Excel's "Strict Open XML Spreadsheet"). None of its cells
was recognised, only their numbers were, and the file still counted as read. The file is built here; values are invented."""

from __future__ import annotations

import zipfile

import pytest

from themis_shield.formats import extract, render

NAME = "Mereana Tipene"
FORMS = {"transitional": ("http://schemas.openxmlformats.org/spreadsheetml/2006/main",
                          "http://schemas.openxmlformats.org/officeDocument/2006/relationships"),
         "strict": ("http://purl.oclc.org/ooxml/spreadsheetml/main",
                    "http://purl.oclc.org/ooxml/officeDocument/relationships")}


def _book(tmp_path, form: str, encoding: str = "utf-8"):
    main, relationships = FORMS[form]
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "xl/workbook.xml": f'<workbook xmlns="{main}" xmlns:r="{relationships}"><sheets><sheet name="Data" sheetId="1" '
                           f'r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{relationships}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{main}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row>'
                                    f'</sheetData></worksheet>',
        "xl/sharedStrings.xml": f'<sst xmlns="{main}"><si><t>{NAME}</t></si></sst>'}
    path = tmp_path / "book.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, f'<?xml version="1.0" encoding="{encoding}"?>{data}'.encode(encoding))
    return path


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_a_strict_workbook_is_read_or_held(tmp_path, encoding):
    extraction = extract(_book(tmp_path, "strict", encoding))
    assert NAME in render(extraction) or not extraction.complete


def test_control_the_ordinary_workbook_is_read(tmp_path):
    extraction = extract(_book(tmp_path, "transitional"))
    assert NAME in render(extraction) and extraction.complete
