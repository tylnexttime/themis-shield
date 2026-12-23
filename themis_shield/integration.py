"""Application-owned integration: configuration -> router. No service starts at import time.

The gate configuration is a TOML file that may live anywhere (``--config`` or
``THEMIS_CONFIG``). Deployment-specific pieces (marking scheme and policy,
institution allow-list, local model catalogue, cloud endpoint) are named
profiles resolved through :mod:`themis_shield.profiles`, so a deployment keeps
them in its own external directory without forking this code.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import fields
import importlib
import os
from pathlib import Path
import tomllib
from typing import Any, Mapping

from .cloud import CloudClient, CloudSettings
from .config import DeploymentProfile, UseCasePolicy
from .detectors import DetectionTargets
from .detectors.llm_finder import configure_finder
from .detectors.rules import set_rule_packs
from .detectors.markings import (
    MarkingPolicy, MarkingProfile, load_marking_profile, set_marking_profile,
)
from .profiles import load_profile_json, profile_path
from .protectors import build_protector
from .register.pilot import PilotAutoApprover
from .register.sqlite_store import SqliteRegister
from .router import Router, utc_now
from .runtime import RuntimeSettings, build_runtime
from .runtime.calibration import CalibrationStore
from .runtime.catalogue import Catalogue
from .runtime.modes import SequentialFinderClient
from .detectors.typed import LlamaServerTypedRuntime
from .runtime.resources import read_identity
from .startup import ConfigInvalid, toml_position
from .timezone import set_business_timezone
from .vault import Vault

CONFIG_ENV = "THEMIS_CONFIG"
DEFAULT_REGISTER_FACTORY = "themis_shield.integration:register_factory"
_SECRET_WORDS = ("key", "secret", "token", "password", "bearer", "credential")


def register_factory(*, requester_identity=None, path=None):
    return SqliteRegister(
        path, requester_identity=(
            requester_identity
            or os.environ.get("THEMIS_SYNTHETIC_REQUESTER", "synthetic-requester-01")
        ),
    )


def default_config_path() -> Path:
    return Path(os.environ.get(CONFIG_ENV) or "config/local.toml")


def load_config(path) -> dict:
    """Read the configuration file. A syntax error is raised as the same class (``tomllib.TOMLDecodeError``, a
    ValueError) with a fixed message and the parser's line and column only (0.6.1): some of the parser's own messages
    quote the file, and `themis vet` prints the message."""
    with Path(path).expanduser().open("rb") as stream:
        try:
            return tomllib.load(stream)
        except tomllib.TOMLDecodeError as error:
            where = toml_position(error)
            raise tomllib.TOMLDecodeError(
                "the configuration file is not valid TOML" + (f" ({where})" if where else "")
            ) from None


@contextmanager
def _settings_of(table: str):
    """Name the fixed table a ValueError or TypeError came from, for the start-up refusal's "where" (0.6.1).

    The name is put on the same exception as an attribute (``config_table``), so its class and message stay as they
    were and every caller catches it as before; an error that already says where (ConfigInvalid) is left alone.
    ``startup.config_where`` checks the name against CONFIG_TABLES and never reads the message."""
    try:
        yield
    except (ValueError, TypeError) as error:
        if getattr(error, "config_table", None) is None and getattr(error, "config_kind", None) is None:
            try:
                error.config_table = table
            except AttributeError:
                pass
        raise


def profiles_dir(config: Mapping[str, Any]) -> str | None:
    """The external, deployment-owned profiles directory, if configured."""
    value = (config.get("profiles") or {}).get("dir") or None
    return str(Path(value).expanduser()) if value else None


def configure_markings(config: Mapping[str, Any]) -> MarkingProfile:
    """Load ``[markings] profile`` and apply any policy override; activate it."""
    section = dict(config.get("markings") or {})
    unknown = set(section) - {"profile", "confirm_at", "local_only_at"}
    if unknown:
        raise ConfigInvalid("unknown [markings] settings", table="markings", kind="unknown-setting")
    with _settings_of("markings"):
        profile = load_marking_profile(section.get("profile") or "generic", profiles_dir(config))
        if "confirm_at" in section or "local_only_at" in section:
            profile = profile.with_policy(MarkingPolicy(
                section.get("confirm_at", profile.policy.confirm_at),
                section.get("local_only_at", profile.policy.local_only_at),
            ))
        return set_marking_profile(profile)


def configure_rule_packs(config: Mapping[str, Any]) -> tuple[str, ...]:
    """Activate ``[detection] rule_packs`` (default: core only)."""
    packs = (config.get("detection") or {}).get("rule_packs")
    with _settings_of("detection"):
        return set_rule_packs(packs if packs else None)


def _reject_secrets(table: Mapping[str, Any], where: str) -> None:
    allowed = {item.name for item in fields(CloudSettings)}
    for key in table:
        lowered = key.lower()
        if key not in allowed and any(word in lowered for word in _SECRET_WORDS):
            raise ConfigInvalid(f"{where} must not contain credentials; name an env var in api_key_env",
                                table="cloud", kind="credential-setting")


def cloud_settings(config: Mapping[str, Any]) -> CloudSettings:
    """Build cloud settings from ``[cloud]``, optionally layered on a cloud profile."""
    section = dict(config.get("cloud") or {})
    name = section.pop("profile", None)
    values: dict[str, Any] = {}
    if name:
        with _settings_of("cloud"):
            document = load_profile_json("cloud", name, profiles_dir(config))
        if not isinstance(document, dict):
            raise ConfigInvalid("invalid cloud profile", table="cloud")
        document = {key: value for key, value in document.items() if not key.startswith("_")}
        _reject_secrets(document, "cloud profile")
        values.update(document)
    _reject_secrets(section, "[cloud]")
    values.update(section)
    allowed = {item.name for item in fields(CloudSettings)}
    if set(values) - allowed:
        raise ConfigInvalid("unknown cloud settings", table="cloud", kind=(
            "unknown-setting" if set(section) - allowed else "unknown-profile-setting"))
    with _settings_of("cloud"):
        if values.get("capture_dir"):
            values["capture_dir"] = Path(values["capture_dir"]).expanduser()
        return CloudSettings(**values)


def institution_profile(config: Mapping[str, Any]) -> dict | None:
    """Load ``[detection] institution_profile`` (allow-list facts), if named."""
    name = (config.get("detection") or {}).get("institution_profile") or None
    if not name:
        return None
    with _settings_of("detection"):
        document = load_profile_json("institution", name, profiles_dir(config))
    if not isinstance(document, dict):
        raise ConfigInvalid("invalid institution profile", table="detection")
    return document


# Every key the gate reads from [detection], and where: tracer_model_directory and tracer_artefact_manifest_id
# (build_router; startup.check_tracer_manifest), rule_packs (configure_rule_packs), institution_profile
# (institution_profile; catalogues.gate), finder_context, finder_prompt and finder_prompt_by_slot
# (configure_finder_prompt), version and fixes (configure_versions).
DETECTION_KEYS = frozenset({
    "tracer_model_directory", "tracer_artefact_manifest_id", "rule_packs", "institution_profile",
    "finder_context", "finder_prompt", "finder_prompt_by_slot", "version", "fixes",
})
# [detection] keys refused at the top level of the file (written above every table header, TOML puts them there and
# nothing reads them). "version" and "fixes" are left out: as top-level names they are too generic to claim.
DETECTION_ONLY_KEYS = DETECTION_KEYS - {"version", "fixes"}
# Every top-level table the gate reads, and where: gate (build_router; startup.check_config), profiles (profiles_dir),
# markings (configure_markings), cloud (cloud_settings), register (build_router; catalogues.cli), runtime
# (runtime_settings), detection (above), policy (configure_versions), legend (configure_legend_settings), typed
# (configure_typed_tier), hooks (hooks_policy), vault (build_router; vetting; catalogues), capacity (build_router),
# pictures (vetting.main), known_miss, false_positives and tripwire (catalogues.gate.settings), canary
# (canary.configure). A table under any other name is read by nothing.
CONFIG_TABLES = frozenset({
    "gate", "profiles", "markings", "cloud", "register", "runtime", "detection", "policy", "legend", "typed", "hooks",
    "vault", "capacity", "pictures", "known_miss", "false_positives", "tripwire", "canary",
})


def _is_table(value: Any) -> bool:
    """A TOML table (``[name]``) or array of tables (``[[name]]``)."""
    return isinstance(value, Mapping) or (
        isinstance(value, list) and bool(value) and all(isinstance(item, Mapping) for item in value))


def check_detection_settings(config: Mapping[str, Any]) -> None:
    """Refuse an unknown ``[detection]`` key, a ``[detection]`` key written anywhere else, or a table nothing reads.

    Review of a41f0b9, finding 1: a misspelt key (``finder_prompt_by_slots``) was ignored without a word and the
    default prompt ran; refused now, like [markings], [policy], [legend], [typed], [hooks] and [runtime] (DD-56)
    (CONFIG_INVALID at start-up).

    Pre-release review of 0.6, finding 1: the same line under a misspelt table name (``[detections]``,
    ``[Detection]``) or under another table (``[gate]``, ``[profiles]``, ``[register]``) was still ignored. Refused
    now: any top-level table whose name is not in CONFIG_TABLES, and any DETECTION_ONLY_KEYS name as a key of another
    top-level table. The messages name no value and no name taken from the file."""
    section = config.get("detection") or {}
    if not isinstance(section, Mapping):
        raise ConfigInvalid("invalid [detection] section", table="detection", kind="value")
    if set(section) - DETECTION_KEYS:
        raise ConfigInvalid("unknown [detection] settings", table="detection", kind="unknown-setting")
    if set(config) & DETECTION_ONLY_KEYS:
        # 0.6.1: the refusal names the key, which is one of the code's own names (DETECTION_ONLY_KEYS).
        raise ConfigInvalid("[detection] settings outside the [detection] table", kind="misplaced-setting",
                            key=sorted(set(config) & DETECTION_ONLY_KEYS)[0])
    for name, table in config.items():
        if name not in CONFIG_TABLES and _is_table(table):
            raise ConfigInvalid("unknown configuration table", kind="unknown-table")
        if name != "detection" and isinstance(table, Mapping) and set(table) & DETECTION_ONLY_KEYS:
            # Only a known table gets here (an unknown one was refused just above); config_where checks it again.
            raise ConfigInvalid("[detection] settings outside the [detection] table", table=name,
                                kind="misplaced-setting", key=sorted(set(table) & DETECTION_ONLY_KEYS)[0])


def configure_finder_prompt(config: Mapping[str, Any], institution: Mapping | None) -> dict:
    """Apply ``[detection] finder_context`` and ``finder_prompt``, the opt-in per-slot override
    ``[detection.finder_prompt_by_slot]`` (slot role id = version), and the institution profile's
    ``finder_do_not_flag`` list (the deployment's own "do not list" items).

    An unknown ``[detection]`` key, an unknown slot or version in the override, a ``finder_prompt`` that is not
    a known version (``false`` included; absent or ``""`` is the default), or a ``finder_context`` that is not a
    phrase (``false``, ``0`` or an empty list included since the pre-release review of 0.6, finding 9; absent or
    ``""`` is the default) raises ``ValueError``, so the start is refused."""
    check_detection_settings(config)
    detection = config.get("detection") or {}
    prompt = detection.get("finder_prompt")
    context = detection.get("finder_context")
    from .detectors.llm_finder import DEFAULT_FINDER_CONTEXT
    with _settings_of("detection"):
        return configure_finder(
            context=DEFAULT_FINDER_CONTEXT if context is None or context == "" else context,
            prompt_version=None if prompt is None or prompt == "" else prompt,
            do_not_flag=(institution or {}).get("finder_do_not_flag"),
            prompt_by_slot=detection.get("finder_prompt_by_slot"),
        )


def configure_versions(config: Mapping[str, Any]) -> dict:
    """Apply ``[detection] version`` / ``fixes`` and ``[policy] version`` / ``quasi_id_ask`` (defaults: v0.2).

    ``version = "v0.1"`` in both tables restores the evaluated v0.1 behaviour (kept as a negative control).
    """
    from .detectors.settings import configure_detection_fixes, configure_detection_version
    from .policy import configure_policy

    detection = config.get("detection") or {}
    policy = dict(config.get("policy") or {})
    if set(policy) - {"version", "quasi_id_ask"}:
        raise ConfigInvalid("unknown [policy] settings", table="policy", kind="unknown-setting")
    with _settings_of("detection"):
        version = configure_detection_version(detection.get("version") or None)
        fixes = configure_detection_fixes(detection.get("fixes"))
    with _settings_of("policy"):
        chosen = configure_policy(policy.get("version") or None, quasi_id_ask=policy.get("quasi_id_ask"))
    return {"detection": version, "detection_fixes": fixes, "policy": chosen}


def configure_legend_settings(config: Mapping[str, Any]) -> dict:
    """Apply ``[legend]``: the placeholder legend (v0.4). Off by default; ``enabled = true`` sends one line per
    placeholder saying what kind of value it hides, and ``sensitive_categories = true`` (also off by default) names a
    sensitive statement's category instead of the generic "a sensitive statement about a person"."""
    from .legend import configure_legend

    table = dict(config.get("legend") or {})
    if set(table) - {"enabled", "sensitive_categories"}:
        raise ConfigInvalid("unknown [legend] settings", table="legend", kind="unknown-setting")
    with _settings_of("legend"):
        return configure_legend(table.get("enabled"), sensitive_categories=table.get("sensitive_categories"))


TYPED_KEYS = {
    "enabled", "families", "temperatures", "margin", "min_label_mass", "mixed_families", "indirect_substitute",
    "max_state_chars", "model_role",
    # The subject check (off unless subject_lift names a path); subject_capture is an evaluation setting, like ask_all.
    "subject_lift", "subject_margin", "max_document_chars",
}


def configure_typed_tier(config: Mapping[str, Any]):
    """Apply ``[typed]``: the v0.3 typed-decision tier (T1.5). Off by default; ``enabled = false`` is exactly v0.3
    without the tier. ``ask_all`` is an evaluation-capture setting and cannot be set here."""
    from .detectors.typed import configure_typed

    table = dict(config.get("typed") or {})
    if set(table) - TYPED_KEYS:
        raise ConfigInvalid("unknown [typed] settings", table="typed", kind="unknown-setting")
    if "temperatures" in table and not isinstance(table["temperatures"], Mapping):
        raise ConfigInvalid("invalid [typed] temperatures", table="typed", kind="value")
    if "temperatures" in table:
        table["temperatures"] = dict(table["temperatures"])
    with _settings_of("typed"):
        return configure_typed(**table)


HOOKS_KEYS = {
    "cloud_authorised", "roots", "allowed_tools", "drafts_dir",
    "destination_id", "model", "deployment_type",
}


def hooks_policy(config: Mapping[str, Any]):
    """Build the trusted Claude Code hook policy from ``[hooks]``.

    Absent or empty, the policy stays closed: preparation-only (prompts with
    personal data get a de-identified draft, everything else is refused), no
    workspace roots, so no file tool is ever admitted.
    """
    from .hooks.protocol import DEFAULT_TOOLS
    from .hooks.service import HookPolicy

    section = config.get("hooks") or {}
    if not isinstance(section, Mapping):
        raise ConfigInvalid("invalid [hooks] section", table="hooks", kind="value")
    if set(section) - HOOKS_KEYS:
        raise ConfigInvalid("unknown [hooks] settings", table="hooks", kind="unknown-setting")
    values: dict[str, Any] = {}
    if "cloud_authorised" in section:
        if type(section["cloud_authorised"]) is not bool:
            raise ConfigInvalid("[hooks] cloud_authorised must be a boolean", table="hooks", kind="value")
        values["cloud_authorised"] = section["cloud_authorised"]
    roots = section.get("roots", [])
    if not isinstance(roots, list) or any(type(item) is not str or not item.strip() for item in roots):
        raise ConfigInvalid("[hooks] roots must be a list of directory paths", table="hooks", kind="value")
    resolved = []
    for item in roots:
        path = Path(item).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise ConfigInvalid("[hooks] roots must be existing absolute directories", table="hooks", kind="value")
        resolved.append(path)
    values["roots"] = tuple(resolved)
    if "allowed_tools" in section:
        tools = section["allowed_tools"]
        if not isinstance(tools, list) or any(type(item) is not str for item in tools):
            raise ConfigInvalid("[hooks] allowed_tools must be a list of tool names", table="hooks", kind="value")
        if not set(tools) <= DEFAULT_TOOLS:
            raise ConfigInvalid("[hooks] allowed_tools names an unsupported tool", table="hooks", kind="value")
        values["allowed_tools"] = frozenset(tools)
    drafts = section.get("drafts_dir") or None
    if drafts is not None:
        if type(drafts) is not str:
            raise ConfigInvalid("[hooks] drafts_dir must be a path", table="hooks", kind="value")
        path = Path(drafts).expanduser()
        if not path.is_absolute():
            raise ConfigInvalid("[hooks] drafts_dir must be an absolute path", table="hooks", kind="value")
        values["drafts_dir"] = path
    for key in ("destination_id", "model", "deployment_type"):
        if key in section:
            if type(section[key]) is not str:
                raise ConfigInvalid(f"[hooks] {key} must be text", table="hooks", kind="value")
            values[key] = section[key]
    with _settings_of("hooks"):
        return HookPolicy(**values)


RUNTIME_PATH_KEYS = ("engines_dir", "marian_profiles_dir")
RUNTIME_TEXT_KEYS = ("marian_objective", "strata_api_key_env")


def _model_available(settings: RuntimeSettings, entry) -> bool:
    """What the web app shows as available: the entry's own engine (an alternative engine where it names one, as the
    start-up check uses; DD-59) and every part of its model file."""
    from .inference import TargetUnavailable
    from .startup import split_model_parts
    if entry.runtime != "llamacpp":
        return False
    try:
        engine = settings.engine_for(entry)
    except TargetUnavailable:
        return False
    return Path(engine).is_file() and all((settings.models_dir / part).is_file()
                                          for part in split_model_parts(entry.file))


def runtime_settings(config: Mapping[str, Any]) -> RuntimeSettings:
    """Runtime settings file, an optional ``[runtime] catalogue`` profile and
    the back-end keys of ``[runtime]`` (non-empty values override the file)."""
    from dataclasses import replace

    section = config.get("runtime") or {}
    # DD-56: an unknown key here (models_dir, engine_path: they belong in the runtime settings file) was ignored
    # without a word; refused now, like [policy], [legend], [typed] and [hooks] (CONFIG_INVALID at start-up).
    unknown = set(section) - {"settings_file", "catalogue"} - set(RUNTIME_PATH_KEYS) - set(RUNTIME_TEXT_KEYS)
    if unknown:
        raise ConfigInvalid("unknown [runtime] settings", table="runtime", kind="unknown-setting")
    with _settings_of("runtime"):
        settings = RuntimeSettings.load(
            Path(section["settings_file"]).expanduser() if section.get("settings_file") else None
        )
    if section.get("catalogue"):
        settings = replace(
            settings,
            catalogue_file=profile_path("catalogue", section["catalogue"], profiles_dir(config)),
        )
    overrides: dict[str, Any] = {}
    for key in RUNTIME_PATH_KEYS + RUNTIME_TEXT_KEYS:
        value = section.get(key)
        if value in (None, ""):
            continue
        if not isinstance(value, str):
            raise ConfigInvalid("invalid runtime back-end setting", table="runtime", kind="value")
        overrides[key] = Path(value).expanduser() if key in RUNTIME_PATH_KEYS else value
    return replace(settings, **overrides) if overrides else settings


class GateRouter(Router):
    """The router a configuration builds. The app's cleanup task calls ``cleanup_abandoned`` at start and every hour
    (web/app.py); here it also deletes the originals the chat vault's idle expiry has ended. ``Router.purge_idle``
    cannot: it knows only the chat conversations of this process, and runs only when a request arrives."""

    def cleanup_abandoned(self):
        try:
            return super().cleanup_abandoned()
        finally:
            self.vault.purge_expired(self.clock())


def build_router(config_path):
    config = load_config(config_path)
    from .startup import check_tracer_manifest

    # DD-61: refuse an empty or placeholder PII-Tracer review id before anything is opened (`themis vet` builds
    # the router here without check_config; `themis serve` has already refused it in check_config).
    check_tracer_manifest(config)
    gate = config["gate"]
    if gate.get("synthetic_only") is not True:
        raise ConfigInvalid("synthetic-only deployment required", table="gate", kind="value")
    flag_names = (
        "synthetic_cloud_authorised", "local_authorised",
        "pilot_fixture_enabled", "operator_console_enabled",
    )
    if any(type(gate.get(name, False)) is not bool for name in flag_names):
        raise ConfigInvalid("pilot flags must be booleans", table="gate", kind="value")
    requester = gate["requester_identity"]
    operator = gate.get("operator_identity", "named-synthetic-operator")
    if operator == requester:
        raise PermissionError("configured operator cannot be the requester")
    register_config = config.get("register") or {}
    with _settings_of("register"):
        # An unknown zone name raises ZoneInfoNotFoundError (a KeyError): startup.classify gives it CONFIG_INVALID.
        set_business_timezone(register_config.get("business_timezone") or None)
    configure_markings(config)
    configure_rule_packs(config)
    institution = institution_profile(config)
    configure_finder_prompt(config, institution)
    configure_versions(config)
    configure_legend_settings(config)
    typed = configure_typed_tier(config)
    hooks = hooks_policy(config)
    reference = register_config.get("factory", DEFAULT_REGISTER_FACTORY)
    path = register_config.get("path") or None
    if reference == DEFAULT_REGISTER_FACTORY:
        register = register_factory(requester_identity=requester, path=path)
    else:
        with _settings_of("register"):
            module, name = reference.split(":", 1)
            register = getattr(importlib.import_module(module), name)()
    if not isinstance(register, SqliteRegister) or register.requester_identity != requester:
        raise ConfigInvalid("configured SQLite register/requester contract mismatch", table="register")
    settings = runtime_settings(config)
    catalogue = Catalogue.load(settings.catalogue_file)
    try:
        catalogue = catalogue.with_calibration(
            CalibrationStore(settings.storage_dir / "calibration.json"),
            read_identity(settings.gpu_index).fingerprint,
        )
    except Exception:
        pass
    runtime = build_runtime(settings, catalogue)
    vault = cloud = None
    try:
        vault_config = dict(config.get("vault") or {})
        vault = Vault(
            Path(vault_config["path"]).expanduser() if vault_config.get("path") else None,
            protector=build_protector(vault_config),
            insecure_test_only=vault_config.get("insecure_test_only", False) is True,
        )
        # What an earlier run left: no conversation in memory points at it, so nothing else would ever delete it.
        vault.purge_expired(utc_now())
        cloud = CloudClient(cloud_settings(config))
        policy = UseCasePolicy(
            "synthetic-pilot", (cloud.settings.destination_id,),
            approved_for_cloud=gate.get("synthetic_cloud_authorised", False),
            requires_in_region_inference=False,
        )
        fixture = (
            PilotAutoApprover(register, True, operator)
            if gate.get("pilot_fixture_enabled", False) else None
        )
        detection = config.get("detection") or {}
        router = GateRouter(
            register=register, vault=vault, runtime=runtime, cloud=cloud,
            profile=DeploymentProfile(
                "synthetic-pilot", "1", (), (policy,), institution=institution,
            ),
            use_case=policy,
            targets=DetectionTargets(
                llm_client=SequentialFinderClient(runtime), thorough=True,
                typed=(LlamaServerTypedRuntime(SequentialFinderClient(runtime)) if typed.enabled else None),
                tracer_model_directory=str(Path(
                    detection.get("tracer_model_directory")
                    or settings.models_dir / "pii-tracer"
                ).expanduser()),
                tracer_artefact_manifest_id=detection.get("tracer_artefact_manifest_id", ""),
            ),
            requester_identity=requester,
            allowed_tools=frozenset(gate.get("allowed_local_tools", [])),
            local_authorised=gate.get("local_authorised", False),
            pilot_fixture_enabled=fixture is not None,
            pilot_approve=(
                lambda job: fixture.try_approve(job.job_id)
                if fixture is not None else None
            ),
        )
        router.hooks_policy = hooks
        router.operator_console_enabled = gate.get("operator_console_enabled", False)
        router.operator_identity = operator
        router.runtime_settings = settings
        router.local_target = "laptop"
        router.capacity_file = (
            Path(config["capacity"]["file"]).expanduser()
            if config.get("capacity", {}).get("file") else None
        )
        router.model_available = lambda entry: _model_available(settings, entry)
        # v0.3 catalogues ([known_miss], [false_positives], [tripwire]): all off unless enabled.
        from .catalogues.gate import configure as configure_catalogues
        configure_catalogues(router, config, protector_factory=lambda: build_protector(vault_config))
        # v0.3 detector canary ([canary], on by default): known-answer checks at start-up (run by `themis serve`),
        # after every model load by the scheduler, and periodically; a failure blocks cloud-bound work.
        from .canary import configure as configure_canary
        configure_canary(router, config)
        return router
    except BaseException:
        if cloud is not None:
            cloud.close()
        if vault is not None:
            vault.close()
        runtime.close()
        raise
