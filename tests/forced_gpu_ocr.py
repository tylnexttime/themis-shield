"""Shared by tests/conftest.py and tests/test_forced_gpu_ocr_fails_closed.py: whether a GPU device is forced for OCR,
and one scanned page to put through the capped PDF child (decided 10/12/2026: the suite is run with
the OCR device unset, with THEMIS_OCR_DEVICE=cpu and with the GPU forced). The page is drawn here; values are invented.
Not a test module (no test_ prefix): pytest does not collect it."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from themis_shield.formats import ocr

LINES = ("Referral for Mereana Tipene", "Diagnosis type 2 diabetes")      # what the page says, line by line
WORDS = ("Referral", "Mereana", "Tipene", "Diagnosis", "diabetes")         # none may leave a refused PDF
REFUSED = "pdf-too-costly"
SKIP_REASON = ("GPU OCR forced and refused inside the capped child on this machine (pdf-too-costly); "
               "the refusal is asserted in test_forced_gpu_ocr_fails_closed.py")
MARKER = "capped_child_ocr"


def forced_device() -> str | None:
    """The word the capped child is handed ("dml") when THEMIS_OCR_DEVICE forces the GPU (dml or gpu, any case, spaces
    and one pair of quotes aside); None when it is unset, blank, auto, cpu or any other value (the CPU in the child).

    The product's own reading, not a copy of it: ocr.ocr_device is the one function that reads the variable, and
    pdf_child.child_env hands the child "dml" only when that says the GPU is forced."""
    from themis_shield.formats import pdf_child
    return pdf_child.CHILD_OCR_DEVICE_FORCED if ocr.ocr_device() == "gpu" else None


def pdf_ocr_missing() -> str | None:
    """None when the OCR and PDF extras are installed; otherwise why a test of the real child cannot run."""
    if ocr.available() is not None:
        return "OCR extras not installed"
    if importlib.util.find_spec("pypdfium2") is None:
        return "PDF extra (pypdfium2) not installed"
    return None


def directml_available() -> bool:
    """ONNX Runtime offers DirectML here, so a forced GPU device really runs on the GPU."""
    try:
        import onnxruntime
    except ImportError:
        return False
    return "DmlExecutionProvider" in onnxruntime.get_available_providers()


AUTHOR = "Mereana Tipene"        # a document property holding two of WORDS (finding 5 of the pre-release review of 0.6)


def scanned_page(path: Path, author: str | None = None) -> Path:
    """A one-page PDF that is only a picture of LINES (no text layer): the capped child must render and OCR it.

    With ``author`` the PDF also carries that Author property: text the child reads without OCR (a metadata
    surface), so a refusal that let metadata through would put one of WORDS in the outputs."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (1400, 260), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(LINES):
        draw.text((40, 30 + i * 70), line, fill="black", font=font)
    if author is None:
        image.save(path, "PDF", resolution=150)
    else:
        image.save(path, "PDF", resolution=150, author=author)
    return path


def leaks_in(out: Path, pdf: bytes, words=WORDS) -> list[str]:
    """What a refused PDF left under ``out``, as fixed descriptions (empty when nothing): a copy of the file itself
    (same sha256), any file that is a PDF (begins with %PDF), or one of ``words`` in any file, read as UTF-8 and as
    UTF-16 (a PDF text string is often UTF-16BE). Every file under ``out`` is read whole, whatever its name."""
    import hashlib
    digest = hashlib.sha256(pdf).hexdigest()
    found = []
    for path in sorted(p for p in Path(out).rglob("*") if p.is_file()):
        data = path.read_bytes()
        name = path.relative_to(out).as_posix()
        if hashlib.sha256(data).hexdigest() == digest:
            found.append(f"{name}: the refused PDF itself")
        if data.lstrip()[:4] == b"%PDF":
            found.append(f"{name}: a PDF file")
        lowered = data.lower()
        for word in words:
            forms = {word.lower().encode(encoding) for encoding in ("utf-8", "utf-16-be", "utf-16-le")}
            if any(form in lowered for form in forms):
                found.append(f"{name}: the word {word!r}")
    return found


def ocr_lines(extraction) -> list[str]:
    """Every OCR line the extraction holds, in order."""
    return [line for surface in extraction.surfaces if surface.kind == "ocr" for line in surface.text.splitlines()]


def _squash(text: str) -> str:
    return "".join(text.split())


def read_correctly(extraction) -> bool:
    """The page's OCR is exactly LINES, line for line (spaces aside): a wrong, partial or extra line is not."""
    return [_squash(line) for line in ocr_lines(extraction)] == [_squash(line) for line in LINES]
