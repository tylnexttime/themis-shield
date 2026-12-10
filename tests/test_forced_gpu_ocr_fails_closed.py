"""A GPU device forced for OCR fails closed in the capped PDF child (the release suite is run in three OCR device
configurations; decided 10/12/2026: the forced-GPU suite asserts the refusal instead of failing on it).

The invariant: with THEMIS_OCR_DEVICE forcing the GPU, a scanned PDF page in the capped child is either read correctly
or refused "pdf-too-costly"; never anything else, and a refused PDF is never released. Whether the GPU fits under the
1,536 MB cap depends on the machine (on the development laptop on 10/12/2026 it did not: 1,540 MB), so either outcome
passes and nothing here assumes which one a machine gives.

Runs only in the forced-GPU configuration of the suite (THEMIS_OCR_DEVICE=dml, or gpu) with the OCR
and PDF extras and DirectML present; skipped, with the reason, otherwise. The default device inside the child is
covered by test_ocr_in_capped_child.py. Every value is invented."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from forced_gpu_ocr import (
    AUTHOR, LINES, REFUSED, WORDS, directml_available, forced_device, leaks_in, ocr_lines, pdf_ocr_missing,
    read_correctly, scanned_page,
)
from themis_shield.formats import FormatError, extract, ocr, pdf_child
from themis_shield.vetting import ReleaseInfo, read_release, vet_release

from router_fakes import NOW, Finders, harness

_MISSING = pdf_ocr_missing()
pytestmark = [
    pytest.mark.skipif(forced_device() is None, reason="THEMIS_OCR_DEVICE does not say dml or gpu: no GPU device is "
                                                       "forced (the forced-GPU suite sets THEMIS_OCR_DEVICE=dml)"),
    pytest.mark.skipif(_MISSING is not None, reason=_MISSING or ""),
    pytest.mark.skipif(not directml_available(), reason="DirectML is not available to ONNX Runtime here: a forced GPU "
                                                        "device would run on the CPU"),
]

RELEASE = ReleaseInfo("DA-0078", "synthetic-intake", "R-2026-12-10", "Summarise intake letters",
                      "cloud-deidentified")          # no word of the page in it: the leak check below reads everything
_LAUNCHER = "_run_windows" if os.name == "nt" else "_run_posix"


class _ChildEnvironment(dict):
    """The environment handed to the capped child. Its repr never shows a value (it is the parent's environment)."""

    def __repr__(self) -> str:
        return f"<the child's environment, {len(self)} variables>"


@dataclass
class _ChildRun:
    extraction: object = None
    error: BaseException | None = None
    environments: list = field(default_factory=list)      # one per child started
    peak_mb: float = 0.0                                  # the child's peak job commit (Windows), for the messages


def _through_the_capped_child(path: Path) -> _ChildRun:
    """One real extraction through pdf_child.run, with the launcher wrapped only to record the environment it is
    given (which it hands to the child's Popen unchanged). Any exception is kept for the tests to judge."""
    run, real = _ChildRun(), getattr(pdf_child, _LAUNCHER)

    def recording_launcher(command, env, request, limits):
        run.environments.append(_ChildEnvironment(env))
        return real(command, env, request, limits)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pdf_child, _LAUNCHER, recording_launcher)
        pdf_child.last_peak_bytes = 0
        try:
            run.extraction = extract(path)
        except Exception as error:                        # judged below, never swallowed
            run.error = error
        run.peak_mb = pdf_child.last_peak_bytes / 2**20
    return run


@pytest.fixture(scope="module")
def child_run(tmp_path_factory) -> _ChildRun:
    return _through_the_capped_child(scanned_page(tmp_path_factory.mktemp("forced-gpu") / "scan.pdf"))


# ------------------------------------------------------------------------------------- (a) read correctly or refused
def test_a_scanned_page_is_read_correctly_or_refused_too_costly(child_run):
    if child_run.error is not None:
        assert type(child_run.error) is FormatError and str(child_run.error) == REFUSED, (
            f"the capped child gave {child_run.error!r}: only a correct reading or FormatError({REFUSED!r}) is allowed")
        return
    lines = ocr_lines(child_run.extraction)
    assert read_correctly(child_run.extraction), (
        f"the child read the page but not correctly: {lines!r}, expected {list(LINES)!r} "
        f"(peak {child_run.peak_mb:.0f} MB)")
    # A page that was read is still a picture: held for a person, never treated as checked.
    assert any("scanned" in u.address and u.reason == "picture-not-checked" for u in child_run.extraction.unreadable)


# -------------------------------------------------------------- (c) the forced value reached the child, and selects the GPU
def test_the_forced_device_reaches_the_child_and_selects_directml(child_run):
    """So that (a) cannot pass by the child quietly running on the CPU."""
    assert len(child_run.environments) == 1, "exactly one capped child should have been started"
    env = child_run.environments[0]
    assert env.get(ocr.OCR_DEVICE_ENV) == forced_device(), (
        f"the child was given THEMIS_OCR_DEVICE={env.get(ocr.OCR_DEVICE_ENV)!r}, "
        f"not the forced {forced_device()!r}")
    assert "PYTHONPATH" not in env
    # The child decides its device with ocr.use_gpu: run that decision in exactly the child's environment, with the
    # same interpreter, isolated (-I) and importing this package from the same folder, as pdf_child.run does.
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import onnxruntime; "
            "from themis_shield.formats.ocr import use_gpu; "
            "print('gpu' if use_gpu(onnxruntime.get_available_providers()) else 'cpu')")
    decided = subprocess.run([sys.executable, "-I", "-c", code, pdf_child._PACKAGE_ROOT], env=dict(env),
                             cwd=pdf_child._PACKAGE_ROOT, capture_output=True, timeout=300)
    assert decided.returncode == 0, "the device check in the child's environment did not run"
    assert decided.stdout.decode("ascii", "replace").strip() == "gpu", (
        "in the child's environment OCR would run on the CPU: the forced device did not take")


# ------------------------------------------------------------------------- (b) refused at the gate: held, nothing out
def test_a_refused_pdf_is_held_at_the_gate_and_none_of_its_text_is_released(tmp_path):
    """The same path themis vet takes for a file: read_release (the adapters, the capped child) then vet_release.

    Pre-release review of 0.6, finding 5: the page's words exist only as pixels, so looking for them as text in the
    outputs could not fail on a refusal. The PDF now also carries an Author property holding two of the words (text
    the child reads without OCR), and the outputs are checked for the file itself: a file with its sha256, or any
    file that begins with %PDF (tests/test_ocr_in_capped_child.py shows that check failing on a planted copy)."""
    folder = tmp_path / "release-in"
    folder.mkdir()
    pdf = scanned_page(folder / "scan.pdf", author=AUTHOR).read_bytes()
    assert any(word in AUTHOR for word in WORDS)
    documents = read_release(folder)
    assert len(documents) == 1
    name, text, parts = documents[0]
    h = harness(tmp_path / "h")
    h.router.targets = replace(h.router.targets, llm_client=Finders())
    out = tmp_path / "out"
    record = vet_release(h.router, documents, RELEASE, out, now=NOW, pictures_mode="review", operator_record=True)
    [doc] = record["part3_run"]["documents"]
    released = sorted(p.name for p in (out / "release").iterdir())
    if text is None:
        # Refused: the one reason is the refusal, the document is held (BLOCK), and nothing of it is released.
        assert parts == (REFUSED,), f"the gate read the PDF as refused for {parts!r}, not {REFUSED!r}"
        assert doc["decision"] == "BLOCK", f"a refused PDF was given {doc['decision']}"
        assert doc["reasons"] == [f"BLOCK:file-not-read:{REFUSED}"]
        for written in ("vetting-record.json", "vetting-record.md"):
            assert f"file-not-read:{REFUSED}" in (out / written).read_text(encoding="utf-8"), written
        assert released == [], f"a refused PDF left files in the release: {released}"
        assert record["part3_run"]["derived"].get("release_id") is None
        leaked = leaks_in(out, pdf)
        assert not leaked, f"the refused PDF, or text from it, is in the outputs: {leaked}"
    else:
        # Read on this machine: correctly, and with no person's picture decision the scanned page is not released.
        assert read_correctly(documents[0].extraction), ocr_lines(documents[0].extraction)
        assert doc["decision"] in ("ASK", "BLOCK"), f"an undecided scanned page was given {doc['decision']}"
        assert released == []
