"""OpenDocument: a text box, a table in a frame and a footnote stand inside a paragraph, and were read as one string with
the text round them ("0491 570 156Room 7"), so no pattern found the number and it left in clear. Each file is built here;
every value is invented."""

from __future__ import annotations

import zipfile

import pytest

from themis_shield.formats import extract

NAME, PHONE = "Mereana Tipene", "0491 570 156"
NS = " ".join(f'xmlns:{prefix}="urn:oasis:names:tc:opendocument:xmlns:{name}:1.0"' for prefix, name in (
    ("office", "office"), ("text", "text"), ("table", "table"), ("draw", "drawing"), ("svg", "svg-compatible"),
    ("presentation", "presentation")))
KINDS = {"odt": "text", "ods": "spreadsheet", "odp": "presentation"}


def _file(tmp_path, body: str, kind: str = "odt"):
    path = tmp_path / f"file.{kind}"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", f"application/vnd.oasis.opendocument.{KINDS[kind]}")
        archive.writestr("content.xml", f"<office:document-content {NS}><office:body><office:{KINDS[kind]}>{body}"
                                        f"</office:{KINDS[kind]}></office:body></office:document-content>")
    return path


def _lines(path) -> list[str]:
    return [line.strip() for surface in extract(path).surfaces if surface.kind == "body"
            for line in surface.text.splitlines() if line.strip()]


def _box(inside: str) -> str:
    return f"<draw:frame><draw:text-box>{inside}</draw:text-box></draw:frame>"


def _table(*cells: str) -> str:
    return ('<table:table><table:table-row>' + "".join(f"<table:table-cell><text:p>{cell}</text:p></table:table-cell>"
                                                       for cell in cells) + "</table:table-row></table:table>")


def _note(body: str, mark: str = "2") -> str:
    return (f'<text:note text:note-class="footnote"><text:note-citation>{mark}</text:note-citation><text:note-body>'
            f"<text:p>{body}</text:p></text:note-body></text:note>")


@pytest.mark.parametrize("inside", [
    pytest.param(_box(f"<text:p>{NAME}</text:p><text:p>{PHONE}</text:p><text:p>7 Room</text:p>"), id="text box"),
    pytest.param(_box(_table(NAME, PHONE, "12")), id="table in a frame"),
    pytest.param(_box(f"<text:h>{NAME}</text:h><text:list><text:list-item><text:p>{PHONE}</text:p></text:list-item>"
                      f"</text:list>12"), id="heading, list and loose text"),
    pytest.param(f"{NAME}{_note(PHONE)}7", id="footnote"),
    pytest.param(_box(f"<text:p>{NAME}{_box(f'<text:p>{PHONE}</text:p>')}12</text:p>"), id="a box in a box"),
    pytest.param(f'<draw:custom-shape><text:p>{NAME}</text:p><text:p>{PHONE}</text:p></draw:custom-shape>', id="shape")])
def test_what_stands_in_a_paragraph_keeps_its_own_lines(tmp_path, inside):
    lines = _lines(_file(tmp_path, f"<text:p>Room 12{inside}34 Main Street</text:p>"))
    assert PHONE in lines                                       # a line of its own, whatever stands before and after it
    assert any(NAME in line for line in lines)


@pytest.mark.parametrize("between", [_note("See page 4"), _box("<text:p>Logo</text:p>")])
def test_a_name_with_a_note_or_a_box_in_the_middle_stays_one_name(tmp_path, between):
    assert NAME in _lines(_file(tmp_path, f"<text:p>Mereana{between} Tipene</text:p>"))


def test_a_box_that_stands_in_the_line_parts_the_words_round_it(tmp_path):
    box = _box("<text:p>Logo</text:p>").replace("<draw:frame>", '<draw:frame text:anchor-type="as-char">')
    assert f"Call {PHONE} 7 days a week" in _lines(_file(tmp_path, f"<text:p>Call {PHONE}{box}7 days a week</text:p>"))


def test_nothing_of_the_paragraph_is_lost_and_inline_text_is_not_cut(tmp_path):
    body = (f"<text:p>Call <text:span>0491</text:span> <text:span>570 1</text:span>56<text:line-break/>or "
            f"<text:a>{NAME}</text:a>{_box('<text:p>first</text:p><text:p>second</text:p>')}{_note('third')} today</text:p>")
    assert _lines(_file(tmp_path, body)) == [f"Call {PHONE}", f"or {NAME} today", "first", "second", "2", "third"]


@pytest.mark.parametrize("kind", ["ods", "odp"])
def test_the_same_in_a_sheet_and_a_slide(tmp_path, kind):
    inside = f"<text:p>12{_box(f'<text:p>{PHONE}</text:p>')}34</text:p>"
    body = f"<table:table><table:table-row><table:table-cell>{inside}</table:table-cell></table:table-row></table:table>" \
        if kind == "ods" else f"<draw:page><draw:frame><draw:text-box>{inside}</draw:text-box></draw:frame></draw:page>"
    assert PHONE in _lines(_file(tmp_path, body, kind))
