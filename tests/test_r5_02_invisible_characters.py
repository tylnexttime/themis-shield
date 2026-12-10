"""Review 5, R5-02 (DD-52 and gate-wide): no value reaches a release that becomes readable only once NUL, other C0
controls or zero-width characters are dropped.

A PDF form value in UTF-16LE with a byte order mark (FF FE) was decoded byte by byte ("M\\x00a\\x00r\\x00a ..."), so
the finders never saw the name and it was released. Now the parser decodes FF FE as UTF-16LE, and every surface's text
is cleaned when an adapter adds it (Extraction.add), whatever the format. Every value is invented.
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import zipfile

import pytest

from themis_shield.formats import extract
from themis_shield.formats import ocr
from themis_shield.formats.base import Extraction
from themis_shield.formats.pdf_child import _parse

from r5_pdf_builders import PAGE, _pdf
from test_dd63_alt_text import _run

needs_pdf = pytest.mark.skipif(importlib.util.find_spec("pypdfium2") is None,
                               reason="PDF extra (pypdfium2) not installed: the field is read by the PDF adapter")

NAME = "Mara Lindahl"                       # the fake finders find and replace this name


def _dropped(text: str) -> str:
    """The text as a reader would see it once controls and zero-width characters are dropped."""
    return re.sub("[\x00-\x1f\u200b-\u200d\u2060\ufeff]", "", text)


def _form_pdf(value_token: bytes) -> bytes:
    """A PDF with one widgetless text field (read only by the DD-52 parser) whose /V is ``value_token``."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] >> >>", **PAGE,
            4: b"<< /FT /Tx /T (contact) /V " + value_token + b" >>"}
    return _pdf(objs)


UTF16LE = b"<" + ("﻿" + NAME).encode("utf-16-le").hex().encode() + b">"
NUL_LITERAL = b"(" + b"\\000".join(bytes([c]) for c in NAME.encode()) + b")"


def test_a_utf16le_text_string_with_a_byte_order_mark_is_decoded():
    assert ocr._text(b"\xff\xfe" + NAME.encode("utf-16-le")) == NAME
    assert ocr._text(b"\xfe\xff" + NAME.encode("utf-16-be")) == NAME      # unchanged


@needs_pdf
@pytest.mark.parametrize("token", [UTF16LE, NUL_LITERAL], ids=["utf16le-bom", "literal-with-nuls"])
def test_a_widgetless_field_value_reaches_detection_readable(tmp_path, token):
    path = tmp_path / "form.pdf"
    path.write_bytes(_form_pdf(token))
    values = [s.text for s in extract(path).surfaces if "value" in s.address]
    assert values and NAME in values[0] and "\x00" not in values[0]


@pytest.mark.parametrize("token", [UTF16LE, NUL_LITERAL], ids=["utf16le-bom", "literal-with-nuls"])
@pytest.mark.parametrize("mode", ["review", "block", "assist"])
def test_the_name_is_not_released_once_controls_are_dropped(tmp_path, token, mode):
    record, members, released = _run(tmp_path, {"form.pdf": _form_pdf(token)}, mode=mode)
    everything = released + "\n" + "\n".join(members.values())
    assert NAME not in _dropped(everything)


def test_extraction_add_removes_controls_and_zero_width_characters_only():
    result = Extraction("text")
    result.add("cell \u200bA1", "M\x00a\u200br\u200ca\u200d L\u2060i\ufeffn\x01d\x1bahl\tone\ntwo\rthree")
    surface = result.surfaces[0]
    assert surface.text == "Mara Lindahl\tone\ntwo\rthree"
    assert surface.address == "cell A1"
    assert result.chars == len(surface.text)                   # counted on the cleaned text
    result.add("only controls", "\x00\x01\u200b")   # nothing left to read: no surface
    assert len(result.surfaces) == 1


def test_separators_become_a_space_so_two_words_are_never_joined():
    # Form feed, vertical tab and the C0 separators divide words; dropping them would join "Mara" and "Lindahl".
    for separator in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x1f"):
        result = Extraction("text")
        result.add("cell A1", "Mara" + separator + "Lindahl")
        assert result.surfaces[0].text == "Mara Lindahl", repr(separator)


def test_other_formats_are_cleaned_too(tmp_path):
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types '
                   'xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("xl/workbook.xml", f'<workbook {s} xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships"><sheets><sheet name="Rota" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
                   '2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {s}><sheetData><row r="1"><c r="A1" t="inlineStr"><is>'
                   '<t>Ma​ra Lind⁠ahl</t></is></c></row></sheetData></worksheet>')
    path = tmp_path / "rota.xlsx"
    path.write_bytes(out.getvalue())
    texts = [s.text for s in extract(path).surfaces]
    assert any(NAME in t for t in texts)
    assert not any(ch in t for t in texts for ch in "​⁠")


def test_the_pdf_childs_answer_is_cleaned_in_the_parent():
    answer = {"format": "pdf", "surfaces": [["form field 1 value", "M\x00a\x00r\x00a", "body", None]],
              "unreadable": [], "pictures": []}
    result = _parse(json.dumps(answer).encode("utf-8"), 0, False)
    assert result.surfaces[0].text == "Mara" and result.chars == 4
