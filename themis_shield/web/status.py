"""GET /api/status (0.6.1): the read-only, value-free truth sources the local interface shows.

Every item comes from the object that holds it in the running gate. An item that cannot be sourced truthfully is
``null`` and its name is listed in ``unavailable``: never a guess, never a default presented as a measurement.

Value-free: no original text, no token, no hash of an original, no environment variable VALUE (names only), no
known-miss pattern, no false-positive phrase. Store counts are counts; the configuration shows only keys the gate's
own code reads (any other key is counted, never echoed, because its name or value could hold anything).
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date, datetime, time as clock_time, timezone
import hashlib
import importlib
import os
from pathlib import Path
import re
import sys
from threading import Lock
import tomllib
from typing import Any, Mapping

# Keys read from each configuration table, by the code that reads them (map section 3; integration.CONFIG_TABLES
# lists the tables). Where the code keeps its own list it is used; [gate], [profiles], [register], [capacity],
# [markings], [policy], [legend], [runtime], [vault] and [pictures] check or read fixed names inline, copied here.
from themis_shield.canary import CANARY_KEYS
from themis_shield.catalogues.gate import FALSE_POSITIVE_KEYS, KNOWN_MISS_KEYS, TRIPWIRE_KEYS
from themis_shield.cloud import CloudSettings
from themis_shield.integration import (
    DETECTION_KEYS, HOOKS_KEYS, RUNTIME_PATH_KEYS, RUNTIME_TEXT_KEYS, TYPED_KEYS,
)

TABLE_KEYS: dict[str, frozenset] = {
    "gate": frozenset({
        "synthetic_only", "requester_identity", "synthetic_cloud_authorised", "local_authorised",
        "pilot_fixture_enabled", "operator_console_enabled", "operator_identity", "allowed_local_tools",
    }),
    "profiles": frozenset({"dir"}),
    "markings": frozenset({"profile", "confirm_at", "local_only_at"}),
    "cloud": frozenset({"profile", *(item.name for item in fields(CloudSettings))}),
    "register": frozenset({"factory", "path", "business_timezone"}),
    "runtime": frozenset({"settings_file", "catalogue", *RUNTIME_PATH_KEYS, *RUNTIME_TEXT_KEYS}),
    "detection": frozenset(DETECTION_KEYS),
    "policy": frozenset({"version", "quasi_id_ask"}),
    "legend": frozenset({"enabled", "sensitive_categories"}),
    "typed": frozenset(TYPED_KEYS),
    "hooks": frozenset(HOOKS_KEYS),
    "vault": frozenset({"protector", "passphrase_env", "insecure_test_only", "path"}),
    "capacity": frozenset({"file"}),
    "pictures": frozenset({"mode"}),
    "known_miss": frozenset(KNOWN_MISS_KEYS),
    "false_positives": frozenset(FALSE_POSITIVE_KEYS),
    "tripwire": frozenset(TRIPWIRE_KEYS),
    "canary": frozenset(CANARY_KEYS),
}
TOP_LEVEL = "(top level)"
_NOTICE_CODE = re.compile(r"\[([A-Z][A-Z0-9_]*)\]")


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _plain(value: Any) -> Any:
    """A TOML value as JSON: dates and times become ISO text; tables and arrays keep their shape."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, (datetime, date, clock_time)):
        return value.isoformat()
    return value


# -- the configuration as loaded ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ConfigFacts:
    """The configuration file as the gate loaded it: kept at start, never re-read while the gate runs."""

    path: str
    sha256: str
    loaded_at: str
    tables: dict
    unlisted_keys: dict
    notices: tuple
    synthetic_only: bool

    def view(self) -> dict:
        return {
            "path": self.path, "sha256": self.sha256, "loaded_at": self.loaded_at,
            "tables": _plain(self.tables), "unlisted_keys": dict(self.unlisted_keys),
        }


def _tables(config: Mapping[str, Any]) -> tuple[dict, dict]:
    tables, unlisted = {}, {}
    for name, value in config.items():
        known = TABLE_KEYS.get(name)
        if known is None or not isinstance(value, Mapping):
            unlisted[TOP_LEVEL] = unlisted.get(TOP_LEVEL, 0) + 1
            continue
        tables[name] = {key: item for key, item in value.items() if key in known}
        extra = sum(1 for key in value if key not in known)
        if extra:
            unlisted[name] = extra
    return tables, unlisted


def capture_config(path, *, now=None) -> ConfigFacts | None:
    """Read the configuration file once: its bytes, their sha256, the tables parsed from the same bytes, the start-up
    notice codes and the time. ``None`` when anything fails: a status record never refuses or changes a start.

    Call it just before the gate is built (``build_router`` reads the file itself), then ``confirm_config`` after."""
    try:
        location = Path(path).expanduser()
        raw = location.read_bytes()
        config = tomllib.loads(raw.decode("utf-8"))
        from themis_shield.startup import config_notices
        notices = tuple(
            match.group(1) for line in config_notices(config) for match in [_NOTICE_CODE.search(line)] if match
        )
        tables, unlisted = _tables(config)
        gate = config.get("gate")
        return ConfigFacts(
            path=os.path.abspath(location), sha256=hashlib.sha256(raw).hexdigest(),
            loaded_at=_utc_text(now if now is not None else datetime.now(timezone.utc)),
            tables=tables, unlisted_keys=unlisted, notices=notices,
            synthetic_only=isinstance(gate, Mapping) and gate.get("synthetic_only") is True,
        )
    except Exception:
        return None


def confirm_config(facts: ConfigFacts | None, path) -> ConfigFacts | None:
    """``facts`` if the file still has the bytes it had when captured (so the gate, which read it in between, loaded
    those bytes); ``None`` if it changed or cannot be read: then the status says the configuration is unavailable."""
    if facts is None:
        return None
    try:
        raw = Path(path).expanduser().read_bytes()
    except Exception:
        return None
    return facts if hashlib.sha256(raw).hexdigest() == facts.sha256 else None


# -- OCR -----------------------------------------------------------------------------------------------------------

# formats.ocr sets these when it is imported (thread caps for onnxruntime). The gate's llama-server processes inherit
# the gate's environment, so importing the module only to report on it must not change them.
_THREAD_VARIABLES = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
_IMPORT_LOCK = Lock()


def import_quietly(name: str, variables=_THREAD_VARIABLES):
    """Import ``name`` and put back ``variables`` in os.environ as they were (set, changed or absent)."""
    with _IMPORT_LOCK:
        if name in sys.modules:
            return sys.modules[name]
        saved = {variable: os.environ.get(variable) for variable in variables}
        try:
            return importlib.import_module(name)
        finally:
            for variable, value in saved.items():
                if value is None:
                    os.environ.pop(variable, None)
                else:
                    os.environ[variable] = value


def _onnx_providers():
    onnxruntime = import_quietly("onnxruntime")
    return tuple(onnxruntime.get_available_providers())


def _child_env():
    from themis_shield.formats.pdf_child import child_env
    return child_env()


class OcrProbe:
    """OCR availability and devices from formats/ocr.py and formats/pdf_child.child_env, WITHOUT an engine.

    ``available()`` (imports onnxruntime and rapidocr and hashes the three model files) and onnxruntime's provider list
    are read once and kept for the life of the process: neither changes while it runs, and the check is too costly
    for every poll. THEMIS_OCR_DEVICE is read on every call (through ``ocr_device``, which never returns the text
    written). The capped PDF child's device is what ``child_env`` would hand it: only that one variable of the copied
    environment is looked at."""

    def __init__(self, *, module=None, providers=None, child_env=None):
        self._module, self._providers, self._child_env = module, providers or _onnx_providers, child_env or _child_env
        self._lock = Lock()
        self._fixed = None

    def _ocr(self):
        if self._module is None:
            self._module = import_quietly("themis_shield.formats.ocr")
        return self._module

    def _checked(self):
        with self._lock:
            if self._fixed is None:
                ocr = self._ocr()
                reason = ocr.available()
                try:
                    providers = tuple(self._providers())
                except Exception:
                    providers = None
                self._fixed = (reason, providers)
            return self._fixed

    def __call__(self) -> dict:
        ocr = self._ocr()
        reason, providers = self._checked()
        setting = ocr.ocr_device()
        child = self._child_env().get(ocr.OCR_DEVICE_ENV)
        return {
            "available": reason is None, "reason": reason, "setting": setting,
            # What the gate's own process would ask for: DirectML when ocr.use_gpu says so, else the CPU. Unknown
            # (null) when onnxruntime cannot be imported at all.
            "gate_process": None if providers is None else ("gpu" if ocr.use_gpu(providers) else "cpu"),
            "pdf_child": {"dml": "gpu", "cpu": "cpu"}.get(child),
        }


# -- finders ---------------------------------------------------------------------------------------------------------

FINDER_JOBS = (("gemma4-e4b", "fast", "finder-fast"), ("gemma4-26b-a4b", "thorough", "finder-thorough"))


def finders(router) -> list[dict]:
    """Each finder slot by job, with the catalogue entry it runs and its prompt version.

    A slot is resolved exactly as the scheduler resolves it (``role_models.get(slot, slot)``, then the catalogue):
    the slot ids are model ids, so whatever model the catalogue puts under that id is the one that runs."""
    from themis_shield.detectors.llm_finder import FINDER_SLOTS, finder_prompt_version
    runtime = router.runtime
    role_models = getattr(runtime, "role_models", None) or {}
    result = []
    for slot, job, role in FINDER_JOBS:
        if slot not in FINDER_SLOTS:
            raise LookupError("finder slots changed")
        model_id = role_models.get(slot, slot)
        entry = runtime.catalogue.get(model_id)
        result.append({
            "slot": slot, "job": job, "role": role, "model_id": entry.id, "display_name": entry.display_name,
            "prompt": finder_prompt_version(slot),
        })
    return result


# -- stores ----------------------------------------------------------------------------------------------------------


def vault_counts(vault) -> dict:
    """Live conversations and their placeholders in the SQLite vault: two COUNTs, nothing decrypted.

    A conversation idle for longer than the vault's expiry is not counted (it cannot be restored any more), even if
    the hourly purge has not removed it yet. Reads the vault's own connection under its own lock."""
    database, lock = getattr(vault, "_db", None), getattr(vault, "allocation_lock", None)
    idle, clock = getattr(vault, "_idle", None), getattr(vault, "_clock", None)
    if database is None or lock is None or idle is None or clock is None:
        raise LookupError("vault counts unavailable")
    cutoff = (clock() - idle).astimezone(timezone.utc).isoformat(timespec="microseconds")
    with lock:
        conversations = database.execute(
            "SELECT COUNT(*) FROM conversation_keys WHERE last_used_utc > ?", (cutoff,),
        ).fetchone()[0]
        mappings = database.execute(
            "SELECT COUNT(*) FROM mappings WHERE conversation_id IN "
            "(SELECT conversation_id FROM conversation_keys WHERE last_used_utc > ?)", (cutoff,),
        ).fetchone()[0]
    return {"conversations": int(conversations), "mappings": int(mappings)}


class CountCache:
    """The two catalogue counts, kept for ``seconds`` (review L7). Counting reads every row inside an IMMEDIATE
    transaction (a reserved lock, DD-79), and the page polls every 2 s during a check and every 30 s per tab; a
    known-miss sweep waiting on that lock with its 5 s busy timeout can turn into a spurious BLOCK. So at most one
    count per catalogue every ``seconds``, whatever the number of polls.

    Value-free: only the numbers and the export time of the oldest imported snapshot are kept, never a pattern or a
    phrase. Thread-safe: one lock, held while a count runs, so concurrent polls count once. A count is kept only for
    the same catalogue object (a gate whose catalogue is replaced counts afresh); a failed count is not kept."""

    def __init__(self, seconds: float = 10.0, *, clock=None):
        import time
        self.seconds, self._clock = seconds, clock or time.monotonic
        self._lock = Lock()
        self._kept: dict[str, tuple[object, float, Any]] = {}

    def get(self, name: str, source: object, count):
        with self._lock:
            kept = self._kept.get(name)
            now = self._clock()
            if kept is not None and kept[0] is source and now < kept[1]:
                return kept[2]
            value = count()
            self._kept[name] = (source, now + self.seconds, value)
            return value


def _uncached(name, source, count):
    return count()


def known_miss_counts(router, cache: CountCache | None = None) -> dict:
    """Entries the final sweep uses (local entries in the sweep and imported ones) and the age of the oldest imported
    snapshot. Only counts and export times leave this function; no pattern. The rows are counted at most once per
    ``cache`` period; the age is worked out from the clock on every call."""
    from themis_shield.catalogues.store import parse_stamp
    sweep = getattr(router, "known_miss", None)
    if sweep is None:
        return {"enabled": False, "entries": None, "snapshot_age_seconds": None}
    register = sweep.register

    def count():
        imports = register.imports()
        local = len(register.entries("in_sweep"))
        oldest = min((parse_stamp(item["exported_utc"]) for item in imports), default=None)
        return local + sum(int(item["entries"]) for item in imports), oldest, len(imports)

    entries, oldest, sources = (cache.get if cache is not None else _uncached)("known_miss", register, count)
    now = router.clock()
    return {
        "enabled": True, "entries": entries,
        "snapshot_age_seconds": None if oldest is None else round((now - oldest).total_seconds()),
        "imported_sources": sources,
        "max_snapshot_age_seconds": round(sweep.max_age.total_seconds()),
    }


def false_positive_counts(router, cache: CountCache | None = None) -> dict:
    """Entries the gate would apply now (accepted, unexpired, in its scope). Only the count leaves this function; it
    is counted at most once per ``cache`` period."""
    gate = getattr(router, "fp_catalogue", None)
    if gate is None:
        return {"enabled": False, "entries": None}
    entries = (cache.get if cache is not None else _uncached)(
        "false_positives", gate, lambda: len(gate.catalogue.active(gate.scope, router.clock())),
    )
    return {"enabled": True, "entries": entries}


# -- the whole view ------------------------------------------------------------------------------------------------


def view(router, control, *, credential: Mapping[str, Any], config_facts: ConfigFacts | None, ocr,
         counts: CountCache | None = None) -> dict:
    """The GET /api/status body. Each item is computed on its own; a failure makes that item null and names it.
    ``counts`` keeps the two catalogue counts for a few seconds (the app passes one per gate)."""
    from themis_shield import __version__

    unavailable: list[str] = []

    def item(name, compute):
        try:
            value = compute()
        except Exception:
            value = None
        if value is None:
            unavailable.append(name)
        return value

    result = {
        "version": __version__,
        "role": credential["role"], "roles": list(credential["roles"]),
        "session_expires_at": credential["session_expires_at"],
        "synthetic_only": item("synthetic_only", lambda: config_facts.synthetic_only if config_facts else None),
        "config": item("config", lambda: config_facts.view() if config_facts else None),
        "notices": item("notices", lambda: list(config_facts.notices) if config_facts else None),
        "detection": item("detection", control.status),
        "ocr": item("ocr", ocr),
        "finders": item("finders", lambda: finders(router)),
    }
    result["stores"] = {
        "vault": item("stores.vault", lambda: vault_counts(router.vault)),
        "known_miss": item("stores.known_miss", lambda: known_miss_counts(router, counts)),
        "false_positives": item("stores.false_positives", lambda: false_positive_counts(router, counts)),
    }
    result["unavailable"] = unavailable
    return result
