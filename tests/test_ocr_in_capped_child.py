"""OCR inside the capped PDF child (finding of 10/12/2026). With DirectML the child's job commit reached the 1,536 MB
cap and every scanned PDF was refused "pdf-too-costly"; the child now runs OCR on the CPU unless THEMIS_OCR_DEVICE is
set, and a value the user sets still reaches the child unchanged. Every picture is drawn here; values are invented."""

from __future__ import annotations

import importlib.util
import os

import pytest

from themis_shield.formats import extract, ocr, pdf_child
from themis_shield.formats.base import DEFAULT_LIMITS


# --------------------------------------------------------------------------------- the child's device (no extras needed)
def test_the_child_ocrs_on_the_cpu_when_the_device_is_not_set():
    env = pdf_child.child_env({"PATH": "x", "PYTHONPATH": "elsewhere"})
    assert env[ocr.OCR_DEVICE_ENV] == "cpu"
    assert "PYTHONPATH" not in env and env["PATH"] == "x"
    assert pdf_child.child_env({ocr.OCR_DEVICE_ENV: "  "})[ocr.OCR_DEVICE_ENV] == "cpu"   # blank is unset


@pytest.mark.parametrize("value", ["auto", "dml", "gpu", " CPU ", "cpu"])
def test_a_device_the_user_set_reaches_the_child_unchanged(value):
    assert pdf_child.child_env({ocr.OCR_DEVICE_ENV: value})[ocr.OCR_DEVICE_ENV] == value


def test_the_parent_keeps_its_own_device_choice(monkeypatch):
    """Only the child's environment changes: OCR in the gate's own process (pictures as files, pictures inside Office
    files) keeps "auto"."""
    monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    pdf_child.child_env()
    assert ocr.OCR_DEVICE_ENV not in os.environ
    assert ocr.use_gpu(["DmlExecutionProvider", "CPUExecutionProvider"]) is True


@pytest.mark.parametrize("value, expected", [(None, "cpu"), ("auto", "auto"), ("dml", "dml")])
def test_run_hands_the_child_that_environment(tmp_path, monkeypatch, value, expected):
    """What pdf_child.run passes to the capped launcher (and so to the child's Popen) carries the device."""
    if value is None:
        monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    else:
        monkeypatch.setenv(ocr.OCR_DEVICE_ENV, value)
    seen = {}

    def launcher(command, env, request, limits):
        seen.update(env)
        return b'{"format": "pdf", "surfaces": [], "unreadable": []}', 0, False
    monkeypatch.setattr(pdf_child, "_run_windows" if os.name == "nt" else "_run_posix", launcher)
    pdf_child.run(tmp_path / "any.pdf", DEFAULT_LIMITS)
    assert seen[ocr.OCR_DEVICE_ENV] == expected


# ----------------------------------------------------------------------------- the real child, the default device
needs_pdf_ocr = pytest.mark.skipif(ocr.available() is not None or importlib.util.find_spec("pypdfium2") is None,
                                   reason="OCR or PDF extras not installed")


@needs_pdf_ocr
def test_the_default_device_ocrs_a_scanned_page_inside_the_cap(tmp_path, monkeypatch):
    """Fails if the default configuration cannot OCR a scanned page inside the capped child: the suite run with
    THEMIS_OCR_DEVICE=cpu would not have shown it, so the variable is removed here."""
    from PIL import Image, ImageDraw, ImageFont
    monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (1400, 260), "white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 30), "Referral for Mereana Tipene", fill="black", font=font)
    draw.text((40, 100), "Diagnosis: type 2 diabetes", fill="black", font=font)
    path = tmp_path / "scan.pdf"
    image.save(path, "PDF", resolution=150)
    pdf_child.last_peak_bytes = 0
    e = extract(path)                          # pdf-too-costly here is the failure this test exists for
    text = "\n".join(s.text for s in e.surfaces if s.kind == "ocr")
    assert "Tipene" in text and "diabetes" in text
    if os.name == "nt":                        # the job's peak commit, read by the parent
        cap = DEFAULT_LIMITS.max_pdf_child_bytes
        assert 0 < pdf_child.last_peak_bytes < cap - 16 * 1024 * 1024, (
            f"child peak {pdf_child.last_peak_bytes / 2**20:.0f} MB of a {cap / 2**20:.0f} MB cap")
