"""Shared by tests/conftest.py and tests/test_forced_gpu_ocr_fails_closed.py: whether a GPU device is forced for OCR,
and one scanned page to put through the capped PDF child (DECISIONS 10/12/2026, items 6 and 7: the suite is run with
the OCR device unset, with THEMIS_OCR_DEVICE=cpu and with the GPU forced). The page is drawn here; values are invented.
Not a test module (no test_ prefix): pytest does not collect it."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from themis_shield.formats import ocr

LINES = ("Referral for Mereana Tipene", "Diagnosis type 2 diabetes")      # what the page says, line by line
WORDS = ("Referral", "Mereana", "Tipene", "Diagnosis", "diabetes")         # none may leave a refused PDF
REFUSED = "pdf-too-costly"
SKIP_REASON = ("GPU OCR forced and refused inside the capped child on this machine (pdf-too-costly); "
               "the refusal is asserted in test_forced_gpu_ocr_fails_closed.py")
MARKER = "capped_child_ocr"


def forced_device() -> str | None:
    """THEMIS_OCR_DEVICE as set, when it asks for anything but the CPU; None when it is unset, blank or "cpu".

    The same reading as the product: ocr.use_gpu keeps OCR off the GPU only for "cpu" (any case, any spaces), and
    pdf_child.child_env passes a non-blank value to the capped child unchanged."""
    value = os.environ.get(ocr.OCR_DEVICE_ENV, "")
    if not value.strip() or value.strip().lower() == "cpu":
        return None
    return value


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


def scanned_page(path: Path) -> Path:
    """A one-page PDF that is only a picture of LINES (no text layer): the capped child must render and OCR it."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (1400, 260), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(LINES):
        draw.text((40, 30 + i * 70), line, fill="black", font=font)
    image.save(path, "PDF", resolution=150)
    return path


def ocr_lines(extraction) -> list[str]:
    """Every OCR line the extraction holds, in order."""
    return [line for surface in extraction.surfaces if surface.kind == "ocr" for line in surface.text.splitlines()]


def _squash(text: str) -> str:
    return "".join(text.split())


def read_correctly(extraction) -> bool:
    """The page's OCR is exactly LINES, line for line (spaces aside): a wrong, partial or extra line is not."""
    return [_squash(line) for line in ocr_lines(extraction)] == [_squash(line) for line in LINES]
