"""Hostile and overlooked PDFs (release review 2: R2-05, R2-12). Every PDF is built here from scratch with invented
values. PDF extraction runs in a capped child process (formats/pdf_child.py)."""

from __future__ import annotations

import sys
import zlib
from pathlib import Path

import pytest

from themis_shield.formats import FormatError, Limits, extract, render
from themis_shield.formats import ocr

pytestmark = pytest.mark.skipif(ocr.available() is not None, reason="OCR extras not installed")

LONG_TEXT = b"BT /F1 12 Tf 72 720 Td (Quarterly report for the regional office, all figures final.) Tj ET"
FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"


def _stream(head: str, data: bytes) -> bytes:
    return f"<< {head} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"


def _write(path: Path, objs: dict[int, bytes], trailer: str = "") -> Path:
    out, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    size = max(objs) + 1
    xref = len(out)
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for num in range(1, size):
        out += (f"{offsets[num]:010d} 00000 n \n" if num in offsets else "0000000000 65535 f \n").encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R{trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


def _page_pdf(path: Path, page_extra: str = "", catalog_extra: str = "", content: bytes = LONG_TEXT,
              resources: str = "", more: dict[int, bytes] | None = None) -> Path:
    objs = {1: f"<< /Type /Catalog /Pages 2 0 R{catalog_extra} >>".encode(),
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >>"
                f"{resources} >> /Contents 5 0 R{page_extra} >>").encode(),
            4: FONT, 5: _stream("", content)}
    objs.update(more or {})
    return _write(path, objs)


def _all_text(extraction) -> str:
    return render(extraction)


# ---------------------------------------------------------------------------------------------------- R2-05: the cap
def _flate_bomb(path: Path, megabytes: int) -> Path:
    comp = zlib.compressobj(9)
    body = bytearray(comp.compress(LONG_TEXT + b"\n"))
    chunk = b" " * (1 << 20)
    for _ in range(megabytes):
        body += comp.compress(chunk)
    body += comp.flush()
    return _page_pdf(path, more={5: f"<< /Filter /FlateDecode /Length {len(body)} >>\nstream\n".encode()
                                    + bytes(body) + b"\nendstream"})


def test_flate_bomb_is_refused_by_the_child_memory_cap(tmp_path):
    path = _flate_bomb(tmp_path / "bomb.pdf", 600)            # 0.6 MB on disk, 600 MB decoded
    assert path.stat().st_size < 2 * 1024 * 1024
    with pytest.raises(FormatError) as error:
        extract(path, Limits(max_pdf_child_bytes=256 * 1024 * 1024))
    assert str(error.value) == "pdf-too-costly"


def test_pdf_child_over_its_time_is_refused(tmp_path):
    path = _page_pdf(tmp_path / "slow.pdf")
    with pytest.raises(FormatError) as error:
        extract(path, Limits(max_pdf_seconds=0.01))           # no child starts that fast
    assert str(error.value) == "pdf-too-costly"


def test_pdf_is_read_in_a_child_that_imports_this_package_and_keeps_reason_codes(tmp_path, monkeypatch):
    # PDFium is unusable in this process and the current directory and PYTHONPATH lead nowhere: only a child that
    # imports themis_shield from this package's own folder can read the file.
    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    monkeypatch.setitem(sys.modules, "pypdfium2.raw", None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    (tmp_path / "themis_shield").mkdir()
    (tmp_path / "themis_shield" / "__init__.py").write_text("raise ImportError('wrong package')", encoding="utf-8")
    result = extract(_page_pdf(tmp_path / "plain.pdf"), Limits(max_pdf_child_bytes=1024 * 1024 * 1024))
    assert "Quarterly report" in _all_text(result) and result.complete
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.7\nthis is not a PDF at all\n")
    with pytest.raises(FormatError) as error:
        extract(broken, Limits(max_pdf_child_bytes=1024 * 1024 * 1024))
    assert str(error.value) == "bad-pdf"


# --------------------------------------------------------------------------------------------- R2-12 (a): deep picture
@pytest.mark.capped_child_ocr
def test_picture_nested_deep_in_form_xobjects_is_not_skipped(tmp_path):
    more = {11: _stream("/Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceRGB "
                        "/BitsPerComponent 8", bytes(range(12)))}
    for level in range(6):                                   # six nested forms, the picture in the innermost
        num, child = 20 + level, (21 + level if level < 5 else 11)
        name = "Im" if level == 5 else "Xn"
        more[num] = _stream(f"/Type /XObject /Subtype /Form /BBox [0 0 1 1] /Resources << /XObject << /{name} "
                            f"{child} 0 R >> >>", f"/{name} Do".encode())
    path = _page_pdf(tmp_path / "deep.pdf", content=LONG_TEXT + b" q 100 0 0 100 72 300 cm /X1 Do Q",
                     resources=" /XObject << /X1 20 0 R >>", more=more)
    result = extract(path)
    assert any(u.address.startswith("page 1") and u.reason in ("picture-not-checked", "picture-depth")
               for u in result.unreadable)


# ------------------------------------------------------------------------------------- R2-12 (b): annotation appearance
@pytest.mark.capped_child_ocr
def test_stamp_appearance_text_is_read_or_held(tmp_path):
    ap = _stream("/Type /XObject /Subtype /Form /BBox [0 0 300 100] /Resources << /Font << /F1 4 0 R >> >>",
                 b"BT /F1 28 Tf 10 40 Td (Approved by Nils Holm) Tj ET")
    path = _page_pdf(tmp_path / "stamp.pdf", page_extra=" /Annots [6 0 R]",
                     more={6: b"<< /Type /Annot /Subtype /Stamp /Rect [200 100 500 200] /AP << /N 7 0 R >> >>",
                           7: ap})
    result = extract(path)
    ocr_text = " ".join(s.text for s in result.surfaces if s.kind == "ocr").replace(" ", "")
    assert "NilsHolm" in ocr_text or any(u.reason == "annotation-appearance" for u in result.unreadable)


@pytest.mark.capped_child_ocr
def test_picture_in_a_signature_appearance_is_held(tmp_path):
    ap = _stream("/Type /XObject /Subtype /Form /BBox [0 0 100 50] /Resources << /XObject << /Im 8 0 R >> >>",
                 b"q 100 0 0 50 0 0 cm /Im Do Q")
    image = _stream("/Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceRGB /BitsPerComponent 8",
                    bytes(range(12)))
    path = _page_pdf(tmp_path / "signed.pdf", page_extra=" /Annots [6 0 R]",
                     more={6: b"<< /Type /Annot /Subtype /Stamp /Rect [300 100 400 150] /AP << /N 7 0 R >> >>",
                           7: ap, 8: image})
    result = extract(path)
    assert any(u.address.startswith("page 1") and u.reason in ("picture-not-checked", "annotation-appearance")
               for u in result.unreadable)


def test_hidden_annotation_appearance_is_held(tmp_path):
    ap = _stream("/Type /XObject /Subtype /Form /BBox [0 0 300 100] /Resources << /Font << /F1 4 0 R >> >>",
                 b"BT /F1 28 Tf 10 40 Td (Mara Lindahl) Tj ET")
    path = _page_pdf(tmp_path / "hidden.pdf", page_extra=" /Annots [6 0 R]",
                     more={6: b"<< /Type /Annot /Subtype /FreeText /F 2 /Rect [200 100 500 200] /DA (/F1 12 Tf) "
                              b"/AP << /N 7 0 R >> >>", 7: ap})
    result = extract(path)
    assert any(u.reason == "annotation-appearance" for u in result.unreadable)


# ------------------------------------------------------------------------------------ R2-12 (c): bookmarks and links
def test_bookmarks_and_link_targets_are_read(tmp_path):
    more = {6: b"<< /Type /Outlines /First 7 0 R /Last 7 0 R /Count 1 >>",
            7: b"<< /Title (Disciplinary notes - Tavita Lemalu) /Parent 6 0 R /First 9 0 R /Last 9 0 R /Count 1 "
               b"/Dest [3 0 R /Fit] >>",
            9: b"<< /Title (Witness Oskar Brandt) /Parent 7 0 R /A << /S /URI /URI (mailto:oskar.brandt@example.org) "
               b">> >>",
            8: b"<< /Type /Annot /Subtype /Link /Rect [72 700 300 730] /A << /S /URI "
               b"/URI (mailto:tavita.lemalu@example.org) >> >>"}
    path = _page_pdf(tmp_path / "outline.pdf", page_extra=" /Annots [8 0 R]", catalog_extra=" /Outlines 6 0 R",
                     more=more)
    text = _all_text(extract(path))
    assert "Tavita Lemalu" in text and "Oskar Brandt" in text
    assert "mailto:tavita.lemalu@example.org" in text and "mailto:oskar.brandt@example.org" in text


# ----------------------------------------------------------------------------------------- R2-12 (d): form fields
@pytest.mark.capped_child_ocr
def test_form_field_value_on_the_parent_field_is_read(tmp_path):
    more = {6: b"<< /FT /Tx /T (Applicant) /V (Mara Lindahl) /Kids [7 0 R] >>",
            7: b"<< /Type /Annot /Subtype /Widget /Parent 6 0 R /Rect [72 600 300 620] /P 3 0 R >>"}
    path = _page_pdf(tmp_path / "form.pdf", page_extra=" /Annots [7 0 R]",
                     catalog_extra=" /AcroForm << /Fields [6 0 R] /DA (/Helv 0 Tf 0 g) >>", more=more)
    result = extract(path)
    text = _all_text(result)
    assert "Mara Lindahl" in text and "Applicant" in text


# ------------------------------------------------------------------------------------------------ R2-12 (e): XMP
_XMP = (b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description xmlns:dc="http://purl.org/dc/'
        b'elements/1.1/" xmlns:pdf="http://ns.adobe.com/pdf/1.3/" pdf:Producer="Ingrid Solberg desk">'
        b'<dc:creator><rdf:Seq><rdf:li>Rangi Parata</rdf:li></rdf:Seq></dc:creator></rdf:Description></rdf:RDF>'
        b'</x:xmpmeta><?xpacket end="w"?>')


def test_xmp_metadata_is_read(tmp_path):
    path = _page_pdf(tmp_path / "xmp.pdf", catalog_extra=" /Metadata 6 0 R",
                     more={6: _stream("/Type /Metadata /Subtype /XML", _XMP)})
    text = _all_text(extract(path))
    assert "Rangi Parata" in text and "Ingrid Solberg" in text


def test_compressed_xmp_metadata_is_read(tmp_path):
    packed = zlib.compress(_XMP)
    path = _page_pdf(tmp_path / "xmpz.pdf", catalog_extra=" /Metadata 6 0 R",
                     more={6: _stream("/Type /Metadata /Subtype /XML /Filter /FlateDecode", packed)})
    assert "Rangi Parata" in _all_text(extract(path))


def test_xmp_metadata_that_cannot_be_decoded_is_held(tmp_path):
    path = _page_pdf(tmp_path / "xmpx.pdf", catalog_extra=" /Metadata 6 0 R",
                     more={6: _stream("/Type /Metadata /Subtype /XML /Filter /LZWDecode", b"\x80\x0b\x60\x50\x22")})
    result = extract(path)
    assert any(u.reason == "xmp-metadata" for u in result.unreadable)
