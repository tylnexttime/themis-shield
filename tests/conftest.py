"""Shared pytest configuration.

Tests marked ``slow`` need real local models (PII-Tracer weights, llama-server)
and are skipped unless ``--run-slow`` is given.

Tests marked ``cloud`` call the live cloud API with synthetic, de-identified text. They are skipped unless
``--run-cloud`` is given (and they skip again, with a reason, when ``ANTHROPIC_API_KEY`` is not set).

``--shift-clock-days N`` runs the whole session with the wall clock moved N days ahead (needs ``time-machine``,
in the ``dev`` extra). A test that passes today and fails under it depends on today's date: pin its clock. Run it
once per release (docs/DEV-DEBT.md, DD-08).

Business-hours tests need a fixed non-UTC zone with daylight saving; the
fixture below pins Europe/Lisbon for every test so results do not depend on
the host or the shipped UTC default.

Tests marked ``capped_child_ocr`` need the capped PDF child to render and OCR a page. With a GPU device forced
(``THEMIS_OCR_DEVICE`` set to ``dml`` or ``gpu``) one session probe asks the child to OCR a scanned page; if the
child is refused (``pdf-too-costly``) those tests are skipped with that reason, and the refusal itself is asserted in
tests/test_forced_gpu_ocr_fails_closed.py. With any other value, or unset, nothing about them changes.
"""

from __future__ import annotations

import pytest

from themis_shield.detectors.markings import load_marking_profile, set_marking_profile
from themis_shield.detectors.rules import set_rule_packs
from themis_shield.detectors.settings import configure_detection_fixes, configure_detection_version
from themis_shield.policy import configure_policy
from themis_shield.timezone import set_business_timezone


def pytest_addoption(parser):
    parser.addoption(
        "--run-slow", action="store_true", default=False,
        help="run tests that need real local models",
    )
    parser.addoption(
        "--run-cloud", action="store_true", default=False,
        help="run the live cloud test (needs ANTHROPIC_API_KEY; sends synthetic, de-identified text to the API)",
    )
    parser.addoption(
        "--shift-clock-days", type=int, default=0,
        help="move the wall clock this many days ahead for the whole session (finds date-dependent tests)",
    )


@pytest.fixture(autouse=True, scope="session")
def _shifted_wall_clock(request):
    days = request.config.getoption("--shift-clock-days")
    if not days:
        yield
        return
    from datetime import datetime, timedelta, timezone

    import time_machine

    real = datetime.now(timezone.utc)
    with time_machine.travel(real + timedelta(days=days), tick=True):
        import time

        # A run under a clock that did not move would prove nothing.
        assert datetime.now(timezone.utc) - real >= timedelta(days=days - 1)
        assert time.time() - real.timestamp() >= (days - 1) * 86400
        yield


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "capped_child_ocr: needs the capped PDF child to render and OCR a page; skipped, with the reason, when a GPU "
        "device is forced for OCR and the child is refused pdf-too-costly on this machine (tests/forced_gpu_ocr.py)",
    )


@pytest.fixture(scope="session")
def _forced_gpu_ocr_probe(tmp_path_factory) -> str:
    """Asks the real capped child, once per session, to OCR one scanned page with the forced device: "read" or
    "refused" (pdf-too-costly), or "error <reason>" for any other refusal (the marked tests then run, and show it).
    Only requested when a GPU device is forced and a marked test runs."""
    from forced_gpu_ocr import REFUSED, scanned_page
    from themis_shield.formats import FormatError, extract
    path = scanned_page(tmp_path_factory.mktemp("forced-gpu-probe") / "scan.pdf")
    try:
        extract(path)
    except FormatError as error:
        return "refused" if str(error) == REFUSED else f"error {error}"
    return "read"


@pytest.fixture(autouse=True)
def _forced_gpu_ocr_refused(request):
    """A test marked capped_child_ocr asserts a correct reading, which a refused child cannot give: with a GPU device
    forced and the probe refused, it is skipped with the reason (never silently dropped). Otherwise it runs."""
    from forced_gpu_ocr import MARKER, SKIP_REASON, forced_device, pdf_ocr_missing
    if request.node.get_closest_marker(MARKER) is None or forced_device() is None or pdf_ocr_missing() is not None:
        return
    if request.getfixturevalue("_forced_gpu_ocr_probe") == "refused":
        pytest.skip(SKIP_REASON)


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--run-slow"):
        skip = pytest.mark.skip(reason="needs real local models; use --run-slow")
        for item in items:
            if "slow" in item.keywords:
                item.add_marker(skip)
    if not config.getoption("--run-cloud"):
        skip_cloud = pytest.mark.skip(
            reason="live cloud test: opt in with --run-cloud (and set ANTHROPIC_API_KEY)",
        )
        for item in items:
            if "cloud" in item.keywords:
                item.add_marker(skip_cloud)


@pytest.fixture(autouse=True)
def _default_gate_versions():
    """Every test starts and ends on the shipped detection and policy versions (v0.2) and default v0.3 fixes."""
    configure_detection_version(None)
    configure_detection_fixes(None)
    configure_policy(None)
    yield
    configure_detection_version(None)
    configure_detection_fixes(None)
    configure_policy(None)


@pytest.fixture(autouse=True)
def _typed_tier_off():
    """Every test starts and ends with the v0.3 typed-decision tier at its shipped default (off)."""
    from themis_shield.detectors.typed import configure_typed

    configure_typed()
    yield
    configure_typed()


@pytest.fixture(autouse=True)
def _business_timezone():
    set_business_timezone("Europe/Lisbon")
    yield
    set_business_timezone(None)


@pytest.fixture(autouse=True)
def _default_markings(monkeypatch):
    """Every test starts on the shipped default (generic) marking profile."""
    monkeypatch.delenv("THEMIS_MARKINGS_PROFILE", raising=False)
    monkeypatch.delenv("THEMIS_PROFILES_DIR", raising=False)
    set_marking_profile(None)
    yield
    set_marking_profile(None)


@pytest.fixture
def au_pspf_markings(monkeypatch, _default_markings):
    """Route a test through the au-pspf example profile (also for subprocesses)."""
    monkeypatch.setenv("THEMIS_MARKINGS_PROFILE", "au-pspf")
    profile = set_marking_profile(load_marking_profile("au-pspf"))
    yield profile


@pytest.fixture(autouse=True)
def _rule_packs(monkeypatch):
    """Existing detector cases use Australian identifiers: enable the au pack.

    The shipped default is core-only; test_profiles covers that default.
    """
    monkeypatch.delenv("THEMIS_RULE_PACKS", raising=False)
    set_rule_packs(("core", "au"))
    yield
    set_rule_packs(None)
