"""DEV-DEBT DD-65: on Linux the capped PDF child could not OCR a scanned page at the shipped cap with 4 or more visible
cores (RLIMIT_AS counts what each thread reserves), and tools/linux_pdf_cap_check.py --scanned printed PASS anyway.

Fixed in 0.6.1: the POSIX child runs every thread pool OCR uses at pdf_child.POSIX_CHILD_THREADS (environment for
OpenMP, OpenBLAS and MKL; the request for onnxruntime and OpenCV), the Windows child and the gate's own process keep
theirs, and the check fails when OCR finds nothing. The POSIX path is tested here with fakes (this machine runs
Windows); the real Linux run is tools/linux_pdf_cap_check.py --scanned."""

from __future__ import annotations

import contextvars
import importlib.util
import io
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from themis_shield.formats import FormatError, Limits, ocr, pdf_child

GOOD_ANSWER = json.dumps({"format": "pdf", "surfaces": [], "unreadable": [], "pictures": []}).encode()
THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")


def _tool():
    path = Path(__file__).resolve().parents[1] / "tools" / "linux_pdf_cap_check.py"
    spec = importlib.util.spec_from_file_location("linux_pdf_cap_check_dd65", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _extraction(text="", held=()):
    from themis_shield.formats.base import Extraction
    result = Extraction("pdf")
    result.add("page 1", text)
    for reason in held:
        result.hold("page 1", reason)
    return result


def _clock():
    now = [0.0]

    def tick():
        now[0] += 1.0
        return now[0]
    return tick


# ---------------------------------------------------------------------------------- what run() hands each launcher
def _capture_run(tmp_path, monkeypatch, name, environ):
    seen = {}
    monkeypatch.setattr(pdf_child, "os", types.SimpleNamespace(name=name, environ=environ))

    def launcher(command, env, request, limits):
        seen["env"], seen["request"] = env, json.loads(request)
        return GOOD_ANSWER, 0, False
    monkeypatch.setattr(pdf_child, "_run_windows" if name == "nt" else "_run_posix", launcher)
    pdf_child.run(tmp_path / "any.pdf", Limits())
    return seen


def test_the_posix_request_carries_the_child_thread_count(tmp_path, monkeypatch):
    seen = _capture_run(tmp_path, monkeypatch, "posix", {"PATH": "x"})
    assert seen["request"]["threads"] == pdf_child.POSIX_CHILD_THREADS == 2


def test_the_windows_request_carries_no_thread_count(tmp_path, monkeypatch):
    seen = _capture_run(tmp_path, monkeypatch, "nt", {"PATH": "x", "OMP_NUM_THREADS": "4"})
    assert seen["request"]["threads"] is None
    assert seen["env"]["OMP_NUM_THREADS"] == "4"                  # Windows keeps the parent's caps unchanged


# ------------------------------------------------------------------------------------------- the POSIX launcher
class _FakeResource(types.ModuleType):
    def __init__(self):
        super().__init__("resource")
        self.RLIMIT_AS, self.RLIM_INFINITY = 9, -1
        self.limits = {9: (-1, -1)}

    def getrlimit(self, which):
        return self.limits[which]

    def setrlimit(self, which, value):
        self.limits[which] = value


class _FakePopen:
    last = None

    def __init__(self, command, **kwargs):
        self.kwargs, self.returncode = kwargs, 0
        kwargs["preexec_fn"]()
        _FakePopen.last = self

    def communicate(self, data=None, timeout=None):
        return GOOD_ANSWER, None


@pytest.mark.parametrize("parent", [{}, {"OMP_NUM_THREADS": "4", "OPENBLAS_NUM_THREADS": "16", "MKL_NUM_THREADS": "8"}])
def test_the_posix_child_environment_sizes_every_thread_pool(tmp_path, monkeypatch, parent):
    """Whatever the parent had (the gate's own OCR import sets 4), the POSIX child gets the child count, set before
    it imports anything; the two malloc arenas of R5-14 stay."""
    monkeypatch.setitem(sys.modules, "resource", _FakeResource())
    monkeypatch.setattr(subprocess, "Popen", _FakePopen)
    pdf_child._run_posix(["python"], {"PATH": "x", **parent}, b"{}", Limits())
    env = _FakePopen.last.kwargs["env"]
    assert {name: env[name] for name in THREAD_VARS} == {name: "2" for name in THREAD_VARS}
    assert env["MALLOC_ARENA_MAX"] == "2" and env["PATH"] == "x"


def test_the_thread_count_follows_the_constant(tmp_path, monkeypatch):
    """The check tool's --child-threads sets the constant for one run; both carriers follow it."""
    monkeypatch.setitem(sys.modules, "resource", _FakeResource())
    monkeypatch.setattr(subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(pdf_child, "POSIX_CHILD_THREADS", 1)
    pdf_child._run_posix(["python"], {}, b"{}", Limits())
    assert _FakePopen.last.kwargs["env"]["OMP_NUM_THREADS"] == "1"
    assert _capture_run(tmp_path, monkeypatch, "posix", {})["request"]["threads"] == 1


# --------------------------------------------------------------------------------------- the child and the engine
def _child(monkeypatch, request):
    seen = {}

    def extract_here(path, limits):
        seen["threads"] = ocr.child_threads
        return _extraction()
    monkeypatch.setattr(ocr, "child_threads", None)
    monkeypatch.setattr(ocr, "extract_pdf_here", extract_here)
    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(json.dumps(request).encode())))
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(buffer=out))
    contextvars.copy_context().run(pdf_child.child_main)     # child_main sets the deadline and limits for its process
    return seen, json.loads(out.getvalue())


def test_the_child_takes_the_thread_count_from_the_request(monkeypatch):
    base = {"path": "x.pdf", "limits": {}, "seconds": 5}
    seen, answer = _child(monkeypatch, {**base, "threads": 2})
    assert seen["threads"] == 2 and answer["format"] == "pdf"
    seen, _ = _child(monkeypatch, {**base, "threads": None})
    assert seen["threads"] is None
    seen, _ = _child(monkeypatch, base)                            # a request from an older parent
    assert seen["threads"] is None


def test_the_thread_count_cannot_come_from_the_environment(monkeypatch):
    """child_threads is set only by child_main from the request: no variable an operator could write reaches it."""
    source = Path(ocr.__file__).read_text(encoding="utf-8")
    assert "child_threads: int | None = None" in source
    assert "environ" not in "".join(line for line in source.splitlines() if "child_threads" in line)


def _engine_params(monkeypatch, threads):
    calls = {"opencv": []}

    class FakeRapid:
        def __init__(self, params):
            calls["params"] = params
    monkeypatch.setitem(sys.modules, "onnxruntime",
                        types.SimpleNamespace(get_available_providers=lambda: ["CPUExecutionProvider"]))
    monkeypatch.setitem(sys.modules, "rapidocr", types.SimpleNamespace(RapidOCR=FakeRapid))
    monkeypatch.setitem(sys.modules, "cv2", types.SimpleNamespace(setNumThreads=calls["opencv"].append))
    monkeypatch.setattr(ocr, "_model_paths", lambda: {k: Path(k) for k in ("det", "rec", "cls")})
    monkeypatch.setattr(ocr, "_engine", None)
    monkeypatch.setattr(ocr, "child_threads", threads)
    monkeypatch.setenv(ocr.OCR_DEVICE_ENV, "cpu")
    ocr._get_engine()
    monkeypatch.setattr(ocr, "_engine", None)
    return calls


def test_the_engine_in_the_posix_child_uses_the_child_count_and_caps_opencv(monkeypatch):
    calls = _engine_params(monkeypatch, 2)
    assert calls["params"]["EngineConfig.onnxruntime.intra_op_num_threads"] == 2
    assert calls["params"]["EngineConfig.onnxruntime.inter_op_num_threads"] == 1
    assert calls["opencv"] == [2]


def test_the_gate_process_keeps_its_threads_and_leaves_opencv_alone(monkeypatch):
    calls = _engine_params(monkeypatch, None)
    assert calls["params"]["EngineConfig.onnxruntime.intra_op_num_threads"] == ocr.GATE_OCR_THREADS == 4
    assert calls["opencv"] == []


# ------------------------------------------------------------------------------------------------ the check tool
def test_the_scanned_step_fails_when_ocr_finds_nothing():
    """The Linux run of 14/12/2026: read, held page-not-rendered, OCR found nothing, and the tool printed PASS."""
    from themis_shield.formats import render
    tool = _tool()
    quiet = lambda path, limits: _extraction("", ["page-not-rendered"])          # noqa: E731
    passed, line, details = tool.check_scanned(quiet, render, Limits(), Path("scanned.pdf"), clock=_clock())
    assert not passed
    assert line == ("FAIL: scanned PDF read under the cap, but OCR did not find its text: the page could not be read "
                    "(page-not-rendered) (held: page-not-rendered)")
    assert "OCR found the text: False" in details[0] and details[1] == tool.SCANNED_RULE
    assert "never blank" in tool.SCANNED_RULE


def test_the_scanned_step_says_which_silence_it_was():
    """Read-and-empty and could-not-read are different silences (review, 15/12/2026); both fail here, each by name."""
    from themis_shield.formats import render
    tool = _tool()
    empty = lambda path, limits: _extraction("", ["picture-not-checked"])        # noqa: E731
    passed, line, _ = tool.check_scanned(empty, render, Limits(), Path("scanned.pdf"), clock=_clock())
    assert not passed and "the page was read and OCR returned no text" in line


def test_the_scanned_step_passes_only_with_the_text_and_says_its_rule():
    from themis_shield.formats import render
    tool = _tool()
    read = lambda path, limits: _extraction("Quarterly report", ["picture-not-checked"])   # noqa: E731
    passed, line, details = tool.check_scanned(read, render, Limits(), Path("scanned.pdf"), clock=_clock())
    assert passed and line == "scanned: read under the cap, text found"
    assert "since 0.6.1, DD-65" in details[1]

    def refused(path, limits):
        raise FormatError("pdf-too-costly")
    passed, line, _ = tool.check_scanned(refused, render, Limits(), Path("scanned.pdf"), clock=_clock())
    assert not passed and line == "FAIL: scanned PDF refused with 'pdf-too-costly' under the cap"


def test_the_tool_refuses_a_thread_count_below_one(capsys):
    with pytest.raises(SystemExit):
        _tool().main(["--scanned", "--child-threads", "0"], platform="posix")


# ------------------------------------------------------------------- the real child, with the POSIX thread count
needs_pdf_ocr = pytest.mark.skipif(ocr.available() is not None or importlib.util.find_spec("pypdfium2") is None,
                                   reason="OCR or PDF extras not installed")


@needs_pdf_ocr
@pytest.mark.parametrize("threads", [1, 2])
def test_a_real_child_with_the_posix_thread_count_still_reads_a_scanned_page(tmp_path, threads):
    """The child code path the POSIX launcher uses (thread pools at the child count, OpenCV capped, onnxruntime at the
    same number), run for real on this machine without a memory cap: the page is OCR'd. The memory side is Linux's
    run (tools/linux_pdf_cap_check.py --scanned)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (1400, 260), "white")
    ImageDraw.Draw(image).text((40, 30), "Referral for Mereana Tipene", fill="black", font=font)
    path = tmp_path / "scan.pdf"
    image.save(path, "PDF", resolution=150)
    import dataclasses
    request = json.dumps({"path": str(path), "limits": dataclasses.asdict(Limits()), "seconds": 120,
                          "threads": threads}).encode()
    env = pdf_child.child_env()
    env.update({name: str(threads) for name in THREAD_VARS})
    done = subprocess.run([sys.executable, "-I", "-c", pdf_child._BOOT, pdf_child._PACKAGE_ROOT], input=request,
                          capture_output=True, env=env, cwd=pdf_child._PACKAGE_ROOT, timeout=180)
    answer = json.loads(done.stdout)
    assert "error" not in answer, answer
    text = "\n".join(s[1] for s in answer["surfaces"] if s[2] == "ocr")
    assert "Tipene" in text
