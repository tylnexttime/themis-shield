"""Review 5, R5-10, R5-11 and R5-12 (DD-52, the bounded PDF object parser).

- R5-10: a chain of object streams is followed only so deep (MAX_OBJSTM_DEPTH), and any other exception while reading
  the XMP metadata or the field tree holds that part instead of refusing the whole PDF.
- R5-11: a PNG predictor row wider than the data is _Unread before anything is allocated.
- R5-12: an encrypted PDF is held for XMP only when it shows an XMP stream or a /Metadata reference, and a scanned XMP
  stream of an encrypted file is not read (its bytes are ciphertext) unless /EncryptMetadata is false.

Every PDF is built here by hand; every value is invented.
"""

from __future__ import annotations

import importlib.util
import os
import zlib

import pytest

from themis_shield.formats import extract
from themis_shield.formats import ocr
from themis_shield.formats.base import DEFAULT_LIMITS, Extraction

from r5_pdf_builders import PAGE, _chain_pdf, _pdf, _xref_stream_pdf


def _objects(path):
    result = Extraction("pdf")
    ocr._pdf_objects(path, result, DEFAULT_LIMITS, False)
    return result


def _held(result):
    return [(u.address, u.reason) for u in result.unreadable]


# ------------------------------------------------------------------------------------- R5-10 chains and other errors
def test_control_a_short_chain_of_object_streams_is_read(tmp_path):
    path = tmp_path / "chain5.pdf"
    path.write_bytes(_chain_pdf(5))
    assert _held(_objects(path)) == []


def test_a_long_chain_of_object_streams_holds_the_part(tmp_path):
    path = tmp_path / "chain400.pdf"
    path.write_bytes(_chain_pdf(400))
    assert ("XMP metadata (document catalog)", "xmp-metadata") in _held(_objects(path))


@pytest.mark.skipif(importlib.util.find_spec("pypdfium2") is None,
                    reason="PDF extra (pypdfium2) not installed: extract() refuses every PDF without it")
def test_a_long_chain_of_object_streams_does_not_refuse_the_pdf(tmp_path):
    path = tmp_path / "chain400.pdf"
    path.write_bytes(_chain_pdf(400))
    extraction = extract(path)                         # no FormatError("adapter-error")
    assert ("XMP metadata (document catalog)", "xmp-metadata") in _held(extraction)


@pytest.mark.parametrize("part, error", [("_xmp_metadata", RecursionError), ("_xmp_metadata", MemoryError),
                                         ("_form_fields", RecursionError), ("_form_fields", ValueError)])
def test_any_other_error_holds_that_part(tmp_path, monkeypatch, part, error):
    def boom(*_args, **_kwargs):
        raise error
    monkeypatch.setattr(ocr, part, boom)
    path = tmp_path / "plain.pdf"
    path.write_bytes(_pdf({1: b"<< /Type /Catalog /Pages 2 0 R >>", **PAGE}))
    held = _held(_objects(path))
    assert held == [("XMP metadata (not read)", "xmp-metadata")] if part == "_xmp_metadata" \
        else held == [("form fields (field tree)", "form-field-not-read")]


# --------------------------------------------------------------------------------------- R5-11 the predictor's width
def test_a_predictor_row_wider_than_the_data_is_unread_before_allocating():
    with pytest.raises(ocr._Unread):
        ocr._png_unpredict(b"\x00" * 30, 1 << 20, 1 << 20, 8)


def test_a_huge_predictor_width_holds_the_xmp_not_the_pdf(tmp_path):
    raw = zlib.compress(b"\x00" + b"x" * 20)
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R /Metadata 4 0 R >>", **PAGE,
            4: b"<< /Filter /FlateDecode /DecodeParms << /Predictor 12 /Columns 1048576 /Colors 1048576 >> "
               b"/Length %d >>\nstream\n" % len(raw) + raw + b"\nendstream"}
    path = tmp_path / "predictor.pdf"
    path.write_bytes(_pdf(objs))
    assert ("XMP metadata (referenced stream 1)", "xmp-metadata") in _held(_objects(path))


def test_control_an_ordinary_predictor_is_still_undone():
    rows = b"\x00abc" + b"\x02\x01\x01\x01"             # filter None, then Up
    assert ocr._png_unpredict(rows, 3, 1, 8) == b"abcbcd"


# ------------------------------------------------------------------------------------------------- R5-12 encryption
def _encrypted(extra_objects: dict | None = None, handler: bytes = b"<< /Filter /Standard /V 4 /R 4 /Length 128 >>",
               encrypt: bool = True) -> bytes:
    cipher = os.urandom(64)
    stream = (b"<< /Type /ObjStm /N 1 /First 4 /Filter /FlateDecode /Length %d >>\nstream\n" % len(cipher) + cipher
              + b"\nendstream")
    data = _xref_stream_pdf({10: stream, 11: handler, **PAGE, **(extra_objects or {})}, {1: (10, 0)}, 1)
    return data.replace(b"/Root 1 0 R", b"/Root 1 0 R /Encrypt 11 0 R") if encrypt else data


XMP = b"<x:xmpmeta><dc:creator>Mara Lindahl</dc:creator></x:xmpmeta>"
XMP_STREAM = {12: b"<< /Type /Metadata /Subtype /XML /Length %d >>\nstream\n" % len(XMP) + XMP + b"\nendstream"}


def test_an_encrypted_pdf_with_no_metadata_gets_no_xmp_hold(tmp_path):
    path = tmp_path / "encrypted.pdf"
    path.write_bytes(_encrypted())
    assert not any(reason == "xmp-metadata" for _, reason in _held(_objects(path)))


def test_control_the_same_pdf_unencrypted_is_held_for_its_unreadable_catalog(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(_encrypted(encrypt=False))
    assert ("XMP metadata (document catalog)", "xmp-metadata") in _held(_objects(path))


def test_an_encrypted_pdf_with_an_xmp_stream_holds_it_and_does_not_read_it(tmp_path):
    path = tmp_path / "encrypted-xmp.pdf"
    path.write_bytes(_encrypted(XMP_STREAM))
    result = _objects(path)
    assert ("XMP metadata 1", "xmp-metadata") in _held(result)
    assert not any("Mara Lindahl" in s.text for s in result.surfaces)      # ciphertext is never "read"


def test_an_encrypted_pdf_whose_metadata_is_not_encrypted_reads_it(tmp_path):
    path = tmp_path / "open-xmp.pdf"
    path.write_bytes(_encrypted(XMP_STREAM, handler=b"<< /Filter /Standard /V 4 /R 4 /Length 128 "
                                                    b"/EncryptMetadata false >>"))
    result = _objects(path)
    assert any("Mara Lindahl" in s.text for s in result.surfaces)
    assert ("XMP metadata 1", "xmp-metadata") not in _held(result)


def test_an_encrypted_pdf_with_a_raw_metadata_reference_is_held(tmp_path):
    path = tmp_path / "encrypted-ref.pdf"
    path.write_bytes(_encrypted({13: b"<< /Type /Page /Metadata 14 0 R >>"}))
    assert ("XMP metadata (document catalog)", "xmp-metadata") in _held(_objects(path))
