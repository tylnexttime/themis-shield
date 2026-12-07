"""Value-free startup checks for ``themis serve``.

Every refusal carries a fixed reason code and a one-line explanation. Neither
ever contains a configuration value, a path, a passphrase, a token or an
exception message: the codes and texts below are the only things printed. The
exit code stays non-zero.
"""

from __future__ import annotations

import importlib.util
import re
import socket
from pathlib import Path
import tomllib
from typing import Any, Mapping

from .dpapi import ProtectionError

REASONS = {
    "CONFIG_MISSING": (
        "No configuration file at the given path. Copy config/rehearsal.example.toml (or the minimal "
        "config/themis.example.toml) and pass --config <path> or set THEMIS_CONFIG."
    ),
    "CONFIG_UNREADABLE": "The configuration file is not valid TOML.",
    "CONFIG_INCOMPLETE": (
        "The configuration lacks a required setting: [gate] with synthetic_only and requester_identity."
    ),
    "CONFIG_INVALID": (
        "A configuration setting is unknown or has the wrong type; compare it with config/themis.example.toml."
    ),
    "CONFIG_REFERENCE_MISSING": (
        "A profile, catalogue or runtime settings file named in the configuration was not found "
        "(see `themis profiles`)."
    ),
    "SYNTHETIC_ONLY_REQUIRED": (
        "[gate] synthetic_only must be true: this preview runs on synthetic data only."
    ),
    "OPERATOR_IS_REQUESTER": (
        "[gate] operator_identity must differ from requester_identity: nobody approves their own job."
    ),
    "GATE_TOKEN_MISSING": (
        "The local gate token is not provisioned. Run `themis serve --provision-token` once, "
        "or start with `themis serve --open`."
    ),
    "OPERATOR_TOKEN_UNAVAILABLE": (
        "The Operator token (operator-token beside gate-token) is unreadable, malformed or equal to the gate "
        "token. Delete that file to have a new one created at the next start."
    ),
    "OPERATOR_LAUNCH_FAILED": (
        "The running gate did not issue an Operator launcher code: start it with `themis serve` first and "
        "enable the Operator console ([gate] operator_console_enabled)."
    ),
    "PORT_IN_USE": (
        "The port is already in use on 127.0.0.1. Stop the other process or choose another --port "
        "(--open always uses 8742)."
    ),
    "VAULT_PROTECTOR_UNAVAILABLE": (
        "The vault key protector is unavailable: off Windows set [vault] protector = \"passphrase\" "
        "and put a passphrase of at least 12 characters in the environment variable named by passphrase_env."
    ),
    "VAULT_KEY_REJECTED": (
        "The vault key could not be unwrapped: wrong passphrase, another user's vault, or a damaged vault file."
    ),
    "TRACER_MANIFEST_PLACEHOLDER": (
        "[detection] tracer_artefact_manifest_id is empty or still a placeholder (it contains < or >, or an @ "
        "not followed by a full 40-hex commit): set it to "
        "the PII-Tracer revision you downloaded and reviewed, for example perplexity-ai/PII-Tracer@ followed by "
        "the 40-hex commit (README step 2)."
    ),
    "TRACER_EXTRA_MISSING": (
        "PII-Tracer needs the tracer extra (torch, transformers): pip install -e \".[tracer]\"."
    ),
    "TRACER_WEIGHTS_MISSING": (
        "PII-Tracer weights were not found: put them in <app data>/models/pii-tracer or set "
        "[detection] tracer_model_directory."
    ),
    "ENGINE_MISSING": (
        "llama-server was not found for a finder model. The default engine is <app data>/engine/llama-server.exe "
        "(or engine_path in a runtime settings file); an alternative engine named by the catalogue (the detail, "
        "for example engine-b12994/llama-server.exe) is looked up under [runtime] engines_dir, which is the folder "
        "that CONTAINS it (default <app data>/engine)."
    ),
    "MODEL_MISSING": (
        "A finder model file named in the catalogue is missing from the models directory (the detail names it; "
        "every part of a split model must be there). `themis runtime --config <your config> list` shows what "
        "the gate looks for."
    ),
    "CANARY_FAILED": (
        "The detector canary failed: a detector returned less than its known answer on the fixed synthetic "
        "canary documents. Either the detector could not run at all (read the detail: stage-failed:"
        "not-enough-memory is GPU or RAM, see the README's memory requirements; stage-failed:runtime or "
        "target-unavailable is usually the engine: missing DLLs or CUDA runtime, the Visual C++ runtime, a "
        "missing part of a split model), or it ran and answered wrongly (wrong weights, a tokenizer mismatch "
        "or an inference-engine template change). Set [canary] enabled = false only for diagnosis."
    ),
    "STARTUP_FAILED": "Startup failed for another reason; check the configuration and dependencies.",
}

FINDER_ROLES = ("finder-fast", "finder-thorough")


class StartupRefused(Exception):
    """A value-free startup refusal: ``code`` is a key of :data:`REASONS`."""

    def __init__(self, code: str, detail: str | None = None):
        if code not in REASONS:
            raise ValueError("unknown startup reason")
        super().__init__(code)
        self.code = code
        # Only fixed, non-personal detail is allowed (an exception class name,
        # a catalogue model file name, or a canary detector and expectation
        # name), never a value from the configuration.
        self.detail = detail

    def __str__(self) -> str:
        # Value-free by construction; `themis vet` prints str(error), so it gets the explanation too.
        return self.message

    @property
    def message(self) -> str:
        suffix = f" ({self.detail})" if self.detail else ""
        return f"Themis startup refused [{self.code}]: {REASONS[self.code]}{suffix}"


def check_config(path: Path) -> dict:
    """Read the configuration and check the settings every start needs."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise StartupRefused("CONFIG_MISSING")
    try:
        with path.open("rb") as stream:
            config = tomllib.load(stream)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise StartupRefused("CONFIG_UNREADABLE") from None
    except OSError:
        raise StartupRefused("CONFIG_MISSING") from None
    gate = config.get("gate")
    if not isinstance(gate, dict) or "synthetic_only" not in gate or not gate.get("requester_identity"):
        raise StartupRefused("CONFIG_INCOMPLETE")
    if gate.get("synthetic_only") is not True:
        raise StartupRefused("SYNTHETIC_ONLY_REQUIRED")
    if gate.get("operator_identity") == gate["requester_identity"]:
        raise StartupRefused("OPERATOR_IS_REQUESTER")
    check_tracer_manifest(config)
    return config


# The values the shipped example configurations have carried in [detection] tracer_artefact_manifest_id; each
# also contains an angle bracket, so this list only documents them (DD-61).
SHIPPED_MANIFEST_PLACEHOLDERS = frozenset({
    "<your-reviewed-artefact-manifest>",
    "perplexity-ai/PII-Tracer@<commit you reviewed>",
})


def check_tracer_manifest(config: Mapping[str, Any]) -> None:
    """Refuse an empty or placeholder PII-Tracer review id (DD-61).

    The id is recorded with results to say which PII-Tracer revision the operator reviewed (its model code runs
    with ``trust_remote_code``). A missing, empty or whitespace-only value, a value that still holds ``<`` or ``>``
    or their full-width forms (a template left unfilled), a shipped placeholder, or a value with ``@`` that is not
    followed by exactly 40 hexadecimal characters (review 5, R5-15: ``PII-Tracer@`` with nothing after it records
    nothing) is refused with a fixed, value-free code. The check cannot tell whether the commit exists or matches the
    folder: it only stops a value that plainly records nothing. A plain label such as the rehearsal example's
    ``"synthetic-rehearsal"`` is accepted.
    """
    detection = config.get("detection")
    value = detection.get("tracer_artefact_manifest_id", "") if isinstance(detection, Mapping) else ""
    if (
        not isinstance(value, str)
        or not value.strip()
        or any(mark in value for mark in "<>\uff1c\uff1e")
        or value.strip() in SHIPPED_MANIFEST_PLACEHOLDERS
        or ("@" in value and not _REVIEWED_REVISION.fullmatch(value.strip()))
    ):
        raise StartupRefused("TRACER_MANIFEST_PLACEHOLDER")


# A value naming a revision: something, "@", then a full 40-hex commit (R5-15).
_REVIEWED_REVISION = re.compile(r"[^@\s]+@[0-9A-Fa-f]{40}")


def config_notices(config: Mapping[str, Any]) -> list[str]:
    """Value-free start-up warnings that do not refuse the start (FAB-05: the deprecated trip-wire alias)."""
    from .catalogues.gate import TRIPWIRE_ALIAS_NOTICE, TRIPWIRE_ALIAS_TEXT, tripwire_alias_used

    notices = []
    if tripwire_alias_used(config):
        notices.append(f"Themis startup warning [{TRIPWIRE_ALIAS_NOTICE}]: {TRIPWIRE_ALIAS_TEXT}")
    return notices


def check_token(path: Path, reader) -> str:
    try:
        return reader(path)
    except (OSError, ValueError):
        raise StartupRefused("GATE_TOKEN_MISSING") from None


def check_port(port: int) -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", port))
    except OSError:
        raise StartupRefused("PORT_IN_USE") from None
    finally:
        probe.close()


def classify(error: BaseException) -> StartupRefused:
    """Map a build failure to a reason code without reading its message."""
    from .vault import VaultError

    if isinstance(error, StartupRefused):
        return error
    if isinstance(error, ProtectionError):
        # PassphraseMismatch is a ProtectionError raised when a key exists but does not unwrap.
        from .protectors import PassphraseMismatch
        return StartupRefused(
            "VAULT_KEY_REJECTED" if isinstance(error, PassphraseMismatch) else "VAULT_PROTECTOR_UNAVAILABLE"
        )
    if isinstance(error, VaultError):
        return StartupRefused("VAULT_KEY_REJECTED")
    if isinstance(error, FileNotFoundError):
        return StartupRefused("CONFIG_REFERENCE_MISSING")
    if isinstance(error, KeyError):
        return StartupRefused("CONFIG_INCOMPLETE")
    if isinstance(error, (ValueError, TypeError)):
        return StartupRefused("CONFIG_INVALID")
    return StartupRefused("STARTUP_FAILED", type(error).__name__)


def build(config_path: Path, builder):
    """Run the router builder, turning any failure into a value-free refusal."""
    try:
        return builder(config_path)
    except Exception as error:
        raise classify(error) from None


def check_vault(router: Any) -> None:
    """Unwrap the vault's user key once, so a wrong passphrase stops startup."""
    verify = getattr(router.vault, "verify_key", None)
    if verify is None:
        return
    try:
        verify()
    except Exception as error:
        raise classify(error) from None


def _module_present(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def check_models(router: Any, *, module_present=_module_present) -> None:
    """Refuse when the local detection stack cannot run (the gate would block every request)."""
    if not (module_present("torch") and module_present("transformers")):
        raise StartupRefused("TRACER_EXTRA_MISSING")
    tracer = Path(router.targets.tracer_model_directory)
    if not tracer.is_dir() or not any(tracer.iterdir()):
        raise StartupRefused("TRACER_WEIGHTS_MISSING")
    settings = router.runtime_settings
    runtime = router.runtime
    mapping: Mapping[str, str] = getattr(runtime, "role_models", None) or {}
    for role in FINDER_ROLES:
        model_id = mapping.get(role)
        if model_id is None:
            continue
        entry = runtime.catalogue.get(model_id)
        if entry.runtime != "llamacpp":
            continue
        if not Path(settings.engine_for(entry)).is_file():
            raise StartupRefused("ENGINE_MISSING", getattr(entry, "engine_path", None) or "default engine")
        for part in split_model_parts(entry.file):
            if not (Path(settings.models_dir) / part).is_file():
                raise StartupRefused("MODEL_MISSING", Path(part).name)


def split_model_parts(file: str) -> list[str]:
    """Every file of a model: a split GGUF names its first part (-00001-of-00003.gguf); the others must be there too
    (DD-55: a missing second Qwen4 file passed the start and failed at load, reported as a canary failure)."""
    match = re.fullmatch(r"(.*-)(\d{5})-of-(\d{5})(\.gguf)", file)
    if match is None or int(match.group(3)) > 99:
        return [file]
    head, width, total, suffix = match.group(1), len(match.group(2)), int(match.group(3)), match.group(4)
    return [f"{head}{n:0{width}d}-of-{match.group(3)}{suffix}" for n in range(1, total + 1)]


def check_canary(router: Any):
    """Run the detector canary before serving (``[canary] enabled`` and ``at_startup``, both on by default).

    A failure refuses to start, naming the first failing detector and its fixed expectation name. Returns the
    canary result, or None when the canary is off or deferred (it then runs before the first cloud-bound work).
    """
    monitor = getattr(router, "canary", None)
    if monitor is None or not monitor.settings.at_startup:
        return None
    result = monitor.startup()
    if not result.passed:
        first = result.failures[0]
        detail = first.detector + ": " + ", ".join(first.failed)
        if first.error_code:
            detail += f" [{first.error_code}]"
        raise StartupRefused("CANARY_FAILED", detail)
    return result
