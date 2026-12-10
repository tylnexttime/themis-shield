"""Stage zero OCR (formats/ocr.py), with the real engine. Skipped where the optional OCR extras are not installed.
Every picture and PDF is drawn here; values are invented."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from themis_shield.formats import extract
from themis_shield.formats import ocr

pytestmark = pytest.mark.skipif(ocr.available() is not None, reason="OCR extras not installed")

NAME, PHONE = "Mereana Tipene", "0491 570 157"


def _picture(text: str):
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (1400, 260), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(text.split("\n")):
        draw.text((40, 30 + i * 70), line, fill="black", font=font)
    return image


def _text_pdf(path: Path, line: str, author: str) -> Path:
    """A minimal one-page PDF with a real text layer and an Author in its info dictionary."""
    stream = f"BT /F1 24 Tf 72 720 Td ({line}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Author (" + author.encode() + b") >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 6 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    path.write_bytes(out.getvalue())
    return path


def _ocr_text(e) -> str:
    return "\n".join(s.text for s in e.surfaces if s.kind == "ocr")


def test_picture_file_is_read_and_still_held(tmp_path):
    p = tmp_path / "card.png"
    _picture(f"{NAME}\nMobile {PHONE}").save(p)
    e = extract(p)
    text = _ocr_text(e).replace(" ", "")
    assert "Tipene" in text and "0491570157" in text
    assert any(u.reason == "picture-not-checked" for u in e.unreadable)


@pytest.mark.capped_child_ocr
def test_scanned_pdf_is_ocrd(tmp_path):
    p = tmp_path / "scan.pdf"
    _picture(f"Referral for {NAME}\nDiagnosis: type 2 diabetes").save(p, "PDF", resolution=150)
    e = extract(p)
    text = _ocr_text(e)
    assert "Tipene" in text and "diabetes" in text
    assert any("scanned" in u.address and u.reason == "picture-not-checked" for u in e.unreadable)


def test_text_pdf_reads_layer_and_author_without_ocr(tmp_path):
    p = _text_pdf(tmp_path / "letter.pdf", "Dear Mr Hemi Walker, your parole review is on Monday", "Ruth Gee")
    e = extract(p)
    body = "\n".join(s.text for s in e.surfaces if s.kind == "body")
    assert "Hemi Walker" in body and "parole" in body
    assert any(s.kind == "metadata" and "Ruth Gee" in s.text for s in e.surfaces)
    assert not [s for s in e.surfaces if s.kind == "ocr"] and e.complete


def test_picture_inside_docx_is_ocrd(tmp_path):
    png = io.BytesIO()
    _picture(f"Licence holder {NAME}").save(png, "PNG")
    p = tmp_path / "with-scan.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                                        '2006/main"><w:body><w:p/></w:body></w:document>')
        z.writestr("word/media/image1.png", png.getvalue())
    e = extract(p)
    assert "Tipene" in _ocr_text(e)
    assert [u.reason for u in e.unreadable] == ["picture-not-checked"]


def test_models_are_the_pinned_files():
    manifest = ocr.model_manifest()
    assert set(manifest) == {"det", "rec", "cls"} and all(len(v) == 64 for v in manifest.values())


def test_changed_model_files_refuse_to_run(monkeypatch):
    monkeypatch.setattr(ocr, "MODEL_SHA256", {**ocr.MODEL_SHA256, "rec": "0" * 64})
    assert ocr.available() == "ocr-models-changed"
