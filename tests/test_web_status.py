"""GET /api/status (0.6.1): the read-only truth sources for the local interface. Synthetic data only.

No model is loaded, no llama-server is started and no OCR engine is created: the OCR test imports the OCR module and
asserts that its engine is still unmade afterwards.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import os
import re
import sys
from threading import Event, Thread
import time

import httpx
import pytest

from router_fakes import harness
from themis_shield import __version__
from themis_shield.web import status
from themis_shield.web.app import create_app

CLIENT = "SYNTHETIC_LOCAL_GATE_TOKEN_1234567890"
OPERATOR = "SYNTHETIC_LOCAL_OPERATOR_TOKEN_0987654321"
ORIGIN = "http://127.0.0.1:8742"
CONTRACT = {
    "version", "role", "session_expires_at", "synthetic_only", "config", "notices", "detection", "ocr", "finders",
    "stores", "unavailable",
}
ENV_MARKER = "ENV_VALUE_MARKER_5512"
GATE_MARKER = "UNKNOWN_GATE_MARKER_7731"
TOP_MARKER = "TOP_LEVEL_MARKER_1209"
CONFIG = f"""
stray_setting = "{TOP_MARKER}"

[gate]
synthetic_only = true
requester_identity = "synthetic-requester"
operator_console_enabled = true
operator_console_enable = "{GATE_MARKER}"

[cloud]
base_url = "https://example.invalid/v1"
model = "example-cloud-model"
api_key_env = "SYNTHETIC_STATUS_KEY_NAME"

[detection]
tracer_artefact_manifest_id = "synthetic-rehearsal"
finder_prompt = "v2"

[detection.finder_prompt_by_slot]
gemma4-26b-a4b = "v3"

[tripwire]
enabled = true
"""


class FakeOcr:
    """The OCR source in tests that do not need the real module: a fixed, value-free answer."""

    def __init__(self, value=None):
        self.value = value or {
            "available": True, "reason": None, "setting": "auto", "gate_process": "cpu", "pdf_child": "cpu",
        }
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return dict(self.value)


def _gate(tmp_path):
    h = harness(tmp_path)
    h.router.operator_console_enabled = True
    h.router.operator_identity = "synthetic-operator"
    return h


def _app(h, **changes):
    values = {"token": CLIENT, "operator_token": OPERATOR, "ocr_source": FakeOcr()}
    values.update(changes)
    return create_app(h.router, **values)


def _client(app, token=None, origin=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    if origin:
        headers["Origin"] = origin
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)), base_url=ORIGIN, headers=headers,
    )


def _get(app, token=CLIENT, origin=None, method="GET"):
    async def exercise():
        async with _client(app, token, origin) as client:
            return await client.request(method, "/api/status")
    return asyncio.run(exercise())


def _write_config(tmp_path, text=CONFIG):
    path = tmp_path / "local.toml"
    path.write_text(text, encoding="utf-8")
    return path


# -- the route and its credentials ----------------------------------------------------------------------------------


def test_status_route_follows_the_runtime_rule(tmp_path):
    h = _gate(tmp_path)
    app = _app(h)
    try:
        client = _get(app, CLIENT)
        assert client.status_code == 200
        assert client.json()["role"] == "client" and client.json()["session_expires_at"] is None
        operator = _get(app, OPERATOR)
        assert operator.status_code == 200
        assert operator.json()["role"] == "operator" and operator.json()["session_expires_at"] is None
        # The same rule as /api/runtime: no credential is refused, and a foreign Origin is refused for both.
        for path in ("/api/status", "/api/runtime"):
            async def bare(path=path):
                async with _client(app) as anonymous:
                    return await anonymous.get(path)
            refused = asyncio.run(bare())
            assert refused.status_code == 401 and refused.json()["error"]["code"] == "LOCAL_BEARER_REQUIRED"
        for token in (CLIENT, OPERATOR):
            foreign = _get(app, token, origin="http://example.invalid")
            assert foreign.status_code == 403 and foreign.json()["error"]["code"] == "ORIGIN_DENIED"
        # Read only: no write route. The Operator credential never writes outside /api/operator.
        assert _get(app, OPERATOR, method="POST").status_code == 401
        assert _get(app, CLIENT, method="POST").status_code == 405
        assert client.headers["cache-control"] == "no-store"
    finally:
        h.cloud.close()


def test_browser_sessions_report_their_role_and_end(tmp_path):
    h = _gate(tmp_path)
    now = [1000.0]
    app = _app(h, launcher_code="synthetic-launcher-code", clock=lambda: now[0])

    async def exercise():
        async with _client(app) as browser:
            opened = await browser.get("/?t=synthetic-launcher-code")
            assert opened.status_code == 303 and "themis_session" in browser.cookies
            now[0] += 3600
            seen = await browser.get("/api/status")
        async with _client(app, OPERATOR) as operator_api:
            code = (await operator_api.post("/api/operator/launcher")).json()["code"]
        async with _client(app) as operator_browser:
            assert (await operator_browser.get("/?t=" + code)).status_code == 303
            operator_seen = await operator_browser.get("/api/status")
        return seen, operator_seen

    try:
        seen, operator_seen = asyncio.run(exercise())
        assert seen.status_code == 200 and seen.json()["role"] == "client"
        assert seen.json()["roles"] == ["client"]
        expires = datetime.strptime(seen.json()["session_expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
        # The session was opened eight hours before the clock moved one hour: seven hours remain.
        assert abs((expires - datetime.now(timezone.utc)) - timedelta(hours=7)) < timedelta(seconds=30)
        assert operator_seen.status_code == 200 and operator_seen.json()["role"] == "operator"
        operator_expires = datetime.strptime(
            operator_seen.json()["session_expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        assert abs((operator_expires - datetime.now(timezone.utc)) - timedelta(hours=8)) < timedelta(seconds=30)
    finally:
        h.cloud.close()


# -- shape, and null where there is no truthful source ---------------------------------------------------------------


def test_shape_and_nulls_when_a_source_is_missing(tmp_path):
    h = _gate(tmp_path)
    try:
        value = _get(_app(h)).json()
        assert CONTRACT <= set(value)
        assert value["version"] == __version__
        # No configuration record was given to the app (and the fake router's vault is in memory): each is null and
        # named in "unavailable", never guessed.
        assert value["config"] is None and value["notices"] is None and value["synthetic_only"] is None
        assert value["stores"]["vault"] is None
        assert {"config", "notices", "synthetic_only", "stores.vault"} <= set(value["unavailable"])
        assert value["detection"] == {
            "active": False, "stage": None, "started_at": None, "elapsed_seconds": 0,
            "deadline_seconds": 600.0, "waiting": 0, "maintenance": False,
        }
        assert value["ocr"] == FakeOcr().value
        assert [(item["slot"], item["job"]) for item in value["finders"]] == [
            ("gemma4-e4b", "fast"), ("gemma4-26b-a4b", "thorough"),
        ]
        # Known misses and false positives are off in this gate: no number, said so, not "unavailable".
        assert value["stores"]["known_miss"] == {
            "enabled": False, "entries": None, "snapshot_age_seconds": None,
        }
        assert value["stores"]["false_positives"] == {"enabled": False, "entries": None}
    finally:
        h.cloud.close()


def test_a_failing_source_is_null_and_named(tmp_path):
    h = _gate(tmp_path)

    def broken():
        raise RuntimeError("SYNTHETIC_OCR_FAILURE_MARKER")

    class NoCatalogue:
        role_models = {}

    try:
        h.router.runtime = NoCatalogue()
        response = _get(_app(h, ocr_source=broken))
        value = response.json()
        assert response.status_code == 200
        assert value["ocr"] is None and value["finders"] is None
        assert {"ocr", "finders"} <= set(value["unavailable"])
        assert "SYNTHETIC_OCR_FAILURE_MARKER" not in response.text
    finally:
        h.cloud.close()


# -- the configuration in force ---------------------------------------------------------------------------------------


def test_config_record_is_the_file_as_loaded_and_value_free(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTHETIC_STATUS_KEY_NAME", ENV_MARKER)
    monkeypatch.setenv("THEMIS_OCR_DEVICE", ENV_MARKER)
    path = _write_config(tmp_path)
    facts = status.confirm_config(status.capture_config(path), path)
    h = _gate(tmp_path)
    try:
        response = _get(_app(h, config_facts=facts))
        value = response.json()
        config = value["config"]
        assert config["path"] == os.path.abspath(path)
        assert config["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", config["loaded_at"])
        assert config["tables"]["gate"] == {
            "synthetic_only": True, "requester_identity": "synthetic-requester", "operator_console_enabled": True,
        }
        assert config["tables"]["detection"]["finder_prompt_by_slot"] == {"gemma4-26b-a4b": "v3"}
        # A key nothing reads is counted, never echoed (its name or value could hold anything).
        assert config["unlisted_keys"] == {"(top level)": 1, "gate": 1}
        assert value["notices"] == ["TRIPWIRE_ENABLED_ALIAS"]
        assert value["synthetic_only"] is True
        assert not {"config", "notices", "synthetic_only"} & set(value["unavailable"])
        # The environment variable's NAME may appear; its value never does. Nor does a misspelt key or a stray one.
        assert config["tables"]["cloud"]["api_key_env"] == "SYNTHETIC_STATUS_KEY_NAME"
        for marker in (ENV_MARKER, GATE_MARKER, TOP_MARKER, "operator_console_enable\"", "stray_setting"):
            assert marker not in response.text
        # The record is what was loaded: editing the file afterwards changes nothing shown.
        path.write_text(CONFIG.replace('"v2"', '"v1"'), encoding="utf-8")
        assert _get(_app(h, config_facts=facts)).json()["config"]["tables"]["detection"]["finder_prompt"] == "v2"
    finally:
        h.cloud.close()


def test_config_changed_during_start_or_unreadable_is_null(tmp_path):
    path = _write_config(tmp_path)
    facts = status.capture_config(path)
    assert facts is not None
    path.write_text(CONFIG + "\n# changed while the gate was being built\n", encoding="utf-8")
    assert status.confirm_config(facts, path) is None
    assert status.capture_config(tmp_path / "missing.toml") is None
    (tmp_path / "broken.toml").write_text("[gate\n", encoding="utf-8")
    assert status.capture_config(tmp_path / "broken.toml") is None
    assert status.confirm_config(None, path) is None


def test_every_config_table_has_a_key_list():
    from themis_shield.integration import CONFIG_TABLES
    assert set(status.TABLE_KEYS) == set(CONFIG_TABLES)


# -- detection progress ------------------------------------------------------------------------------------------------


def _wait_for(condition, seconds=2.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(.002)
    return condition()


def test_progress_record_under_a_fake_detection(tmp_path):
    h = _gate(tmp_path)
    entered, release = Event(), Event()

    def stalled(*args, **kwargs):
        entered.set()
        release.wait(5)
        return "PRIVATE_SYNTHETIC_RESULT"

    h.router.detector = stalled
    app = _app(h, detection_lock_timeout_seconds=5)
    results = []
    first = Thread(target=lambda: results.append(h.router.detector("PRIVATE_SYNTHETIC_TEXT", None, None)))
    second = Thread(target=lambda: results.append(h.router.detector("PRIVATE_SYNTHETIC_TEXT", None, None)))
    try:
        first.start()
        assert entered.wait(2)
        running = _get(app).json()["detection"]
        assert running["active"] is True and running["stage"] == "detecting"
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", running["started_at"])
        assert running["elapsed_seconds"] >= 0 and running["waiting"] == 0
        second.start()
        assert _wait_for(lambda: _get(app).json()["detection"]["waiting"] == 1)
        release.set()
        first.join(5), second.join(5)
        assert results == ["PRIVATE_SYNTHETIC_RESULT"] * 2
        done = _get(app)
        assert done.json()["detection"]["active"] is False and done.json()["detection"]["waiting"] == 0
        assert "PRIVATE_SYNTHETIC" not in done.text
    finally:
        release.set()
        h.cloud.close()


def test_the_manual_self_test_shows_its_own_stage(tmp_path):
    h = _gate(tmp_path)
    entered, release = Event(), Event()

    class Record:
        def record(self):
            return {"state": "healthy"}

    class Monitor:
        history = []

        def run(self, reason):
            entered.set()
            release.wait(5)
            return Record()

        def status(self):
            return {"state": "healthy"}

    h.router.canary = Monitor()
    app = _app(h)

    async def run_canary():
        async with _client(app, CLIENT) as client:
            return await client.post("/api/canary/run")

    outcome = []
    worker = Thread(target=lambda: outcome.append(asyncio.run(run_canary())))
    try:
        worker.start()
        assert entered.wait(2)
        assert _get(app).json()["detection"]["stage"] == "self-test"
        release.set()
        worker.join(5)
        assert outcome[0].status_code == 200
    finally:
        release.set()
        h.cloud.close()


# -- OCR, finders and stores ---------------------------------------------------------------------------------------


def test_ocr_from_the_real_module_without_an_engine(monkeypatch):
    from themis_shield.formats import ocr
    monkeypatch.setattr(ocr, "_device_warned", True)  # its warn-once state is restored after this test
    probe = status.OcrProbe()
    # An earlier test in the same run may already have built the engine (a module global): the probe must not build
    # or replace one, whatever was there before.
    engine_before = ocr._engine
    for written, setting, child in (
        ("", "auto", "cpu"), (" 'CPU' ", "cpu", "cpu"), ("gpu", "gpu", "gpu"), ("dml", "gpu", "gpu"),
        (ENV_MARKER, "cpu", "cpu"),
    ):
        monkeypatch.setenv("THEMIS_OCR_DEVICE", written)
        value = probe()
        assert value["setting"] == setting and value["pdf_child"] == child
        assert ENV_MARKER not in repr(value)
        assert value["available"] is (ocr.available() is None)
        assert value["reason"] == ocr.available()
        assert value["gate_process"] in {"cpu", "gpu", None}
        if setting == "cpu":
            assert value["gate_process"] == "cpu"
    assert ocr._engine is engine_before


def test_ocr_unavailable_gives_the_closed_reason():
    class Module:
        OCR_DEVICE_ENV = "THEMIS_OCR_DEVICE"

        @staticmethod
        def available():
            return "ocr-models-missing"

        @staticmethod
        def ocr_device(environ=None):
            return "auto"

        @staticmethod
        def use_gpu(providers):
            return "DmlExecutionProvider" in providers

    value = status.OcrProbe(module=Module, providers=lambda: ("CPUExecutionProvider",), child_env=lambda: {
        "THEMIS_OCR_DEVICE": "cpu"})()
    assert value == {
        "available": False, "reason": "ocr-models-missing", "setting": "auto", "gate_process": "cpu",
        "pdf_child": "cpu",
    }


def test_importing_for_status_leaves_the_environment_alone(tmp_path, monkeypatch):
    # formats.ocr sets thread caps in os.environ when imported; llama-server inherits the gate's environment.
    (tmp_path / "synthetic_env_setter.py").write_text(
        "import os\nos.environ.setdefault('OMP_NUM_THREADS', '4')\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    module = status.import_quietly("synthetic_env_setter")
    try:
        assert module is not None and "OMP_NUM_THREADS" not in os.environ
    finally:
        sys.modules.pop("synthetic_env_setter", None)


def test_finders_by_job_with_model_and_prompt(tmp_path, monkeypatch):
    from themis_shield.detectors import llm_finder
    # The prompt versions are module state: put back exactly as they were after this test.
    monkeypatch.setattr(llm_finder, "_prompt_version", llm_finder._prompt_version)
    monkeypatch.setattr(llm_finder, "_prompt_by_slot", dict(llm_finder._prompt_by_slot))
    h = _gate(tmp_path)
    try:
        llm_finder.set_finder_prompt("v2")
        llm_finder.set_finder_prompt_by_slot({"gemma4-26b-a4b": "v3"})
        finders = _get(_app(h)).json()["finders"]
        catalogue = h.router.runtime.catalogue
        assert finders == [
            {"slot": "gemma4-e4b", "job": "fast", "role": "finder-fast", "model_id": "gemma4-e4b",
             "display_name": catalogue.get("gemma4-e4b").display_name, "prompt": "v2"},
            {"slot": "gemma4-26b-a4b", "job": "thorough", "role": "finder-thorough", "model_id": "gemma4-26b-a4b",
             "display_name": catalogue.get("gemma4-26b-a4b").display_name, "prompt": "v3"},
        ]
    finally:
        h.cloud.close()


def test_store_counts_read_no_value(tmp_path):
    from catalogue_fakes import known_miss
    from test_known_miss import central_export, in_sweep
    from themis_shield.catalogues.false_positives import FalsePositiveCatalogue
    from themis_shield.catalogues.gate import FalsePositiveGate, KnownMissSweep
    from themis_shield.dpapi import NullProtector
    from themis_shield.vault import Vault

    h = _gate(tmp_path)
    moment = [datetime(2026, 12, 11, 9, tzinfo=timezone.utc)]
    vault = Vault(tmp_path / "vault.db", protector=NullProtector(), insecure_test_only=True,
                  clock=lambda: moment[0])
    try:
        vault.put("conversation-a", "⟦P:000001⟧", "PRIVATE_VAULT_VALUE_ONE")
        vault.put("conversation-a", "⟦P:000002⟧", "PRIVATE_VAULT_VALUE_TWO")
        moment[0] += timedelta(hours=3)
        vault.put("conversation-b", "⟦P:000003⟧", "PRIVATE_VAULT_VALUE_THREE")
        moment[0] += timedelta(hours=2)  # conversation-a is now idle for five hours: expired, not counted
        h.router.vault = vault
        register = known_miss(tmp_path)
        in_sweep(register, register.add_pattern(
            "rule", r"\bZQ[0-9]{3}-[A-Z]{3}\b", entity_type="INTERNAL_ID", source="operator",
            proposed_by="synthetic-operator-a",
        ))
        register.add_pattern(  # proposed only: not in the sweep, not counted
            "rule", r"\bZR[0-9]{3}-[A-Z]{3}\b", entity_type="INTERNAL_ID", source="operator",
            proposed_by="synthetic-operator-a",
        )
        register.import_snapshot(central_export(tmp_path, 2), actor_identity="synthetic-operator-b")
        h.router.known_miss = KnownMissSweep(register, timedelta(days=7))
        store = FalsePositiveCatalogue(tmp_path / "fp.db", create=True)
        entry = store.propose(profile="default", label="PERSON", phrase="Harbour Committee",
                              proposed_by="synthetic-operator-a")
        store.accept(entry, actor_identity="synthetic-operator-b")
        h.router.fp_catalogue = FalsePositiveGate(store, "default")
        response = _get(_app(h))
        stores = response.json()["stores"]
        assert stores["vault"] == {"conversations": 1, "mappings": 1}
        assert stores["known_miss"]["enabled"] is True and stores["known_miss"]["entries"] == 2
        assert stores["known_miss"]["snapshot_age_seconds"] == pytest.approx(2 * 86400, abs=5)
        assert stores["false_positives"] == {"enabled": True, "entries": 1}
        for value in ("PRIVATE_VAULT_VALUE", "Harbour Committee", "ZQ[0-9]", "QX[0-9A-Z]", "\\\\b"):
            assert value not in response.text
    finally:
        vault.close()
        h.cloud.close()


def test_catalogue_counts_are_kept_for_ten_seconds_and_counted_once_under_concurrent_polls(tmp_path):
    """Review L7: each poll counted every row of both catalogues inside an IMMEDIATE transaction. The counts are now
    kept for 10 s per gate (thread-safe, numbers only); the snapshot age still follows the clock; a replaced catalogue
    or an elapsed period counts afresh; a failed count is not kept."""
    from concurrent.futures import ThreadPoolExecutor

    tick = [100.0]
    cache = status.CountCache(10.0, clock=lambda: tick[0])
    calls = {"imports": 0, "active": 0}
    exported = datetime(2026, 12, 9, tzinfo=timezone.utc)

    class Register:
        def imports(self):
            calls["imports"] += 1
            time.sleep(0.01)
            return [{"exported_utc": "2026-12-09T00:00:00+00:00", "entries": 3}]

        def entries(self, state):
            return ["one", "two"]

    class Sweep:
        register, max_age = Register(), timedelta(days=7)

    class Catalogue:
        def active(self, scope, now):
            calls["active"] += 1
            return ["only"]

    class FalsePositives:
        catalogue, scope = Catalogue(), "default"

    class Router:
        known_miss, fp_catalogue = Sweep(), FalsePositives()
        now = exported + timedelta(hours=1)

        def clock(self):
            return self.now

    router = Router()
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: (status.known_miss_counts(router, cache),
                                           status.false_positive_counts(router, cache)), range(16)))
    assert calls == {"imports": 1, "active": 1}  # sixteen concurrent polls, one count each
    assert all(miss["entries"] == 5 and fp["entries"] == 1 for miss, fp in results)
    router.now += timedelta(seconds=7)
    tick[0] += 9.9
    assert status.known_miss_counts(router, cache)["snapshot_age_seconds"] == 3600 + 7  # the age follows the clock
    assert calls["imports"] == 1
    tick[0] += 0.2  # ten seconds have passed: counted afresh
    status.known_miss_counts(router, cache)
    status.false_positive_counts(router, cache)
    assert calls == {"imports": 2, "active": 2}
    router.fp_catalogue = FalsePositives()  # another catalogue object: never the old count
    status.false_positive_counts(router, cache)
    assert calls["active"] == 3

    def broken():
        raise RuntimeError("count failed")

    with pytest.raises(RuntimeError):
        cache.get("other", router, broken)
    assert cache.get("other", router, lambda: 7) == 7  # a failure is not kept
    # Without a cache (the function's default) every call counts, as before.
    status.false_positive_counts(router)
    assert calls["active"] == 4


def test_the_app_polls_count_the_catalogues_once_per_period(tmp_path):
    h = _gate(tmp_path)
    counted = []

    class Catalogue:
        def active(self, scope, now):
            counted.append(1)
            return []

    class FalsePositives:
        catalogue, scope = Catalogue(), "default"

    try:
        h.router.fp_catalogue = FalsePositives()
        app = _app(h)
        for _ in range(3):
            assert _get(app).json()["stores"]["false_positives"] == {"enabled": True, "entries": 0}
        assert len(counted) == 1
    finally:
        h.cloud.close()
