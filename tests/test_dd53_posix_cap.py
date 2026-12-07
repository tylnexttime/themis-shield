"""DEV-DEBT DD-53: the POSIX path of the PDF child (RLIMIT_AS in preexec_fn), tested here with subprocess and resource
replaced by fakes (this machine runs Windows; tools/linux_pdf_cap_check.py is the real check on Linux)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from themis_shield.formats import FormatError, Limits
from themis_shield.formats import pdf_child

CAP = 256 * 1024 * 1024
LIMITS = Limits(max_pdf_child_bytes=CAP, max_pdf_seconds=7)
GOOD_ANSWER = json.dumps({"format": "pdf", "surfaces": [["page 1", "Mara Lindahl", "body", None]], "unreadable": [],
                          "pictures": []}).encode()
INFINITY = -1


class FakeResource(types.ModuleType):
    """resource as on Linux: RLIMIT_AS starts unlimited; setrlimit records its calls (or fails, or does not take)."""

    def __init__(self, hard=INFINITY, fail=None, takes=True):
        super().__init__("resource")
        self.RLIMIT_AS, self.RLIM_INFINITY = 9, INFINITY
        self.limits = {9: (INFINITY, hard)}
        self.calls: list = []
        self.fail, self.takes = fail, takes

    def getrlimit(self, which):
        return self.limits[which]

    def setrlimit(self, which, value):
        self.calls.append((which, value))
        if self.fail:
            raise self.fail
        if self.takes:
            self.limits[which] = value


class FakePopen:
    """Popen as CPython's POSIX implementation behaves: preexec_fn runs in the forked child before exec (before
    Python starts); if it raises, the child exits and the parent's Popen raises SubprocessError, nothing ran."""

    instances: list = []
    events: list = []

    def __init__(self, command, **kwargs):
        self.command, self.kwargs = command, kwargs
        self.killed = False
        FakePopen.instances.append(self)
        preexec = kwargs.get("preexec_fn")
        try:
            if preexec is not None:
                preexec()
                FakePopen.events.append("limit set")
        except Exception:
            raise subprocess.SubprocessError("Exception occurred in preexec_fn.") from None
        FakePopen.events.append("exec python")
        self.returncode = None
        self.pid = 4242

    # what the child does, set per test
    stdout = GOOD_ANSWER
    code = 0
    hang = False

    def communicate(self, data=None, timeout=None):
        FakePopen.events.append("communicate")
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired(self.command, timeout)
        self.returncode = -9 if self.killed else self.code
        return (b"" if self.killed else self.stdout), None

    def kill(self):
        self.killed = True
        FakePopen.events.append("kill")


@pytest.fixture
def posix(monkeypatch):
    """pdf_child.run() takes the POSIX path, with fake resource and Popen; returns the fake resource."""
    fake = FakeResource()
    monkeypatch.setitem(sys.modules, "resource", fake)
    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    monkeypatch.setattr(pdf_child, "os", types.SimpleNamespace(name="posix", environ={"PATH": "x"}))
    FakePopen.instances, FakePopen.events = [], []
    FakePopen.stdout, FakePopen.code, FakePopen.hang = GOOD_ANSWER, 0, False
    return fake


def _run(tmp_path):
    return pdf_child.run(tmp_path / "any.pdf", LIMITS)


# --------------------------------------------------------------------------------------------------- the limit
def test_limit_is_set_in_the_child_before_python_starts_with_the_cap(posix, tmp_path):
    result = _run(tmp_path)
    assert [s.text for s in result.surfaces] == ["Mara Lindahl"]
    assert posix.calls == [(9, (CAP, CAP))]
    assert FakePopen.events[:2] == ["limit set", "exec python"]         # in preexec_fn: before the interpreter runs
    proc = FakePopen.instances[0]
    assert proc.command[0] == sys.executable and proc.command[1] == "-I"
    assert "PYTHONPATH" not in proc.kwargs["env"] and proc.kwargs["cwd"] == pdf_child._PACKAGE_ROOT


def test_a_lower_hard_limit_is_kept(posix, tmp_path):
    posix.limits[9] = (INFINITY, CAP // 2)
    _run(tmp_path)
    assert posix.calls == [(9, (CAP // 2, CAP // 2))]


def test_timeout_kills_the_child_and_refuses(posix, tmp_path):
    FakePopen.hang = True
    with pytest.raises(FormatError) as error:
        _run(tmp_path)
    assert str(error.value) == "pdf-too-costly"
    assert "kill" in FakePopen.events and FakePopen.instances[0].killed


@pytest.mark.parametrize("stdout, code", [(b"", -9), (b"", 0), (b"Segmentation fault", -11), (b"{\"surfaces\": [", 0),
                                          (b'{"error": "memory"}', 1), (b"[1, 2]", 0)])
def test_a_child_that_returns_no_answer_refuses(posix, tmp_path, stdout, code):
    FakePopen.stdout, FakePopen.code = stdout, code
    with pytest.raises(FormatError) as error:
        _run(tmp_path)
    assert str(error.value) == "pdf-too-costly"


def test_a_good_answer_with_a_bad_exit_code_refuses(posix, tmp_path):
    FakePopen.code = -9                                     # killed after writing its answer: never a pass
    with pytest.raises(FormatError) as error:
        _run(tmp_path)
    assert str(error.value) == "pdf-too-costly"


# --------------------------------------------------------------------------- the limit cannot be set: never uncapped
@pytest.mark.parametrize("failure", [ValueError("not allowed to raise maximum limit"), OSError(22, "Invalid")])
def test_setrlimit_failing_refuses_and_nothing_runs(posix, tmp_path, failure):
    posix.fail = failure
    with pytest.raises(FormatError) as error:
        _run(tmp_path)
    assert str(error.value) == "pdf-cap-unavailable"
    assert "exec python" not in FakePopen.events and "communicate" not in FakePopen.events


def test_a_limit_that_does_not_take_refuses(posix, tmp_path):
    posix.takes = False                                     # setrlimit "succeeds" but the soft limit stays unlimited
    with pytest.raises(FormatError) as error:
        _run(tmp_path)
    assert str(error.value) == "pdf-cap-unavailable"
    assert "exec python" not in FakePopen.events


def test_no_resource_module_or_no_rlimit_as_refuses(posix, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "resource", None)
    with pytest.raises(FormatError) as error:
        _run(tmp_path)
    assert str(error.value) == "pdf-cap-unavailable"
    monkeypatch.setitem(sys.modules, "resource", types.ModuleType("resource"))   # a platform without RLIMIT_AS
    with pytest.raises(FormatError) as error:
        _run(tmp_path)
    assert str(error.value) == "pdf-cap-unavailable"
    assert FakePopen.instances == []


# ------------------------------------------------------------------------------- tools/linux_pdf_cap_check.py
def _tool():
    path = Path(__file__).resolve().parents[1] / "tools" / "linux_pdf_cap_check.py"
    spec = importlib.util.spec_from_file_location("linux_pdf_cap_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Clock:
    def __init__(self, step=1.0):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def _fake_extract(bomb_outcome, good_outcome):
    def extract(path, limits):
        outcome = bomb_outcome if path.name == "bomb.pdf" else good_outcome
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    return extract


def _extraction(text="", held=()):
    from themis_shield.formats.base import Extraction
    result = Extraction("pdf")
    result.add("page 1", text)
    for reason in held:
        result.hold("page 1", reason)
    return result


def test_tool_passes_when_the_bomb_is_refused_and_the_good_pdf_is_read():
    from themis_shield.formats import render
    tool = _tool()
    extract = _fake_extract(FormatError("pdf-too-costly"), _extraction(tool.GOOD_TEXT))
    passed, line, _ = tool.check(extract, render, Limits(max_pdf_seconds=120), Path("bomb.pdf"), Path("good.pdf"),
                                 clock=_Clock())
    assert passed and line == "PASS: POSIX PDF cap holds (bomb refused pdf-too-costly, good PDF read)"


@pytest.mark.parametrize("bomb, good, clock_step, expected", [
    (_extraction("", ["page-not-rendered"]), None, 1.0, "FAIL: bomb was read, not refused (held: page-not-rendered)"),
    (FormatError("pdf-cap-unavailable"), None, 1.0, "FAIL: bomb refused with 'pdf-cap-unavailable'"),
    (FormatError("pdf-too-costly"), None, 200.0, "FAIL: bomb refused only by the time limit"),
    (FormatError("pdf-too-costly"), FormatError("pdf-too-costly"), 1.0, "FAIL: good PDF refused with 'pdf-too-costly'"),
    (FormatError("pdf-too-costly"), "empty", 1.0, "FAIL: good PDF read, but its text is missing"),
])
def test_tool_fails_and_says_what_happened(bomb, good, clock_step, expected):
    from themis_shield.formats import render
    tool = _tool()
    good = _extraction("nothing here") if good in (None, "empty") else good
    passed, line, details = tool.check(_fake_extract(bomb, good), render, Limits(max_pdf_seconds=120),
                                       Path("bomb.pdf"), Path("good.pdf"), clock=_Clock(clock_step))
    assert not passed and line.startswith(expected) and details


def test_tool_refuses_to_run_off_posix(capsys):
    assert _tool().main([], platform="nt") == 1
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith("FAIL: not a POSIX machine")


def test_tool_builds_a_small_bomb_and_a_good_pdf(tmp_path):
    bomb, good = _tool().build_pdfs(tmp_path, bomb_mb=64)
    assert bomb.stat().st_size < 1024 * 1024 and good.read_bytes().startswith(b"%PDF-1.7")


def test_tool_check_end_to_end_with_this_platforms_cap(tmp_path):
    # Here the Windows Job Object is the cap, not RLIMIT_AS: this only shows that the tool's PDFs and check() do what
    # the Linux run relies on (the bomb is refused "pdf-too-costly" in time, the good PDF is read).
    from themis_shield.formats import extract, ocr, render
    if ocr.available() is not None:
        pytest.skip("OCR extras not installed")
    tool = _tool()
    bomb, good = tool.build_pdfs(tmp_path, bomb_mb=600)
    passed, line, details = tool.check(extract, render, Limits(max_pdf_child_bytes=256 * 1024 * 1024,
                                                               max_pdf_seconds=120), bomb, good)
    assert passed, (line, details)


# ------------------------------------------------------------------------------------------- review 5, R5-14
def test_review5_the_posix_child_runs_with_two_malloc_arenas(posix, tmp_path):
    """RLIMIT_AS counts reservations: glibc's per-thread malloc arenas (OCR's threads) are limited to two."""
    _run(tmp_path)
    env = FakePopen.instances[0].kwargs["env"]
    assert env["MALLOC_ARENA_MAX"] == "2" and env["PATH"] == "x"


def test_review5_tool_scanned_step_passes_when_read_and_fails_when_refused():
    from themis_shield.formats import render
    tool = _tool()
    read = lambda path, limits: _extraction("Quarterly report", ["picture-not-checked"])   # noqa: E731
    passed, line, details = tool.check_scanned(read, render, Limits(), Path("scanned.pdf"), clock=_Clock())
    assert passed and "OCR found the text: True" in details[0]

    def refused(path, limits):
        raise FormatError("pdf-too-costly")
    passed, line, details = tool.check_scanned(refused, render, Limits(), Path("scanned.pdf"), clock=_Clock())
    assert not passed and line == "FAIL: scanned PDF refused with 'pdf-too-costly' under the cap"


def test_review5_tool_builds_an_image_only_page(tmp_path):
    pytest.importorskip("PIL")
    scanned = _tool().build_scanned(tmp_path)
    data = scanned.read_bytes()
    assert data.startswith(b"%PDF-1.7") and b"/DCTDecode" in data and b"BT " not in data
