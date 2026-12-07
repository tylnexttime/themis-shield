"""DEV-DEBT DD-52: PDF form fields with no widget, and a catalog /Metadata stream that is not marked as XMP.

PDFium lists form fields through their widgets, so a field with no widget on any page was neither read nor held; the
adapter now walks the AcroForm field tree itself (formats/ocr.py, _PdfObjects). Every PDF is built here from scratch
with invented values, also the compressed ones (an object stream and a cross-reference stream)."""

from __future__ import annotations

import zlib
from pathlib import Path

import pytest

from themis_shield.formats import Limits, extract, render
from themis_shield.formats import ocr

pytestmark = pytest.mark.skipif(ocr.available() is not None, reason="OCR extras not installed")

LONG_TEXT = b"BT /F1 12 Tf 72 720 Td (Quarterly report for the regional office, all figures final.) Tj ET"
FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
PAGE = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> "
        b"/Contents 5 0 R >>")
LIMITS = Limits(max_pdf_seconds=120)
_XMP = (b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description xmlns:dc="http://purl.org/dc/'
        b'elements/1.1/"><dc:creator><rdf:Seq><rdf:li>Rangi Parata</rdf:li></rdf:Seq></dc:creator>'
        b'</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')


def _stream(head: str, data: bytes) -> bytes:
    return f"<< {head} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"


def _write(path: Path, objs: dict[int, bytes]) -> Path:
    """A classic PDF: every object in the file body, a cross-reference table."""
    out, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    size = max(objs) + 1
    xref = len(out)
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for num in range(1, size):
        out += (f"{offsets[num]:010d} 00000 n \n" if num in offsets else "0000000000 65535 f \n").encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


def _classic(path: Path, catalog_extra: str, more: dict[int, bytes]) -> Path:
    objs = {1: f"<< /Type /Catalog /Pages 2 0 R{catalog_extra} >>".encode(),
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", 3: PAGE, 4: FONT, 5: _stream("", LONG_TEXT)}
    objs.update(more)
    return _write(path, objs)


def _png_up(rows: list[bytes]) -> bytes:
    """Rows encoded with the PNG Up predictor (filter type 2), as PDF writers do for cross-reference streams."""
    out, previous = bytearray(), bytes(len(rows[0]))
    for row in rows:
        out += b"\x02" + bytes((a - b) & 0xFF for a, b in zip(row, previous))
        previous = row
    return bytes(out)


def _compressed(path: Path, packed: dict[int, bytes], plain: dict[int, bytes]) -> Path:
    """A PDF 1.5 file: the ``packed`` objects inside one FlateDecode object stream, the ``plain`` ones (streams) in
    the body, a FlateDecode cross-reference stream with the PNG Up predictor and no classic table or trailer."""
    numbers = sorted(packed)
    bodies, header, at = bytearray(), [], 0
    for num in numbers:
        header.append(f"{num} {at}")
        bodies += packed[num] + b"\n"
        at = len(bodies)
    head = (" ".join(header) + "\n").encode()
    stm_num = max(list(packed) + list(plain)) + 1
    xref_num = stm_num + 1
    stm_data = zlib.compress(head + bytes(bodies))
    objs = dict(plain)
    objs[stm_num] = _stream(f"/Type /ObjStm /N {len(numbers)} /First {len(head)} /Filter /FlateDecode", stm_data)
    out, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    offsets[xref_num] = len(out)
    size = xref_num + 1
    rows = []
    for num in range(size):
        if num in packed:
            rows.append(bytes([2]) + stm_num.to_bytes(4, "big") + numbers.index(num).to_bytes(2, "big"))
        elif num in offsets:
            rows.append(bytes([1]) + offsets[num].to_bytes(4, "big") + bytes(2))
        else:
            rows.append(bytes([0]) + bytes(4) + b"\xff\xff")
    data = zlib.compress(_png_up(rows))
    out += (f"{xref_num} 0 obj\n<< /Type /XRef /Size {size} /Root 1 0 R /W [1 4 2] /Filter /FlateDecode "
            f"/DecodeParms << /Predictor 12 /Columns 7 >> /Length {len(data)} >>\nstream\n").encode()
    out += data + b"\nendstream\nendobj\n"
    out += f"startxref\n{offsets[xref_num]}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


def _held(result, reason: str) -> bool:
    return any(u.reason == reason for u in result.unreadable)


# --------------------------------------------------------------------------------------- fields with no widget
def test_form_field_with_no_widget_is_read(tmp_path):
    # Tooltip in UTF-16BE with a byte order mark (hex string), default value with escapes, options as pairs.
    tooltip = "<FEFF" + "Signed by Oskar Brandt".encode("utf-16-be").hex().upper() + ">"
    field = (b"<< /FT /Ch /T (Applicant) /TU " + tooltip.encode() + b" /V (Mara Lindahl) "
             b"/DV (Rangi \\(Parata\\)\\040desk) /Opt [[(e1) (Tavita Lemalu)] (Nils Holm)] >>")
    path = _classic(tmp_path / "nowidget.pdf", " /AcroForm << /Fields [6 0 R] /DA (/Helv 0 Tf 0 g) >>", {6: field})
    result = extract(path, LIMITS)
    text = render(result)
    for value in ("Mara Lindahl", "Applicant", "Signed by Oskar Brandt", "Rangi (Parata) desk", "Tavita Lemalu",
                  "Nils Holm"):
        assert value in text, value
    assert not _held(result, "form-field-not-read")
    addresses = [s.address for s in result.surfaces if s.text == "Mara Lindahl"]
    assert addresses and all("6 0" not in a and " obj" not in a for a in addresses)


def test_form_field_with_no_widget_in_an_object_stream_is_read(tmp_path):
    packed = {1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R] >> >>",
              2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", 3: PAGE, 4: FONT,
              6: b"<< /FT /Tx /T (Applicant) /Kids [7 0 R] >>", 7: b"<< /T (name) /V <4D617261204C696E6461686C> >>"}
    path = _compressed(tmp_path / "packed.pdf", packed, {5: _stream("", LONG_TEXT)})
    assert b"Mara" not in path.read_bytes() and b"AcroForm" not in path.read_bytes()
    result = extract(path, LIMITS)
    assert "Mara Lindahl" in render(result)
    assert not _held(result, "form-field-not-read")


def test_field_tree_with_a_loop_is_held(tmp_path):
    more = {6: b"<< /T (outer) /Kids [7 0 R] >>", 7: b"<< /T (inner) /V (Mara Lindahl) /Kids [6 0 R] >>"}
    path = _classic(tmp_path / "loop.pdf", " /AcroForm << /Fields [6 0 R] >>", more)
    result = extract(path, LIMITS)
    assert _held(result, "form-field-not-read")


def test_field_tree_with_too_many_kids_is_held(tmp_path):
    kids = b"7 0 R " * (getattr(ocr, "MAX_FORM_FIELDS", 100_000) + 1)
    more = {6: b"<< /T (outer) /Kids [" + kids + b"] >>", 7: b"<< /T (leaf) /V (Mara Lindahl) >>"}
    path = _classic(tmp_path / "many.pdf", " /AcroForm << /Fields [6 0 R] >>", more)
    result = extract(path, LIMITS)
    assert _held(result, "form-field-not-read")


# ------------------------------------------------------------------------------------- catalog /Metadata stream
def test_catalog_metadata_stream_not_marked_as_xmp_is_read_or_held(tmp_path):
    # Another, conforming XMP stream (a page's) is found by the byte scan, so the old fallback hold never fired.
    page_xmp = _XMP.replace(b"Rangi Parata", b"Page Owner")
    more = {3: PAGE[:-2] + b" /Metadata 7 0 R >>",
            6: _stream("/Filter /FlateDecode", zlib.compress(_XMP)),
            7: _stream("/Type /Metadata /Subtype /XML", page_xmp)}
    path = _classic(tmp_path / "meta.pdf", " /Metadata 6 0 R", more)
    result = extract(path, LIMITS)
    assert "Rangi Parata" in render(result) or _held(result, "xmp-metadata")
    assert "Rangi Parata" in render(result)            # read, not merely held: the stream is FlateDecode


def test_catalog_metadata_from_a_compressed_catalog_is_read(tmp_path):
    packed = {1: b"<< /Type /Catalog /Pages 2 0 R /Metadata 6 0 R >>",
              2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", 3: PAGE, 4: FONT}
    plain = {5: _stream("", LONG_TEXT), 6: _stream("/Filter /FlateDecode", zlib.compress(_XMP))}
    path = _compressed(tmp_path / "packedmeta.pdf", packed, plain)
    result = extract(path, LIMITS)
    assert "Rangi Parata" in render(result) or _held(result, "xmp-metadata")


# ------------------------------------------------------------------------- the object parser itself, in process
# Pure Python (no PDFium), so these run here: the cases a hand-built PDF for PDFium cannot easily show.
def _fields_of(data: bytes, has_form: bool = True):
    from themis_shield.formats.base import Extraction
    result = Extraction("pdf")
    ocr._form_fields(ocr._PdfObjects(data, Limits()), result, has_form)
    return result


def _bytes(objs: dict[int, bytes], trailer_extra: str = "", break_offsets: bool = False) -> bytes:
    out, offsets = bytearray(b"%PDF-1.7\n"), {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    size = max(objs) + 1
    xref = len(out)
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for num in range(1, size):
        place = offsets.get(num, 0) + (7 if break_offsets else 0)
        out += f"{place:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R{trailer_extra} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def test_parser_decodes_escapes_octal_and_pdfdoc_encoding():
    data = _bytes({1: b"<< /Type /Catalog /AcroForm << /Fields [2 0 R] >> >>",
                   2: rb"<< /T (Bj\370rn\
 Aas) /V (\223Mara\224 \(L\) \225ukasz) /DV /Ingrid#20Solberg >>"})
    texts = [s.text for s in _fields_of(data).surfaces]
    assert "Bjørn Aas" in texts
    assert "ﬁMaraﬂ (L) Łukasz" in texts
    assert "Ingrid Solberg" in texts


def test_parser_repairs_wrong_offsets_by_scanning():
    data = _bytes({1: b"<< /Type /Catalog /AcroForm << /Fields [2 0 R] >> >>", 2: b"<< /V (Mara Lindahl) >>"},
                  break_offsets=True)
    result = _fields_of(data)
    assert [s.text for s in result.surfaces] == ["Mara Lindahl"] and not result.unreadable


def test_encrypted_document_field_tree_is_held():
    data = _bytes({1: b"<< /Type /Catalog /AcroForm << /Fields [2 0 R] >> >>", 2: rb"<< /V (x\003\377) >>",
                   3: b"<< /Filter /Standard /V 2 /R 3 /O <00> /U <00> /P -4 >>"}, " /Encrypt 3 0 R")
    result = _fields_of(data)
    assert not result.surfaces and [u.reason for u in result.unreadable] == ["form-field-not-read"]


def test_unreadable_object_stream_is_held():
    stm = _stream("/Type /ObjStm /N 1 /First 4 /Filter /FlateDecode", b"not zlib data")
    out = bytearray(_bytes({1: b"<< /Type /Catalog /AcroForm << /Fields [2 0 R] >> >>", 3: stm}))
    # An update appends a cross-reference stream that puts object 2 inside object stream 3.
    rows = bytes([2]) + (3).to_bytes(4, "big") + (0).to_bytes(2, "big")
    prev = int(bytes(out[out.rindex(b"startxref") + 10:]).split()[0])
    at = len(out)
    out += (f"9 0 obj\n<< /Type /XRef /Size 10 /Root 1 0 R /Prev {prev} /Index [2 1] /W [1 4 2] "
            f"/Length {len(rows)} >>\nstream\n").encode() + rows
    out += f"\nendstream\nendobj\nstartxref\n{at}\n%%EOF\n".encode()
    result = _fields_of(bytes(out))
    assert [u.reason for u in result.unreadable] == ["form-field-not-read"]


def test_field_tree_deeper_than_the_cap_is_held():
    objs = {1: b"<< /Type /Catalog /AcroForm << /Fields [2 0 R] >> >>"}
    for level in range(ocr.MAX_FIELD_DEPTH + 2):
        objs[2 + level] = f"<< /T (f{level}) /Kids [{3 + level} 0 R] >>".encode()
    objs[4 + ocr.MAX_FIELD_DEPTH] = b"<< /V (Mara Lindahl) >>"
    result = _fields_of(_bytes(objs))
    assert [u.reason for u in result.unreadable] == ["form-field-not-read"]


def test_no_acroform_reads_and_holds_nothing():
    result = _fields_of(_bytes({1: b"<< /Type /Catalog >>"}), has_form=False)
    assert not result.surfaces and not result.unreadable
