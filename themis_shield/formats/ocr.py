"""Stage zero: OCR, before any check. PDFs (text layer first, OCR for pages without one), standalone pictures, and
pictures embedded in Office, OpenDocument and Power BI files.

Engine: RapidOCR 3.x with the PP-OCRv6 models shipped in its wheel (Apache-2.0), on ONNX Runtime (MIT), DirectML on
Windows when available (THEMIS_OCR_DEVICE=cpu keeps it on the CPU). PDFs through pypdfium2 (Apache-2.0 / BSD). All optional: without them, scanned pages and
pictures are held as "ocr-unavailable", never treated as empty. Nothing is downloaded at run time: the model files are
pinned by sha256 (MODEL_SHA256) and the engine refuses to start if they differ.

OCR text becomes surfaces (kind "ocr") so detection reads it; the picture itself is still reported unreadable
("picture-not-checked": OCR cannot see a face, a signature or a photo), so a file with pictures is held for a person.
Lines below MIN_LINE_SCORE are kept as surfaces AND hold the file ("ocr-low-confidence"): a mis-read value cannot be
trusted to have been found.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import re
import threading
from pathlib import Path

from .base import Extraction, FormatError, Limits

# Thread caps must be set before onnxruntime is imported, or they are silently ignored (ocr-scan-local's lesson:
# one session per core on every core made a 24-core workstation unresponsive).
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "4")

# The PP-OCRv6 small models shipped in the rapidocr 3.9.2 wheel (verified 06/12/2026). A different file refuses to run.
MODEL_SHA256: dict[str, str] = {
    "det": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "rec": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    "cls": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
}
MIN_PAGE_TEXT = 40                     # characters of text layer below which a PDF page is OCR'd
MIN_LINE_SCORE = 0.75
RENDER_DPI = 200
IMAGE_EXT = re.compile(r"\.(png|jpe?g|gif|bmp|tiff?|webp)$", re.IGNORECASE)
_SIGNATURES = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"II*\x00", b"MM\x00*")

_engine = None
_engine_lock = threading.Lock()
# THEMIS_OCR_DEVICE=cpu keeps OCR off the GPU (DirectML picks a GPU adapter itself, which may be the one a local model
# server is using). Any other value, or unset, means "auto": DirectML when onnxruntime offers it, else the CPU.
OCR_DEVICE_ENV = "THEMIS_OCR_DEVICE"


def use_gpu(providers) -> bool:
    """Whether the engine may use DirectML, given onnxruntime's providers and THEMIS_OCR_DEVICE."""
    if os.environ.get(OCR_DEVICE_ENV, "").strip().lower() == "cpu":
        return False
    return "DmlExecutionProvider" in providers


def _model_paths() -> dict[str, Path]:
    import rapidocr
    root = Path(rapidocr.__file__).parent / "models"
    return {"det": root / "PP-OCRv6_det_small.onnx", "rec": root / "PP-OCRv6_rec_small.onnx",
            "cls": root / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"}


def model_manifest() -> dict[str, str]:
    """sha256 of each model file, for pinning (themis records it in the vetting record)."""
    return {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in _model_paths().items()}


def available() -> str | None:
    """None when OCR can run; otherwise a fixed reason."""
    try:
        import onnxruntime  # noqa: F401
        import rapidocr     # noqa: F401
    except ImportError:
        return "ocr-unavailable"
    paths = _model_paths()
    if not all(p.is_file() for p in paths.values()):
        return "ocr-models-missing"
    if MODEL_SHA256 and model_manifest() != MODEL_SHA256:
        return "ocr-models-changed"
    return None


def _get_engine():
    global _engine
    with _engine_lock:
        if _engine is None:
            import onnxruntime
            from rapidocr import RapidOCR
            paths = _model_paths()
            params = {"Det.model_path": str(paths["det"]), "Rec.model_path": str(paths["rec"]),
                      "Cls.model_path": str(paths["cls"]), "Global.text_score": 0.3,
                      "EngineConfig.onnxruntime.intra_op_num_threads": 4,
                      "EngineConfig.onnxruntime.inter_op_num_threads": 1}
            if use_gpu(onnxruntime.get_available_providers()):
                params["EngineConfig.onnxruntime.use_dml"] = True
            _engine = RapidOCR(params=params)
        return _engine


class PictureTooLarge(Exception):
    pass


def ocr_image(image, max_pixels: int | None = None) -> list[tuple[str, float]]:
    """(line text, score) in reading order: top to bottom, then left to right.

    ``max_pixels`` is checked from the header, before the picture is decoded (a small file can declare a huge
    picture: a decompression bomb)."""
    import numpy as np
    from PIL import Image
    if isinstance(image, (bytes, bytearray)):
        image = Image.open(io.BytesIO(image))
    if max_pixels is not None and image.width * image.height > max_pixels:
        raise PictureTooLarge
    image = image.convert("RGB")
    result = _get_engine()(np.asarray(image))
    if result is None or getattr(result, "txts", None) is None:
        return []
    lines = []
    for box, text, score in zip(result.boxes, result.txts, result.scores):
        top = min(p[1] for p in box)
        left = min(p[0] for p in box)
        lines.append((round(top / 12), left, text, float(score)))
    lines.sort()
    return [(text, score) for _, _, text, score in lines]


def add_ocr(result: Extraction, address: str, lines: list[tuple[str, float]]) -> None:
    if not lines:
        return
    result.add(f"{address} (OCR)", "\n".join(text for text, _ in lines), "ocr")
    low = [score for _, score in lines if score < MIN_LINE_SCORE]
    if low:
        result.hold(f"{address} ({len(low)} of {len(lines)} lines below {MIN_LINE_SCORE})", "ocr-low-confidence")


def is_image(data: bytes) -> bool:
    return data.startswith(_SIGNATURES) or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")


# ---------------------------------------------------------------------------------------------------- pictures as files
def extract_image(path: Path, limits: Limits) -> Extraction:
    result = Extraction("image")
    reason = available()
    if reason:
        result.hold("picture", reason)
        return result
    if path.stat().st_size > limits.max_member_bytes:
        result.hold("picture", "image-too-large")
        return result
    try:
        add_ocr(result, "picture", ocr_image(path.read_bytes(), limits.max_image_pixels))
    except PictureTooLarge:
        result.hold("picture", "image-too-large")
        return result
    except Exception:              # an undecodable or hostile picture is held, never a crash
        result.hold("picture", "image-not-decodable")
        return result
    result.hold("picture", "picture-not-checked")
    return result


def ocr_embedded_images(archive, result: Extraction, limits: Limits) -> None:
    """OCR every picture an Office/ODF/Power BI adapter reported, so text inside pictures is checked too."""
    reason = available()
    for item in list(result.unreadable):
        if item.reason != "image" or not IMAGE_EXT.search(item.address):
            continue
        if reason:
            item.reason = reason
            continue
        try:
            data = archive.read(item.address)
        except KeyError:
            continue
        if len(data) > limits.max_member_bytes or not is_image(data):
            item.reason = "image-not-decodable"
            continue
        try:
            add_ocr(result, item.address, ocr_image(data, limits.max_image_pixels))
            item.reason = "picture-not-checked"
        except PictureTooLarge:
            item.reason = "image-too-large"
        except Exception:
            item.reason = "image-not-decodable"


# ------------------------------------------------------------------------------------------------------------------ PDF
def extract_pdf(path: Path, limits: Limits) -> Extraction:
    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as raw
    except ImportError:
        raise FormatError("pdf-reader-unavailable") from None
    result = Extraction("pdf")
    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as error:
        raise FormatError("encrypted" if "password" in str(error).lower() else "bad-pdf") from None
    try:
        for key, value in (pdf.get_metadata_dict() or {}).items():
            if key not in ("CreationDate", "ModDate") and value:
                result.add(f"document properties: {key}", value, "metadata")
        if raw.FPDF_GetFormType(pdf.raw) in (raw.FORMTYPE_XFA_FULL, raw.FORMTYPE_XFA_FOREGROUND):
            # An XFA form keeps its fields and data in an XML stream PDFium does not lay out here: the pages show a
            # placeholder, so the form's content would never be seen.
            result.hold("XFA form data", "xfa-form")
        ocr_reason = available()
        pages = len(pdf)
        if pages > limits.max_pdf_pages:
            result.hold(f"pages {limits.max_pdf_pages + 1} to {pages}", "over-limit")
        for index in range(min(pages, limits.max_pdf_pages)):
            page = pdf[index]
            number = index + 1
            textpage = page.get_textpage()
            text = textpage.get_text_bounded()
            textpage.close()
            result.add(f"page {number}", text)
            images = sum(1 for obj in page.get_objects(max_depth=3) if obj.type == raw.FPDF_PAGEOBJ_IMAGE)
            _annotations(page, raw, result, number)
            needs_ocr = len(text.strip()) < MIN_PAGE_TEXT
            if needs_ocr or images:
                if ocr_reason:
                    result.hold(f"page {number}" + (" (scanned)" if needs_ocr else f" ({images} pictures)"),
                                ocr_reason)
                else:
                    where = f"page {number}" + (" (scanned)" if needs_ocr else f" ({images} pictures)")
                    width, height = page.get_size()
                    scale = min(RENDER_DPI / 72, math.sqrt(limits.max_image_pixels / max(width * height, 1.0)))
                    if scale < 1.0:                    # below 72 dpi the OCR would only guess: hold, do not render
                        result.hold(where, "page-too-large")
                        page.close()
                        continue
                    try:
                        bitmap = page.render(scale=scale)
                        try:
                            add_ocr(result, f"page {number}" + (" (scanned)" if needs_ocr else " pictures"),
                                    ocr_image(bitmap.to_pil()))
                        finally:
                            bitmap.close()
                        result.hold(where, "picture-not-checked")
                    except Exception:      # a page that cannot be rendered or read is held, never a crash
                        result.hold(where, "page-not-rendered")
            page.close()
        if _has_attachments(pdf, raw):
            result.hold("embedded files", "embedded-object")
    finally:
        pdf.close()
    return result


def _annotations(page, raw, result: Extraction, number: int) -> None:
    """Annotation text (comments, notes, form-field values): read through PDFium's raw API."""
    import ctypes
    count = raw.FPDFPage_GetAnnotCount(page.raw)
    for i in range(count):
        annot = raw.FPDFPage_GetAnnot(page.raw, i)
        if not annot:
            continue
        try:
            for key in (b"Contents", b"T", b"V"):
                size = raw.FPDFAnnot_GetStringValue(annot, key, None, 0)
                if size > 2:
                    buffer = ctypes.create_string_buffer(size)
                    raw.FPDFAnnot_GetStringValue(annot, key, ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ushort)), size)
                    value = buffer.raw[: size - 2].decode("utf-16-le", errors="replace")
                    kind = "metadata" if key == b"T" else "comment"
                    result.add(f"page {number} annotation {i + 1} {key.decode()}", value, kind)
        finally:
            raw.FPDFPage_CloseAnnot(annot)


def _has_attachments(pdf, raw) -> bool:
    try:
        return raw.FPDFDoc_GetAttachmentCount(pdf.raw) > 0
    except Exception:
        return True
