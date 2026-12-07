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
    boxes = []
    for box, text, score in zip(result.boxes, result.txts, result.scores):
        ys, xs = [p[1] for p in box], [p[0] for p in box]
        boxes.append((min(ys), max(ys), min(xs), text, float(score)))
    return join_rows(boxes)


def join_rows(boxes) -> list[tuple[str, float]]:
    """The engine returns one box per word or phrase. Boxes on one visual row (a box whose vertical middle lies within
    the row's first box) are one line, joined with spaces, left to right; the line's score is its lowest box's.
    One line per box split a name over lines ("Signed by\\nRavi\\nExample"), and no detector saw the name."""
    rows: list[list] = []
    for top, bottom, left, text, score in sorted(boxes, key=lambda b: (b[0], b[2])):
        middle = (top + bottom) / 2
        if rows and rows[-1][0] <= middle <= rows[-1][1]:
            rows[-1][2].append((left, text, score))
        else:
            rows.append([top, bottom, [(left, text, score)]])
    lines = []
    for _, _, items in rows:
        items.sort()
        lines.append((" ".join(text for _, text, _ in items), min(score for _, _, score in items)))
    return lines


def add_ocr(result: Extraction, address: str, lines: list[tuple[str, float]], picture: str | None = None) -> None:
    if not lines:
        return
    result.add(f"{address} (OCR)", "\n".join(text for text, _ in lines), "ocr", picture)
    low = [score for _, score in lines if score < MIN_LINE_SCORE]
    if low:
        result.hold(f"{address} ({len(low)} of {len(lines)} lines below {MIN_LINE_SCORE})", "ocr-low-confidence",
                    picture)


def is_image(data: bytes) -> bool:
    return data.startswith(_SIGNATURES) or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")


# ---------------------------------------------------------------------------------------------------- pictures as files
def _file_sha256(path: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def extract_image(path: Path, limits: Limits) -> Extraction:
    result = Extraction("image")
    sha, size = _file_sha256(path)       # the picture as a unit (themis vet decides per picture, by sha256)
    picture = result.add_picture(sha, size, "picture")
    reason = available()
    if reason:
        result.hold("picture", reason, picture)
        return result
    if size > limits.max_member_bytes:
        result.hold("picture", "image-too-large", picture)
        return result
    try:
        add_ocr(result, "picture", ocr_image(path.read_bytes(), limits.max_image_pixels), picture)
    except PictureTooLarge:
        result.hold("picture", "image-too-large", picture)
        return result
    except Exception:              # an undecodable or hostile picture is held, never a crash
        result.hold("picture", "image-not-decodable", picture)
        return result
    result.hold("picture", "picture-not-checked", picture)
    _hold_frames(result, "picture frames", path, picture)
    return result


def ocr_embedded_images(archive, result: Extraction, limits: Limits) -> None:
    """OCR every picture an Office/ODF/Power BI adapter reported, so text inside pictures is checked too. Every
    picture becomes a unit (sha256 and size), also one OCR cannot read (an EMF, an SVG) or when OCR is not installed."""
    reason = available()
    for item in list(result.unreadable):
        if item.reason != "image":
            continue
        try:
            data = archive.read(item.address)
        except KeyError:
            continue
        item.picture = result.add_picture(hashlib.sha256(data).hexdigest(), len(data), item.address)
        if not IMAGE_EXT.search(item.address):
            continue                     # EMF, WMF, SVG: held as "image" (not OCR'd), but identified
        if reason:
            item.reason = reason
            continue
        if len(data) > limits.max_member_bytes or not is_image(data):
            item.reason = "image-not-decodable"
            continue
        try:
            add_ocr(result, item.address, ocr_image(data, limits.max_image_pixels), item.picture)
            item.reason = "picture-not-checked"
        except PictureTooLarge:
            item.reason = "image-too-large"
            continue
        except Exception:
            item.reason = "image-not-decodable"
            continue
        _hold_frames(result, f"{item.address} frames", data, item.picture)


def _hold_frames(result: Extraction, address: str, data, picture: str | None) -> None:
    """A multi-page TIFF or an animated GIF: only frame 1 was OCR'd (review 2, R2-23; review 4, R4-16 for pictures
    inside Office, OpenDocument and Power BI files). ``data`` is the picture's bytes or its path."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data) as image:
            frames = getattr(image, "n_frames", 1)
        if frames > 1:
            result.hold(f"{address} 2 to {frames}", "picture-frames-not-read", picture)
    except Exception:
        result.hold(address, "image-not-decodable", picture)


# ------------------------------------------------------------------------------------------------------------------ PDF
# A PDF is read in a capped child process (pdf_child.py, R2-05); extract_pdf_here is what runs inside it.
MAX_FORM_DEPTH = 64              # form XObjects nested deeper than this are not walked: the page is held instead
MAX_PAGE_OBJECTS = 1_000_000     # objects walked per page (forms re-used many times can fan out without bound)
MAX_BOOKMARKS = 100_000
_HIDDEN_FLAGS = 0x2 | 0x20       # annotation flags Hidden and NoView: PDFium does not draw these, so OCR cannot see them


def extract_pdf(path: Path, limits: Limits) -> Extraction:
    """Extract a PDF in a child process with a hard memory cap and a timeout; over either: "pdf-too-costly". PDFium is
    never loaded in this process; the child reports "pdf-reader-unavailable" when it is not installed."""
    from . import pdf_child
    return pdf_child.run(path, limits)


def extract_pdf_here(path: Path, limits: Limits) -> Extraction:  # noqa: C901
    """The PDF adapter itself. Runs in the capped child; never call it in the gate's own process."""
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
        form_type = raw.FPDF_GetFormType(pdf.raw)
        if form_type in (raw.FORMTYPE_XFA_FULL, raw.FORMTYPE_XFA_FOREGROUND):
            # An XFA form keeps its fields and data in an XML stream PDFium does not lay out here: the pages show a
            # placeholder, so the form's content would never be seen.
            result.hold("XFA form data", "xfa-form")
        form = None
        if form_type != raw.FORMTYPE_NONE:
            # The form environment must exist before any page is loaded: it reads field values that sit on a parent
            # field (widget kids) and draws the fields when a page is rendered.
            try:
                pdf.init_forms()
                form = pdf.formenv.raw if pdf.formenv else None
            except Exception:
                form = None
            if form is None:
                result.hold("form fields", "form-field-not-read")
        _xmp_metadata(path, result, limits)
        _outline(pdf, raw, result)
        ocr_reason: list = []                  # computed on first need: the OCR engine is not loaded for text PDFs

        def reason_now():
            if not ocr_reason:
                ocr_reason.append(available())
            return ocr_reason[0]

        pages = len(pdf)
        if pages > limits.max_pdf_pages:
            result.hold(f"pages {limits.max_pdf_pages + 1} to {pages}", "over-limit")
        for index in range(min(pages, limits.max_pdf_pages)):
            page = pdf[index]
            number = index + 1
            textpage = page.get_textpage()
            text = textpage.get_text_bounded()
            textpage.close()
            first = len(result.surfaces)       # this page's own surfaces start here (R4-04)
            result.add(f"page {number}", text)
            top = [raw.FPDFPage_GetObject(page.raw, i) for i in range(max(raw.FPDFPage_CountObjects(page.raw), 0))]
            images, complete = _count_pictures(raw, top)
            if not complete:
                result.hold(f"page {number}", "picture-depth")
            annot_images, appearances = _annotations(pdf, page, raw, result, number, form)
            images += annot_images
            needs_ocr = len(text.strip()) < MIN_PAGE_TEXT
            if not (needs_ocr or images or appearances):
                page.close()
                continue
            label = " (scanned)" if needs_ocr else f" ({images} pictures)" if images else " (annotation appearances)"
            where = f"page {number}{label}"
            reason = reason_now()
            if reason:
                if needs_ocr or images:
                    result.hold(where, reason)
                if appearances:
                    result.hold(f"page {number} (annotation appearances)", "annotation-appearance")
                page.close()
                continue
            width, height = page.get_size()
            scale = min(RENDER_DPI / 72, math.sqrt(limits.max_image_pixels / max(width * height, 1.0)))
            picture = None
            if scale < 1.0:                    # below 72 dpi the OCR would only guess: hold, do not render
                result.hold(where, "page-too-large")
                page.close()
                continue
            try:
                # Annotations and form fields drawn: a stamp, a signature or a FreeText box shows what it shows.
                bitmap = page.render(scale=scale, draw_annots=True, may_draw_forms=True)
                try:
                    suffix = " (scanned)" if needs_ocr else " pictures" if images else " annotation appearances"
                    pil = bitmap.to_pil()
                    if needs_ocr or images:
                        # The unit for a PDF is the page as rendered: sha256 over its pixels (PDFium renders the
                        # same page to the same pixels), size = the rendered bytes.
                        pixels = pil.tobytes()
                        picture = result.add_picture(
                            hashlib.sha256(f"{pil.mode} {pil.width}x{pil.height}\n".encode() + pixels).hexdigest(),
                            len(pixels), where)
                        del pixels
                    add_ocr(result, f"page {number}{suffix}", ocr_image(pil), picture)
                finally:
                    bitmap.close()
                if needs_ocr or images:
                    result.hold(where, "picture-not-checked", picture)
            except Exception:          # a page that cannot be rendered or read is held, never a crash
                result.hold(where, "page-not-rendered")
            if picture is not None:
                _tag_page(result, first, picture)
            page.close()
        if _has_attachments(pdf, raw):
            result.hold("embedded files", "embedded-object")
    finally:
        pdf.close()
    return result


def _tag_page(result: Extraction, first: int, picture: str) -> None:
    """A page that is a picture unit: its text layer (visible or invisible, render mode 3: a scanner's searchable
    layer), its annotations and its links carry the page's sha256 too, so withholding the page withholds everything
    drawn on it, not only its OCR (review 4, R4-04). Holds are not tagged: a decision on the page does not settle them."""
    for surface in result.surfaces[first:]:
        if surface.picture is None:
            surface.picture = picture


def _count_pictures(raw, objects) -> tuple[int, bool]:
    """Pictures among ``objects`` and inside their form XObjects, at any depth (R2-12: get_objects(max_depth=3) missed
    a picture four forms deep). Returns (count, walked completely); not complete means held as "picture-depth"."""
    images, walked = 0, 0
    stack = [(obj, 1) for obj in objects if obj]
    while stack:
        obj, depth = stack.pop()
        walked += 1
        if walked > MAX_PAGE_OBJECTS:
            return images, False
        kind = raw.FPDFPageObj_GetType(obj)
        if kind == raw.FPDF_PAGEOBJ_IMAGE:
            images += 1
        elif kind == raw.FPDF_PAGEOBJ_FORM:
            if depth >= MAX_FORM_DEPTH:
                return images, False
            for i in range(max(raw.FPDFFormObj_CountObjects(obj), 0)):
                child = raw.FPDFFormObj_GetObject(obj, i)
                if child:
                    stack.append((child, depth + 1))
    return images, True


def _wide(function, *args) -> str:
    """A UTF-16LE string from a PDFium getter that takes (..., buffer, length) and returns the byte length."""
    import ctypes
    size = function(*args, None, 0)
    if size <= 2:
        return ""
    buffer = ctypes.create_string_buffer(size)
    function(*args, ctypes.cast(buffer, function.argtypes[-2]), size)
    return buffer.raw[: size - 2].decode("utf-16-le", errors="replace")


def _narrow(function, *args, encoding: str = "utf-8") -> str:
    """A NUL-terminated byte string (a URI is 7-bit ASCII, a file path UTF-8) from a PDFium getter."""
    import ctypes
    size = function(*args, None, 0)
    if size <= 1:
        return ""
    buffer = ctypes.create_string_buffer(size)
    function(*args, buffer, size)
    return buffer.raw[: size - 1].decode(encoding, errors="replace")


def _action_target(pdf, raw, action, result: Extraction, address: str) -> None:
    """The target of a link or bookmark action: a URI (mailto: names people) or a file path."""
    if not action:
        return
    kind = raw.FPDFAction_GetType(action)
    if kind == raw.PDFACTION_URI:
        result.add(address, _narrow(raw.FPDFAction_GetURIPath, pdf.raw, action, encoding="latin-1"), "metadata")
    elif kind in (raw.PDFACTION_LAUNCH, raw.PDFACTION_REMOTEGOTO, raw.PDFACTION_EMBEDDEDGOTO):
        result.add(address, _narrow(raw.FPDFAction_GetFilePath, action), "metadata")


def _outline(pdf, raw, result: Extraction) -> None:
    """Bookmarks (outline titles) and their link targets, walked without recursion and without revisiting a node."""
    import ctypes
    seen: set[int] = set()
    stack = [raw.FPDFBookmark_GetFirstChild(pdf.raw, None)]
    count = 0
    while stack:
        bookmark = stack.pop()
        while bookmark:
            key = ctypes.cast(bookmark, ctypes.c_void_p).value
            if key in seen:
                break
            seen.add(key)
            count += 1
            if count > MAX_BOOKMARKS:
                result.hold(f"bookmarks {MAX_BOOKMARKS + 1} on", "over-limit")
                return
            result.add(f"bookmark {count}", _wide(raw.FPDFBookmark_GetTitle, bookmark), "metadata")
            _action_target(pdf, raw, raw.FPDFBookmark_GetAction(bookmark), result, f"bookmark {count} link")
            child = raw.FPDFBookmark_GetFirstChild(pdf.raw, bookmark)
            if child:
                stack.append(child)
            bookmark = raw.FPDFBookmark_GetNextSibling(pdf.raw, bookmark)


def _annotations(pdf, page, raw, result: Extraction, number: int, form) -> tuple[int, int]:
    """Annotation text (comments, notes, rich text, form-field names and values, link targets): read through PDFium's
    raw API. Returns (pictures in appearance streams, annotations with a visible appearance): the caller renders and
    OCRs such a page with annotations drawn, or holds it. An appearance PDFium does not draw (Hidden, NoView) is held
    here: it can carry text or a picture no one would see on the page."""
    pictures = appearances = 0
    for i in range(max(raw.FPDFPage_GetAnnotCount(page.raw), 0)):
        annot = raw.FPDFPage_GetAnnot(page.raw, i)
        if not annot:
            continue
        where = f"page {number} annotation {i + 1}"
        try:
            for key in (b"Contents", b"T", b"V", b"RC", b"Subj", b"TU"):
                value = _wide(raw.FPDFAnnot_GetStringValue, annot, key)
                if value:
                    result.add(f"{where} {key.decode()}", value, "metadata" if key == b"T" else "comment")
            subtype = raw.FPDFAnnot_GetSubtype(annot)
            if subtype == raw.FPDF_ANNOT_WIDGET and form:
                # The field's own name and value, also when they sit on a parent field (a widget is often a kid).
                result.add(f"{where} field name", _wide(raw.FPDFAnnot_GetFormFieldName, form, annot), "metadata")
                result.add(f"{where} field tooltip", _wide(raw.FPDFAnnot_GetFormFieldAlternateName, form, annot),
                           "metadata")
                result.add(f"{where} field value", _wide(raw.FPDFAnnot_GetFormFieldValue, form, annot), "body")
            if subtype == raw.FPDF_ANNOT_LINK:
                link = raw.FPDFAnnot_GetLink(annot)
                if link:
                    _action_target(pdf, raw, raw.FPDFLink_GetAction(link), result, f"{where} link")
            objects = max(raw.FPDFAnnot_GetObjectCount(annot), 0)
            has_appearance = objects > 0 or raw.FPDFAnnot_GetAP(
                annot, raw.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None, 0) > 2
            if not has_appearance:
                continue
            if raw.FPDFAnnot_GetFlags(annot) & _HIDDEN_FLAGS:
                result.hold(where, "annotation-appearance")
                continue
            appearances += 1
            found, complete = _count_pictures(raw, [raw.FPDFAnnot_GetObject(annot, j) for j in range(objects)])
            pictures += found
            if not complete:
                result.hold(where, "picture-depth")
        finally:
            raw.FPDFPage_CloseAnnot(annot)
    return pictures, appearances


_STREAM = re.compile(rb">>\s*stream\r?\n")
_XMP_DICT = re.compile(rb"/Type\s*/Metadata\b|/Subtype\s*/XML\b")
_LENGTH = re.compile(rb"/Length\s+(\d+)(?!\s+\d+\s+R)")
_FILTER = re.compile(rb"/Filter\s*(\[[^\]]*\]|/\w+)")
_METADATA_REF = re.compile(rb"/Metadata\s+\d+\s+\d+\s+R")


def _xmp_metadata(path: Path, result: Extraction, limits: Limits) -> None:
    """XMP metadata streams (dc:creator, the edit history, producer notes): PDFium has no API for the catalog's
    /Metadata stream, so the file is scanned for stream dictionaries of /Type /Metadata or /Subtype /XML (a stream
    dictionary is never inside a compressed object stream). Unfiltered and FlateDecode streams are read, up to
    Limits.max_parsed_bytes; any other is held as "xmp-metadata", as is a /Metadata reference with no stream found."""
    import mmap
    import zlib
    from .base import _part_text
    with open(path, "rb") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            return
        data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        found = 0
        for match in _STREAM.finditer(data):
            start = match.start()
            head = data[max(0, start - 8192):start + 2]
            obj = head.rfind(b" obj")
            head = head[obj:] if obj >= 0 else head
            if not _XMP_DICT.search(head):
                continue
            found += 1
            where = f"XMP metadata {found}"
            body_start = match.end()
            length = _LENGTH.search(head)
            if length and body_start + int(length.group(1)) <= len(data):
                body = data[body_start:body_start + int(length.group(1))]
            else:
                end = data.find(b"endstream", body_start)
                body = data[body_start:end if end >= 0 else len(data)]
            filters = _FILTER.search(head)
            names = re.findall(rb"/(\w+)", filters.group(1)) if filters else []
            if not names:
                decoded = bytes(body)
            elif names == [b"FlateDecode"] and b"/Predictor" not in head:
                try:
                    inflater = zlib.decompressobj()
                    decoded = inflater.decompress(body, limits.max_parsed_bytes)
                    if inflater.unconsumed_tail:
                        result.hold(where, "xmp-metadata")
                        continue
                except zlib.error:
                    result.hold(where, "xmp-metadata")
                    continue
            else:
                result.hold(where, "xmp-metadata")
                continue
            if len(decoded) > limits.max_parsed_bytes:
                result.hold(where, "xmp-metadata")
                continue
            result.add(where, _part_text(decoded), "metadata")
        if not found and _METADATA_REF.search(data):
            result.hold("XMP metadata", "xmp-metadata")
    finally:
        data.close()


def _has_attachments(pdf, raw) -> bool:
    try:
        return raw.FPDFDoc_GetAttachmentCount(pdf.raw) > 0
    except Exception:
        return True
