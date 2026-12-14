"""Stage zero: OCR, before any check. PDFs (text layer first, OCR for pages without one), standalone pictures, and
pictures embedded in Office, OpenDocument and Power BI files.

Engine: RapidOCR 3.x with the PP-OCRv6 models shipped in its wheel (Apache-2.0), on ONNX Runtime (MIT), DirectML on
Windows when available (THEMIS_OCR_DEVICE=cpu keeps it on the CPU; the accepted words are at OCR_DEVICE_ENV below).
PDFs through pypdfium2 (Apache-2.0 / BSD). All optional: without them, scanned pages and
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

from .base import Extraction, FormatError, Limits, check_deadline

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
GATE_OCR_THREADS = 4                   # onnxruntime intra-op threads in the gate's own process (and the Windows child)
# Set only by pdf_child.child_main from the request, never from the environment (an operator cannot set it): the POSIX
# capped child runs every thread pool OCR uses at this size (DD-65), because RLIMIT_AS counts what each thread reserves.
child_threads: int | None = None
# THEMIS_OCR_DEVICE is read from a closed list, in one place (ocr_device), after stripping spaces and one pair of
# matching quotes, case ignored (pre-release review of 0.6, finding 2: before, every text but "cpu" meant the GPU):
#   cpu                    OCR on the CPU everywhere (DirectML picks a GPU adapter itself, which may be the one a local
#                          model server is using).
#   unset, blank or auto   the default: DirectML when onnxruntime offers it in the gate's own process, else the CPU;
#                          the CPU in the capped PDF child (pdf_child.child_env).
#   dml or gpu             the GPU forced, in the capped PDF child too (where a breach of the cap is a refusal).
#   anything else          treated as cpu in both places, with one warning per process on stderr (DEVICE_WARNING: it
#                          names the variable and the accepted words, never the value).
OCR_DEVICE_ENV = "THEMIS_OCR_DEVICE"
DEVICE_WARNING = (f"themis: {OCR_DEVICE_ENV} is set to a value that is not one of `cpu`, `auto`, `dml`, `gpu`; "
                  "OCR runs on the CPU, as for `cpu`.")
_device_warned = False
_device_warning_lock = threading.Lock()


def ocr_device(environ=None) -> str:
    """THEMIS_OCR_DEVICE as one of "cpu", "auto" or "gpu" (see the table above); ``environ`` defaults to os.environ.

    The only reader of the variable: ``use_gpu`` (the gate's own process) and ``pdf_child.child_env`` (the capped
    child) both decide from this. A value outside the list is "cpu", never the GPU, and is never printed."""
    global _device_warned
    word = (os.environ if environ is None else environ).get(OCR_DEVICE_ENV, "").strip()
    if len(word) >= 2 and word[0] == word[-1] and word[0] in "\"'":
        word = word[1:-1].strip()
    word = word.lower()
    if word in ("", "auto"):
        return "auto"
    if word == "cpu":
        return "cpu"
    if word in ("dml", "gpu"):
        return "gpu"
    with _device_warning_lock:
        if not _device_warned:
            _device_warned = True
            import sys
            print(DEVICE_WARNING, file=sys.stderr)
    return "cpu"


def use_gpu(providers) -> bool:
    """Whether the engine may use DirectML, given onnxruntime's providers and THEMIS_OCR_DEVICE."""
    if ocr_device() == "cpu":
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
            threads = child_threads or GATE_OCR_THREADS
            if child_threads:
                _cap_opencv_threads(child_threads)
            params = {"Det.model_path": str(paths["det"]), "Rec.model_path": str(paths["rec"]),
                      "Cls.model_path": str(paths["cls"]), "Global.text_score": 0.3,
                      "EngineConfig.onnxruntime.intra_op_num_threads": threads,
                      "EngineConfig.onnxruntime.inter_op_num_threads": 1}
            if use_gpu(onnxruntime.get_available_providers()):
                params["EngineConfig.onnxruntime.use_dml"] = True
            _engine = RapidOCR(params=params)
        return _engine


def _cap_opencv_threads(threads: int) -> None:
    """OpenCV (rapidocr's image steps) starts one worker per visible core unless told otherwise, and OMP_NUM_THREADS
    does not reach its default pthreads pool. Only called in the capped child, so the gate's own process is unchanged."""
    try:
        import cv2
    except ImportError:
        return
    cv2.setNumThreads(int(threads))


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
        _pdf_objects(path, result, limits, form_type != raw.FORMTYPE_NONE)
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
_METADATA_REF = re.compile(rb"/Metadata[\x00\t\n\x0c\r ]+(\d{1,10})[\x00\t\n\x0c\r ]+\d{1,5}[\x00\t\n\x0c\r ]+R")
MAX_METADATA_REFS = 10_000


def _pdf_objects(path: Path, result: Extraction, limits: Limits, has_form: bool) -> None:
    """What PDFium has no API for, read from the PDF's objects: XMP metadata streams and the AcroForm field tree."""
    import mmap
    with open(path, "rb") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            return
        data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        objects = _PdfObjects(data, limits)
        # R5-10: whatever else goes wrong in one part (a RecursionError, a MemoryError, a ValueError) holds that part,
        # as _Unread does; it never refuses the whole PDF. The time budget (FormatError "over-time") still refuses.
        try:
            _xmp_metadata(data, objects, result, limits)
        except FormatError:
            raise
        except Exception:
            result.hold("XMP metadata (not read)", "xmp-metadata")
        try:
            _form_fields(objects, result, has_form)
        except FormatError:
            raise
        except Exception:
            result.hold("form fields (field tree)", "form-field-not-read")
    finally:
        objects = None
        data.close()


def _xmp_metadata(data, objects: "_PdfObjects", result: Extraction, limits: Limits) -> None:
    """XMP metadata streams (dc:creator, the edit history, producer notes): PDFium has no API for the catalog's
    /Metadata stream, so the file is scanned for stream dictionaries of /Type /Metadata or /Subtype /XML (a stream
    dictionary is never inside a compressed object stream). Unfiltered and FlateDecode streams are read, up to
    Limits.max_parsed_bytes; any other is held as "xmp-metadata".

    Then every stream a /Metadata entry points to (the catalog's, found through the object parser also when the
    catalog sits in a compressed object stream, and any other /Metadata reference in the file body) that the scan did
    not read is read too, whatever its dictionary says (DD-52: a non-conforming XMP stream), or held."""
    import zlib
    from .base import _part_text
    found = 0
    read_at: set[int] = set()
    sealed = _metadata_encrypted(objects)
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
        read_at.add(body_start)
        if sealed:                     # R5-12: its bytes are ciphertext; read, they would check nothing
            result.hold(where, "xmp-metadata")
            continue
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

    # The streams /Metadata entries point to, by object number: the catalog's first.
    targets: list[int] = []
    try:
        catalog_ref = objects.catalog_ref("Metadata")
        if catalog_ref is not None:
            targets.append(catalog_ref)
    except _Unread:
        # R5-12: an encrypted file keeps its catalog in an encrypted object stream, so the catalog cannot be read
        # whether or not it has metadata: held only when the file shows an XMP stream or a /Metadata reference.
        if not _objects_encrypted(objects) or found or _METADATA_REF.search(data):
            result.hold("XMP metadata (document catalog)", "xmp-metadata")
    for match in _METADATA_REF.finditer(data):
        number = int(match.group(1))
        if number not in targets:
            targets.append(number)
        if len(targets) > MAX_METADATA_REFS:
            result.hold("XMP metadata (references)", "over-limit")
            break
    count = 0
    for number in targets[:MAX_METADATA_REFS]:
        where = f"XMP metadata (referenced stream {count + 1})"
        try:
            stream = objects.get(_Ref(number, 0))
            if not isinstance(stream, _Stream) or stream.start in read_at:
                continue                       # not a stream (nothing to read), or already read by the scan
            read_at.add(stream.start)
            if objects.encrypted:
                raise _Unread
            decoded = objects.decode(stream)
        except _Unread:
            count += 1
            result.hold(where, "xmp-metadata")
            continue
        count += 1
        result.add(where, _part_text(decoded), "metadata")


def _objects_encrypted(objects: "_PdfObjects") -> bool:
    """The trailer has /Encrypt (True too when that cannot be told)."""
    try:
        return objects.encrypted
    except _Unread:
        return True


def _metadata_encrypted(objects: "_PdfObjects") -> bool:
    """R5-12: an encrypted file's metadata streams are encrypted too, unless its /Encrypt dictionary says
    /EncryptMetadata false. When that cannot be read: encrypted."""
    try:
        if not objects.encrypted:
            return False
        handler = objects.get(objects.trailer.get("Encrypt"))
        return not (isinstance(handler, dict) and objects.get(handler.get("EncryptMetadata")) is False)
    except _Unread:
        return True


# --------------------------------------------------------------------------------------- the AcroForm field tree
# PDFium lists form fields through their widgets, so a field with no widget on any page is invisible to it (DD-52).
# The field tree is read here from the PDF's own objects: from the catalog's /AcroForm /Fields through every /Kids.
MAX_FIELD_DEPTH = 64             # field tree levels (PDFium itself stops at 32)
MAX_FORM_FIELDS = 100_000        # field-tree nodes (kids counted as listed, so a huge /Kids array is caught at once)
_FIELD_KEYS = (("T", "name", "metadata"), ("TU", "tooltip", "metadata"), ("TM", "export name", "metadata"),
               ("V", "value", "body"), ("DV", "default value", "body"), ("RV", "rich text value", "body"),
               ("Opt", "option", "body"))
_SIGNATURE_KEYS = ("Name", "Reason", "Location", "ContactInfo")


def _form_fields(objects: "_PdfObjects", result: Extraction, has_form: bool) -> None:
    """Every field's name, tooltip, value, default value and options, whatever widgets exist. Addresses are by visit
    order ("form field 3 value"), never by object number. A tree that cannot be read fully (an unreadable stream or
    object, an encrypted document, a loop, a cap reached) is held as "form-field-not-read" with what was read kept."""
    try:
        acroform = objects.catalog_get("AcroForm")
        if acroform is None:
            if has_form:                       # PDFium sees a form the parser cannot find: never guess
                raise _Unread
            return
        if objects.encrypted:                  # field strings are encrypted; this parser does not decrypt
            raise _Unread
        if not isinstance(acroform, dict):
            raise _Unread
        fields = objects.get(acroform.get("Fields"))
        if fields is None:
            return
        if not isinstance(fields, list) or len(fields) > MAX_FORM_FIELDS:
            raise _Unread
        listed = len(fields)
        stack = [(item, 1) for item in reversed(fields)]
        seen: set[int] = set()
        number = 0
        while stack:
            item, depth = stack.pop()
            if isinstance(item, _Ref):
                if item.num in seen:           # a loop, or a node shared by two parents: not a tree
                    raise _Unread
                seen.add(item.num)
            node = objects.get(item)
            if node is None:
                continue                       # a reference to a missing object is null (PDF 32000-1, 7.3.10)
            if not isinstance(node, dict):
                raise _Unread
            number += 1
            check_deadline()
            for key, label, kind in _FIELD_KEYS:
                for text in _field_texts(objects, node.get(key)):
                    result.add(f"form field {number} {label}", text, kind)
            kids = objects.get(node.get("Kids"))
            if kids is None:
                continue
            if not isinstance(kids, list) or depth >= MAX_FIELD_DEPTH:
                raise _Unread
            listed += len(kids)
            if listed > MAX_FORM_FIELDS:
                raise _Unread
            stack.extend((kid, depth + 1) for kid in reversed(kids))
    except _Unread:
        if has_form or objects.has_acroform_hint():
            result.hold("form fields (field tree)", "form-field-not-read")


def _field_texts(objects: "_PdfObjects", value, depth: int = 0) -> list[str]:
    """The text a field entry holds: a string, a name, an array of them (options are [export, display] pairs), a
    rich-text stream, or a signature dictionary (/Name, /Reason, /Location, /ContactInfo)."""
    value = objects.get(value)
    if isinstance(value, _Str):
        return [_text(value)]
    if isinstance(value, _Name):
        return [str(value)]
    if isinstance(value, list):
        if depth >= 2:
            raise _Unread
        return [text for item in value for text in _field_texts(objects, item, depth + 1)]
    if isinstance(value, _Stream):
        return [_text(objects.decode(value))]
    if isinstance(value, dict):
        if depth >= 1:
            raise _Unread
        return [text for key in _SIGNATURE_KEYS for text in _field_texts(objects, value.get(key), depth + 1)]
    return []                                  # a number, a boolean, null: no text


# ------------------------------------------------------------------------------------------ a small PDF object parser
# pypdfium2 has no object API, so the few objects read above are parsed here: classic cross-reference tables and
# cross-reference streams (with /Prev chains and hybrid files), compressed object streams (/Type /ObjStm), indirect
# references, literal strings with escapes, hex strings, UTF-16BE (with BOM), UTF-8 (with BOM) and PDFDocEncoding.
# Bounded in every direction: nesting, objects, cross-reference entries and sections, decompressed bytes (all streams
# together: Limits.max_parsed_bytes) and time (check_deadline). Anything it cannot read fully raises _Unread, and the
# caller holds the part: it never guesses.
MAX_PDF_OBJECTS = 1_000_000      # cross-reference entries, objects loaded, objects in one object stream
MAX_OBJSTM_DEPTH = 16            # object streams loading one another (a /Length kept in the next one: R5-10)
MAX_XREF_SECTIONS = 1_000        # /Prev chain length
MAX_PDF_NESTING = 128            # arrays and dictionaries inside one object
_WS = re.compile(rb"(?:[\x00\t\n\x0c\r ]|%[^\r\n]*)*")
_REGULAR = rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]"
_NAME_TOKEN = re.compile(rb"/(" + _REGULAR + rb"*)")
_WORD = re.compile(_REGULAR + rb"+")
_NUMBER = re.compile(rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_REF_TAIL = re.compile(rb"(?:[\x00\t\n\x0c\r ]|%[^\r\n]*)+(\d+)(?:[\x00\t\n\x0c\r ]|%[^\r\n]*)+R(?!" + _REGULAR + rb")")
_HEX = re.compile(rb"<([0-9A-Fa-f\x00\t\n\x0c\r ]*)>")
_LITERAL_PLAIN = re.compile(rb"[^()\\]*")
_OBJ_HEAD = re.compile(rb"(\d{1,10})(?:[\x00\t\n\x0c\r ]|%[^\r\n]*)+(\d{1,5})(?:[\x00\t\n\x0c\r ]|%[^\r\n]*)+obj(?!"
                       + _REGULAR + rb")")
_OBJ_ANY = re.compile(rb"(?<![0-9])(\d{1,10})[\x00\t\n\x0c\r ]+(\d{1,5})[\x00\t\n\x0c\r ]+obj(?!" + _REGULAR + rb")")
_XREF_ENTRY = re.compile(rb"[\x00\t\n\x0c\r ]*(\d{1,10})[\x00\t\n\x0c\r ]+(\d{1,5})[\x00\t\n\x0c\r ]+([fn])")
_XREF_SUBSECTION = re.compile(rb"[\x00\t\n\x0c\r ]*(\d{1,10})[\x00\t\n\x0c\r ]+(\d{1,10})(?=[\x00\t\n\x0c\r ])")
_ESCAPES = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f", ord("("): b"(",
            ord(")"): b")", ord("\\"): b"\\"}
# PDFDocEncoding where it differs from Latin-1 (PDF 32000-1, Annex D.2).
_PDFDOC = dict(zip(range(0x18, 0x20), "˘ˇˆ˙˝˛˚˜"))
_PDFDOC.update(zip(range(0x80, 0xA1), "•†‡…—–ƒ⁄‹›−‰"
                                      "„“”‘’‚™ﬁﬂŁŒŠ"
                                      "ŸŽıłœšž�€"))


class _Unread(Exception):
    """The PDF's objects cannot be read fully: the caller holds the part instead of guessing."""


class _Name(str):
    pass


class _Str(bytes):
    pass


class _Keyword(bytes):
    pass


class _Ref:
    __slots__ = ("num", "gen")

    def __init__(self, num: int, gen: int):
        self.num, self.gen = num, gen


class _Stream:
    __slots__ = ("dict", "start", "buffer")

    def __init__(self, head: dict, start: int, buffer):
        self.dict, self.start, self.buffer = head, start, buffer


def _text(value: bytes) -> str:
    """A PDF text string: UTF-16BE, UTF-16LE (R5-02: some writers use FF FE, against the standard) or UTF-8 with a
    byte order mark, else PDFDocEncoding."""
    value = bytes(value)
    if value[:2] == b"\xfe\xff":
        return value[2:].decode("utf-16-be", errors="replace")
    if value[:2] == b"\xff\xfe":
        return value[2:].decode("utf-16-le", errors="replace")
    if value[:3] == b"\xef\xbb\xbf":
        return value[3:].decode("utf-8", errors="replace")
    return "".join(_PDFDOC.get(byte, chr(byte)) for byte in value)


def _name_text(raw_name: bytes) -> str:
    return re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), raw_name).decode("latin-1")


def _png_unpredict(data: bytes, columns: int, colors: int, bits: int) -> bytes:
    """Undo the PNG predictors (FlateDecode /Predictor 10 to 15): each row starts with its filter type."""
    bpp = max(1, colors * bits // 8)
    width = (columns * colors * bits + 7) // 8
    if width <= 0 or width >= len(data):
        raise _Unread                    # R5-11: a row wider than the data itself, checked before anything is allocated
    out = bytearray()
    previous = bytearray(width)
    for at in range(0, len(data), width + 1):
        if not (at // (width + 1)) & 1023:
            check_deadline()
        kind, row = data[at], bytearray(data[at + 1:at + 1 + width])
        row.extend(bytes(width - len(row)))
        if kind == 1:
            for i in range(bpp, width):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif kind == 2:
            row = bytearray((a + b) & 0xFF for a, b in zip(row, previous))
        elif kind == 3:
            for i in range(width):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(width):
                a = row[i - bpp] if i >= bpp else 0
                b, c = previous[i], (previous[i - bpp] if i >= bpp else 0)
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        elif kind != 0:
            raise _Unread
        out += row
        previous = row
    return bytes(out)


class _PdfObjects:
    """The PDF's objects, read on demand from the file (an mmap) through its cross-reference data; if that is broken,
    through a scan of the file for "N G obj" (as PDF readers repair a file)."""

    def __init__(self, data, limits: Limits):
        self.data, self.limits = data, limits
        self.budget = limits.max_parsed_bytes          # decompressed bytes left, all streams together
        self.loaded = 0
        self.cache: dict[int, object] = {}
        self.objstms: dict[int, tuple] = {}
        self.loading: set[int] = set()
        self.scanned = False
        self.xref: dict[int, tuple] | None = None
        self.trailer: dict = {}

    # ------------------------------------------------------------------------------------------------ public
    @property
    def encrypted(self) -> bool:
        self._ensure_xref()
        return self.trailer.get("Encrypt") is not None

    def catalog(self) -> dict:
        self._ensure_xref()
        catalog = self.get(self.trailer.get("Root"))
        if not isinstance(catalog, dict) and not self.scanned:
            self._scan()
            catalog = self.get(self.trailer.get("Root"))
        if not isinstance(catalog, dict):
            raise _Unread
        return catalog

    def catalog_get(self, key: str):
        return self.get(self.catalog().get(key))

    def catalog_ref(self, key: str) -> int | None:
        """The object number a catalog entry points to, or None when there is no such entry."""
        value = self.catalog().get(key)
        if value is None:
            return None
        if not isinstance(value, _Ref):
            raise _Unread                               # a stream is always indirect: this is not one
        return value.num

    def has_acroform_hint(self) -> bool:
        return re.search(rb"/AcroForm(?!" + _REGULAR + rb")", self.data) is not None

    def get(self, value):
        """``value`` with indirect references resolved (a chain of references is followed, a loop is _Unread)."""
        for _ in range(32):
            if not isinstance(value, _Ref):
                return value
            value = self._load(value.num)
        raise _Unread

    def decode(self, stream: _Stream) -> bytes:
        """A stream's data, unfiltered or FlateDecode (with a PNG predictor); any other filter is _Unread."""
        head = stream.dict
        filters = self.get(head.get("Filter"))
        params = self.get(head.get("DecodeParms"))
        if isinstance(filters, list):
            filters = [self.get(item) for item in filters]
            if len(filters) > 1:
                raise _Unread
            params = self.get(params[0]) if isinstance(params, list) and params else params
            filters = filters[0] if filters else None
        raw_data = self._raw(stream)
        if filters is None:
            return self._charge(raw_data)
        if filters != "FlateDecode":
            raise _Unread
        import zlib
        try:
            inflater = zlib.decompressobj()
            out = inflater.decompress(raw_data, self.budget + 1)
        except zlib.error:
            raise _Unread from None
        if inflater.unconsumed_tail:
            raise _Unread
        out = self._charge(out)
        if isinstance(params, dict):
            predictor = self.get(params.get("Predictor", 1))
            if predictor not in (None, 1):
                if not isinstance(predictor, int) or not 10 <= predictor <= 15:
                    raise _Unread
                values = [self.get(params.get(k, d)) for k, d in (("Columns", 1), ("Colors", 1),
                                                                    ("BitsPerComponent", 8))]
                if not all(isinstance(v, int) and 0 < v <= 1 << 20 for v in values):
                    raise _Unread
                out = _png_unpredict(out, *values)
        return out

    # ------------------------------------------------------------------------------------------------ parsing
    def parse(self, buffer, pos: int, depth: int = 0):
        """One PDF object at ``pos``: (value, position after it)."""
        if depth > MAX_PDF_NESTING:
            raise _Unread
        pos = _WS.match(buffer, pos).end()
        if pos >= len(buffer):
            raise _Unread
        first = buffer[pos]
        if first == 0x2F:                                        # /Name
            match = _NAME_TOKEN.match(buffer, pos)
            return _Name(_name_text(match.group(1))), match.end()
        if first == 0x3C:                                        # << dictionary >> or <hex string>
            if buffer[pos + 1:pos + 2] == b"<":
                pos += 2
                result: dict = {}
                while True:
                    pos = _WS.match(buffer, pos).end()
                    if buffer[pos:pos + 2] == b">>":
                        return result, pos + 2
                    if pos >= len(buffer) or buffer[pos] != 0x2F:
                        raise _Unread
                    key, pos = self.parse(buffer, pos, depth + 1)
                    value, pos = self.parse(buffer, pos, depth + 1)
                    if isinstance(value, _Keyword):
                        raise _Unread
                    result[str(key)] = value
                    if len(result) > MAX_PDF_OBJECTS:
                        raise _Unread
            match = _HEX.match(buffer, pos)
            if not match:
                raise _Unread
            digits = re.sub(rb"[^0-9A-Fa-f]", b"", match.group(1))
            if len(digits) % 2:
                digits += b"0"
            return _Str(bytes.fromhex(digits.decode("ascii"))), match.end()
        if first == 0x5B:                                        # [ array ]
            pos += 1
            items: list = []
            while True:
                pos = _WS.match(buffer, pos).end()
                if pos >= len(buffer):
                    raise _Unread
                if buffer[pos] == 0x5D:
                    return items, pos + 1
                value, pos = self.parse(buffer, pos, depth + 1)
                if isinstance(value, _Keyword):
                    raise _Unread
                items.append(value)
                if len(items) > MAX_PDF_OBJECTS:
                    raise _Unread
        if first == 0x28:                                        # (literal string)
            return self._literal(buffer, pos)
        match = _NUMBER.match(buffer, pos)
        if match:
            token = match.group(0)
            if b"." in token:
                return float(token), match.end()
            number = int(token)
            tail = _REF_TAIL.match(buffer, match.end())
            if tail and token[:1].isdigit():
                return _Ref(number, int(tail.group(1))), tail.end()
            return number, match.end()
        match = _WORD.match(buffer, pos)
        if not match:
            raise _Unread
        word = match.group(0)
        if word == b"true":
            return True, match.end()
        if word == b"false":
            return False, match.end()
        if word == b"null":
            return None, match.end()
        return _Keyword(word), match.end()

    def _literal(self, buffer, pos: int):
        out = bytearray()
        nesting, at, end, cap = 0, pos + 1, len(buffer), self.limits.max_parsed_bytes
        while at < end:
            plain = _LITERAL_PLAIN.match(buffer, at)
            out += plain.group(0)
            at = plain.end()
            if len(out) > cap:
                raise _Unread
            if at >= end:
                break
            char = buffer[at]
            if char == 0x5C:                                     # backslash
                if at + 1 >= end:
                    break
                code = buffer[at + 1]
                if code in _ESCAPES:
                    out += _ESCAPES[code]
                    at += 2
                elif 0x30 <= code <= 0x37:                       # \ddd, one to three octal digits
                    digits = 1
                    while digits < 3 and at + 1 + digits < end and 0x30 <= buffer[at + 1 + digits] <= 0x37:
                        digits += 1
                    out.append(int(bytes(buffer[at + 1:at + 1 + digits]), 8) & 0xFF)
                    at += 1 + digits
                elif code == 0x0D:                               # a backslash at the end of a line: continuation
                    at += 3 if buffer[at + 2:at + 3] == b"\n" else 2
                elif code == 0x0A:
                    at += 2
                else:                                            # an unknown escape: the backslash is ignored
                    at += 1
            elif char == 0x28:
                nesting += 1
                out.append(char)
                at += 1
            else:                                                # ")"
                if nesting == 0:
                    return _Str(bytes(out)), at + 1
                nesting -= 1
                out.append(char)
                at += 1
        raise _Unread

    def _charge(self, data: bytes) -> bytes:
        self.budget -= len(data)
        if self.budget < 0:
            raise _Unread
        return data

    def _raw(self, stream: _Stream) -> bytes:
        """A stream's raw bytes: /Length when it is right, else up to "endstream"."""
        data, start = stream.buffer, stream.start
        length = self.get(stream.dict.get("Length"))
        if isinstance(length, int) and 0 <= length and start + length <= len(data):
            after = _WS.match(data, start + length).end()
            if data[after:after + 9] == b"endstream":
                if length > self.limits.max_parsed_bytes:
                    raise _Unread
                return bytes(data[start:start + length])
        end = data.find(b"endstream", start)
        if end < 0 or end - start > self.limits.max_parsed_bytes:
            raise _Unread
        raw_data = bytes(data[start:end])
        if raw_data.endswith(b"\r\n"):
            return raw_data[:-2]
        return raw_data[:-1] if raw_data.endswith((b"\n", b"\r")) else raw_data

    def _object_at(self, offset: int, number: int | None):
        """The indirect object at ``offset`` in the file: its value, a _Stream, or _MISSING if none is there."""
        data = self.data
        if not 0 <= offset < len(data):
            return _MISSING
        match = _OBJ_HEAD.match(data, _WS.match(data, offset).end())
        if not match or (number is not None and int(match.group(1)) != number):
            return _MISSING
        value, pos = self.parse(data, match.end())
        if isinstance(value, dict):
            pos = _WS.match(data, pos).end()
            if data[pos:pos + 6] == b"stream":
                pos += 6
                if data[pos:pos + 2] == b"\r\n":
                    pos += 2
                elif data[pos:pos + 1] in (b"\n", b"\r"):
                    pos += 1
                return _Stream(value, pos, data)
        if isinstance(value, _Keyword):
            raise _Unread
        return value

    # ------------------------------------------------------------------------------------------------ objects
    def _load(self, number: int):
        if number in self.cache:
            return self.cache[number]
        self.loaded += 1
        if self.loaded > MAX_PDF_OBJECTS:
            raise _Unread
        if not self.loaded & 255:
            check_deadline()
        self._ensure_xref()
        value = self._lookup(number)
        if value is _MISSING and not self.scanned:
            self._scan()                                   # a wrong offset: repair the table, once, and look again
            value = self._lookup(number)
        if value is _MISSING:
            raise _Unread                                  # listed, but not where the file says
        self.cache[number] = value
        return value

    def _lookup(self, number: int):
        entry = self.xref.get(number)
        if entry is None or entry[0] == "free":
            return None                                    # a missing or free object is null
        if entry[0] == "at":
            return self._object_at(entry[1], number)
        return self._from_objstm(entry[1], entry[2], number)

    def _from_objstm(self, stream_number: int, index: int, number: int):
        if stream_number not in self.objstms:
            if stream_number in self.loading or len(self.loading) >= MAX_OBJSTM_DEPTH:
                raise _Unread                              # a loop, or a chain too deep to follow (R5-10)
            self.loading.add(stream_number)
            try:
                stream = self._load(stream_number)
                if not isinstance(stream, _Stream) or self.get(stream.dict.get("Type")) != "ObjStm":
                    raise _Unread
                count, first = self.get(stream.dict.get("N")), self.get(stream.dict.get("First"))
                if not (isinstance(count, int) and isinstance(first, int) and 0 <= count <= MAX_PDF_OBJECTS
                        and first >= 0):
                    raise _Unread
                data = self.decode(stream)
                header, places, pos = data[:first], {}, 0
                for _ in range(count):
                    num, pos = self.parse(header, pos)
                    off, pos = self.parse(header, pos)
                    if not (isinstance(num, int) and isinstance(off, int) and off >= 0):
                        raise _Unread
                    places.setdefault(num, first + off)
                self.objstms[stream_number] = (data, places)
            finally:
                self.loading.discard(stream_number)
        data, places = self.objstms[stream_number]
        at = places.get(number)
        if at is None:
            return _MISSING
        value, _ = self.parse(data, at)
        if isinstance(value, _Keyword):
            raise _Unread
        return value

    # ------------------------------------------------------------------------------------- cross-reference data
    def _ensure_xref(self) -> None:
        if self.xref is not None:
            return
        self.xref = {}
        try:
            self._read_xref()
        except _Unread:
            self._scan()
        if self.trailer.get("Root") is None and not self.scanned:
            self._scan()

    def _read_xref(self) -> None:
        data = self.data
        tail = max(0, len(data) - 4096)
        at = data.rfind(b"startxref", tail)
        if at < 0:
            raise _Unread
        offset, _ = self.parse(data, at + 9)
        pending, seen = [offset], set()
        while pending:
            offset = pending.pop(0)
            if not isinstance(offset, int) or offset in seen or len(seen) >= MAX_XREF_SECTIONS:
                if isinstance(offset, int) and offset in seen:
                    continue                               # a /Prev loop: every section is read once
                raise _Unread
            seen.add(offset)
            check_deadline()
            start = _WS.match(data, offset).end() if 0 <= offset < len(data) else -1
            if start < 0:
                raise _Unread
            if data[start:start + 4] == b"xref":
                trailer = self._read_table(start + 4)
                stream_at = self.get(trailer.get("XRefStm"))
                if isinstance(stream_at, int):
                    pending.insert(0, stream_at)           # hybrid file: its stream before the older sections
            else:
                trailer = self._read_stream(start)
            for key, value in trailer.items():
                self.trailer.setdefault(key, value)        # newest section first: its entries win
            previous = trailer.get("Prev")
            if previous is not None:
                pending.append(previous)

    def _add_entry(self, number: int, entry: tuple) -> None:
        if number not in self.xref:
            if len(self.xref) >= MAX_PDF_OBJECTS:
                raise _Unread
            self.xref[number] = entry

    def _read_table(self, pos: int) -> dict:
        data = self.data
        while True:
            pos = _WS.match(data, pos).end()
            if data[pos:pos + 7] == b"trailer":
                trailer, _ = self.parse(data, pos + 7)
                if not isinstance(trailer, dict):
                    raise _Unread
                return trailer
            match = _XREF_SUBSECTION.match(data, pos)
            if not match:
                raise _Unread
            first, count = int(match.group(1)), int(match.group(2))
            if count > MAX_PDF_OBJECTS:
                raise _Unread
            pos = match.end()
            for index in range(count):
                entry = _XREF_ENTRY.match(data, pos)
                if not entry:
                    raise _Unread
                pos = entry.end()
                if not index & 4095:
                    check_deadline()
                if entry.group(3) == b"n":
                    self._add_entry(first + index, ("at", int(entry.group(1))))
                else:
                    self._add_entry(first + index, ("free",))

    def _read_stream(self, pos: int) -> dict:
        stream = self._object_at(pos, None)
        if not isinstance(stream, _Stream) or self.get(stream.dict.get("Type")) != "XRef":
            raise _Unread
        head = stream.dict
        widths = self.get(head.get("W"))
        size = self.get(head.get("Size"))
        if not (isinstance(widths, list) and len(widths) == 3 and all(isinstance(w, int) and 0 <= w <= 8
                                                                       for w in widths) and isinstance(size, int)):
            raise _Unread
        index = self.get(head.get("Index")) or [0, size]
        if not isinstance(index, list) or len(index) % 2 or not all(isinstance(v, int) and v >= 0 for v in index):
            raise _Unread
        data = self.decode(stream)
        width, pos = sum(widths), 0
        if width == 0:
            raise _Unread
        for first, count in zip(index[0::2], index[1::2]):
            if count > MAX_PDF_OBJECTS:
                raise _Unread
            for k in range(count):
                if pos + width > len(data):
                    raise _Unread
                fields, at = [], pos
                for w in widths:
                    fields.append(int.from_bytes(data[at:at + w], "big") if w else None)
                    at += w
                pos += width
                kind = fields[0] if widths[0] else 1
                if not k & 4095:
                    check_deadline()
                if kind == 1:
                    self._add_entry(first + k, ("at", fields[1] or 0))
                elif kind == 2:
                    self._add_entry(first + k, ("in", fields[1] or 0, fields[2] or 0))
                else:
                    self._add_entry(first + k, ("free",))
        return {key: value for key, value in head.items() if key not in ("Length", "Filter", "DecodeParms", "W",
                                                                         "Index", "Type")}

    def _scan(self) -> None:
        """Repair: every "N G obj" in the file (the last one of a number wins, as in an incremental update), the
        objects inside every object stream found, and the trailer's /Root from a trailer or cross-reference stream."""
        self.scanned = True
        data = self.data
        found: dict[int, int] = {}
        for count, match in enumerate(_OBJ_ANY.finditer(data)):
            if not count & 4095:
                check_deadline()
            found[int(match.group(1))] = match.start()
            if len(found) > MAX_PDF_OBJECTS:
                raise _Unread
        old = self.xref or {}
        self.xref = {number: ("at", offset) for number, offset in found.items()}
        self.cache.clear()
        streams = [number for number, offset in found.items()
                   if re.search(rb"/Type[\x00\t\n\x0c\r ]*/ObjStm(?!" + _REGULAR + rb")",
                                data[offset:offset + 1024])]
        for number, entry in old.items():
            if entry[0] == "in" and number not in self.xref:
                self.xref[number] = entry
        for stream_number in streams:
            try:
                stream = self._object_at(found[stream_number], stream_number)
                if not isinstance(stream, _Stream):
                    continue
                count = self.get(stream.dict.get("N"))
                first = self.get(stream.dict.get("First"))
                if not (isinstance(count, int) and isinstance(first, int)) or count > MAX_PDF_OBJECTS:
                    continue
                header = self.decode(stream)[:first]
                pos = 0
                for index in range(count):
                    num, pos = self.parse(header, pos)
                    _, pos = self.parse(header, pos)
                    if isinstance(num, int) and num not in self.xref:
                        self.xref[num] = ("in", stream_number, index)
            except _Unread:
                continue
        if self.trailer.get("Root") is None:
            at = data.rfind(b"trailer")
            if at >= 0:
                try:
                    trailer, _ = self.parse(data, at + 7)
                    if isinstance(trailer, dict):
                        for key, value in trailer.items():
                            self.trailer.setdefault(key, value)
                except _Unread:
                    pass
        if self.trailer.get("Root") is None:
            for number, offset in sorted(found.items(), key=lambda item: -item[1]):
                if re.search(rb"/Type[\x00\t\n\x0c\r ]*/(XRef|Catalog)(?!" + _REGULAR + rb")",
                             data[offset:offset + 1024]):
                    try:
                        value = self._object_at(offset, number)
                    except _Unread:
                        continue
                    head = value.dict if isinstance(value, _Stream) else value
                    if isinstance(head, dict) and self.get(head.get("Type")) == "Catalog":
                        self.trailer["Root"] = _Ref(number, 0)
                        break
                    if isinstance(head, dict) and head.get("Root") is not None:
                        for key, item in head.items():
                            self.trailer.setdefault(key, item)
                        break


_MISSING = object()


def _has_attachments(pdf, raw) -> bool:
    try:
        return raw.FPDFDoc_GetAttachmentCount(pdf.raw) > 0
    except Exception:
        return True
