"""Review 4 fixes in the format adapters (R4-04, R4-07, R4-15, R4-16 frames). Every file is built here from scratch;
every value is invented."""

from __future__ import annotations

import hashlib
import io
import sqlite3
import zipfile
from pathlib import Path

import pytest

from themis_shield import formats
from themis_shield.formats import extract, ocr
from themis_shield.formats.base import render_package
from themis_shield.formats.cli import main as extract_main

needs_ocr = pytest.mark.skipif(ocr.available() is not None, reason="OCR extras not installed")

HIDDEN = "Badge holder Orsolya Vantreuil"
NOTE = "Reviewed by Tamsin Okonkwo-Hale"
VISIBLE = "The committee meets on the first Tuesday of each month to review the timetable."
PLAIN = "Page two holds only the room list for the spring term, nothing drawn."


# ------------------------------------------------------------------------------------------------------------ helpers
def _picture(text: str, size=(700, 140)):
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 56)
    except OSError:
        font = ImageFont.load_default(size=56)
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).text((20, 30), text, fill="black", font=font)
    return image


def _pdf(image) -> bytes:
    """Two pages. Page 1: a visible line, an RGB picture, an invisible line (render mode 3, a scanner's searchable
    layer) and a Text annotation with /Contents. Page 2: text only."""
    raw = image.tobytes()
    w, h = image.size
    page1 = (f"BT /F1 12 Tf 72 740 Td ({VISIBLE}) Tj ET\nq 450 0 0 90 72 600 cm /Im1 Do Q\n"
             f"BT 3 Tr /F1 14 Tf 90 560 Td ({HIDDEN}) Tj ET\n")
    page2 = f"BT /F1 12 Tf 72 740 Td ({PLAIN}) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 7 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> "
        b"/XObject << /Im1 5 0 R >> >> /Contents 6 0 R /Annots [9 0 R] >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceRGB /BitsPerComponent 8 "
        f"/Length {len(raw)} >>\nstream\n".encode() + raw + b"\nendstream",
        f"<< /Length {len(page1)} >>\nstream\n{page1}\nendstream".encode(),
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> "
        b"/Contents 8 0 R >>",
        f"<< /Length {len(page2)} >>\nstream\n{page2}\nendstream".encode(),
        f"<< /Type /Annot /Subtype /Text /Rect [500 500 520 520] /Contents ({NOTE}) >>".encode(),
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def _docx(paragraph: str, pictures: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                                        f'2006/main"><w:body><w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p></w:body>'
                                        "</w:document>")
        for name, data in pictures.items():
            z.writestr(f"word/media/{name}", data)
    return out.getvalue()


def _frames(fmt: str, count: int) -> bytes:
    images = [_picture(f"Frame {n} timetable", size=(600, 120)) for n in range(1, count + 1)]
    out = io.BytesIO()
    if fmt == "GIF":
        images[0].save(out, "GIF", save_all=True, append_images=images[1:], duration=200, loop=0)
    else:
        images[0].save(out, "TIFF", save_all=True, append_images=images[1:])
    return out.getvalue()


# ------------------------------------------------------------------------------------------- R4-04: the page is a unit
@needs_ocr
@pytest.mark.capped_child_ocr
def test_r4_04_pdf_picture_page_text_layer_and_annotations_carry_the_page_sha(tmp_path):
    path = tmp_path / "scan.pdf"
    path.write_bytes(_pdf(_picture("Room 4 Tuesday")))
    ex = extract(path)
    units = [p for p in ex.pictures if p.address.startswith("page 1")]
    assert len(units) == 1 and not any(p.address.startswith("page 2") for p in ex.pictures)
    sha = units[0].sha256
    layer = [s for s in ex.surfaces if s.address == "page 1"]
    assert layer and HIDDEN in layer[0].text and all(s.picture == sha for s in layer)
    notes = [s for s in ex.surfaces if s.address.startswith("page 1 annotation")]
    assert notes and any(NOTE in s.text for s in notes) and all(s.picture == sha for s in notes)
    # a page that is not a picture unit is unchanged
    assert [s.picture for s in ex.surfaces if s.address == "page 2"] == [None]
    # withholding the page withholds its text layer and its annotation too
    released = render_package(ex, decided={sha}, withheld={sha})
    assert HIDDEN not in released and NOTE not in released and VISIBLE not in released
    assert PLAIN in released


# ------------------------------------------------------------------------- R4-07: fixed addresses for SQLite siblings
def test_r4_07_sqlite_sibling_addresses_carry_no_file_name(tmp_path):
    db = tmp_path / "Orsolya-Vantreuil-contacts.db"
    con = sqlite3.connect(db)
    con.execute("create table rooms (label text)")
    con.execute("insert into rooms values ('Room 4 is free on Tuesdays')")
    con.commit()
    con.close()
    (tmp_path / (db.name + "-wal")).write_bytes(b"invented write-ahead residue")
    (tmp_path / (db.name + "-journal")).write_bytes(b"invented rollback residue")
    ex = extract(db)
    residue = sorted(u.address for u in ex.unreadable if u.reason == "residue-uncheckpointed-file")
    assert residue == ["rollback journal beside the database", "write-ahead log beside the database"]
    # the "file name" surface is the one place the name is meant to be (themis vet drops it); nowhere else
    kept = [s for s in ex.surfaces if not (s.kind == "name" and s.address == "file name")]
    everything = " ".join([u.address for u in ex.unreadable] + [s.address + " " + s.text for s in kept])
    assert "Orsolya" not in everything and "Vantreuil" not in everything and "contacts" not in everything


# ------------------------------------------------------------------------------- R4-15: themis extract --package edges
def _source(tmp_path) -> Path:
    source = tmp_path / "minutes.txt"
    source.write_text(VISIBLE + "\n", encoding="utf-8")
    return source


def test_r4_15_missing_folder_returns_2_without_a_traceback(tmp_path, capsys):
    code = extract_main([str(_source(tmp_path)), "--package", str(tmp_path / "no-such-folder" / "p.zip")])
    err = capsys.readouterr().err
    assert code == 2 and "Traceback" not in err and len(err.strip().splitlines()) == 1
    assert not (tmp_path / "no-such-folder").exists()


def test_r4_15_target_is_claimed_before_extraction(tmp_path, monkeypatch):
    source, target = _source(tmp_path), tmp_path / "out.zip"
    real = formats.extract
    seen = []

    def racing(path, *args, **kwargs):
        try:                                     # another process creates the target while OCR runs
            with open(target, "xb") as other:
                other.write(b"someone else's file")
            seen.append("created")
        except FileExistsError:
            seen.append("already claimed")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(formats, "extract", racing)
    code = extract_main([str(source), "--package", str(target)])
    assert seen == ["already claimed"] and code == 0
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["manifest.json", "surfaces.jsonl", "clean.md"]


def test_r4_15_input_changed_during_extraction_is_refused_and_leaves_nothing(tmp_path, monkeypatch, capsys):
    source, target = _source(tmp_path), tmp_path / "out.zip"
    real = formats.extract

    def changing(path, *args, **kwargs):
        result = real(path, *args, **kwargs)
        Path(path).write_text(VISIBLE + " Amended by Orsolya Vantreuil.\n", encoding="utf-8")
        return result

    monkeypatch.setattr(formats, "extract", changing)
    code = extract_main([str(source), "--package", str(target)])
    err = capsys.readouterr().err
    assert code == 2 and not target.exists() and "Traceback" not in err


# ---------------------------------------------------------- R4-16: frames 2 on of an embedded picture were never read
@needs_ocr
@pytest.mark.parametrize("fmt, name", [("GIF", "image1.gif"), ("TIFF", "image1.tiff")])
def test_r4_16_embedded_multi_frame_picture_is_held(tmp_path, fmt, name):
    data = _frames(fmt, 3)
    sha = hashlib.sha256(data).hexdigest()
    path = tmp_path / "plan.docx"
    path.write_bytes(_docx(VISIBLE, {name: data}))
    ex = extract(path)
    assert any(p.sha256 == sha for p in ex.pictures)
    frames = [u for u in ex.unreadable if u.reason == "picture-frames-not-read"]
    assert len(frames) == 1 and frames[0].picture == sha and "2 to 3" in frames[0].address
