"""DEV-DEBT DD-55 to DD-59 (install review 3, 07/12/2026): fixes on candidate/0.6-next, each failing on the code
before. Invented values only; no model is loaded."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from themis_shield import integration, startup
from themis_shield.runtime.settings import RuntimeSettings
from themis_shield.vetting import METHOD_BASELINES, method_baseline


# ------------------------------------------------------------------------------------------------------------- DD-55
def test_dd_55_every_part_of_a_split_model_must_be_there(tmp_path):
    assert startup.split_model_parts("qwen4/Q-00001-of-00002.gguf") == ["qwen4/Q-00001-of-00002.gguf",
                                                                        "qwen4/Q-00002-of-00002.gguf"]
    assert startup.split_model_parts("gemma.gguf") == ["gemma.gguf"]
    models = tmp_path / "models"
    (models / "qwen4").mkdir(parents=True)
    (models / "qwen4" / "Q-00001-of-00002.gguf").write_bytes(b"x")
    engine = tmp_path / "engine.exe"
    engine.write_bytes(b"x")
    tracer = tmp_path / "tracer"
    tracer.mkdir()
    (tracer / "config.json").write_text("{}", encoding="utf-8")
    entry = SimpleNamespace(runtime="llamacpp", file="qwen4/Q-00001-of-00002.gguf", engine_path=None)
    settings = SimpleNamespace(models_dir=models, engine_for=lambda e: engine)
    runtime = SimpleNamespace(role_models={"finder-fast": "q"}, catalogue=SimpleNamespace(get=lambda _id: entry))
    router = SimpleNamespace(targets=SimpleNamespace(tracer_model_directory=tracer), runtime_settings=settings,
                             runtime=runtime)
    with pytest.raises(startup.StartupRefused) as refused:
        startup.check_models(router, module_present=lambda name: True)
    assert refused.value.code == "MODEL_MISSING" and refused.value.detail == "Q-00002-of-00002.gguf"
    (models / "qwen4" / "Q-00002-of-00002.gguf").write_bytes(b"x")
    startup.check_models(router, module_present=lambda name: True)


def test_dd_55_the_canary_text_points_at_a_detector_that_could_not_run():
    text = startup.REASONS["CANARY_FAILED"]
    assert "not-enough-memory" in text and "CUDA runtime" in text
    assert "CONTAINS" in startup.REASONS["ENGINE_MISSING"]


# ------------------------------------------------------------------------------------------------------------- DD-56
@pytest.mark.parametrize("key", ["models_dir", "engine_path", "catalog"])
def test_dd_56_an_unknown_runtime_key_is_refused(key):
    with pytest.raises(ValueError, match="unknown \[runtime\] settings"):
        integration.runtime_settings({"runtime": {key: "D:/somewhere"}})
    integration.runtime_settings({"runtime": {"catalogue": "", "engines_dir": "", "settings_file": ""}})


# ------------------------------------------------------------------------------------------------------------- DD-57
def test_dd_57_themis_runtime_reads_the_gate_configuration(tmp_path):
    from themis_shield.runtime.__main__ import settings_from_args
    config = tmp_path / "local.toml"
    config.write_text('[runtime]\ncatalogue = "qwen4-pair"\nengines_dir = "D:/llama"\n', encoding="utf-8")
    args = SimpleNamespace(config=config, settings=None, catalogue=None)
    settings = settings_from_args(args)
    assert Path(settings.catalogue_file).name == "qwen4-pair.json"
    assert Path(settings.engines_dir) == Path("D:/llama")
    with pytest.raises(ValueError):
        settings_from_args(SimpleNamespace(config=config, settings=None, catalogue=tmp_path / "x.json"))


# ------------------------------------------------------------------------------------------------------------- DD-58
def test_dd_58_later_versions_quote_their_own_frozen_result_and_name_the_finders():
    assert {"0.4.0", "0.5.0"} <= set(METHOD_BASELINES)
    base = method_baseline("0.5.1")
    assert base["evaluated_version"] == "0.5.0" and base["split"] == "H" and "notes" not in base
    assert method_baseline("0.4.2")["split"] == "G"
    typed = method_baseline("0.5.1", typed_enabled=True)
    assert typed["notes"] and "typed tier off only" in typed["notes"][0]
    qwen = method_baseline("0.5.1", finder={"catalogue": "qwen4-pair", "prompt": "v3"})
    assert any("no frozen evaluation covers this finder configuration" in note for note in qwen["notes"])
    assert "notes" not in method_baseline("0.5.1", finder={"catalogue": "built-in", "prompt": "v2"})


# ------------------------------------------------------------------------------------------------------------- DD-59
def test_dd_59_the_web_app_judges_a_model_by_its_own_engine(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "q.gguf").write_bytes(b"x")
    engines = tmp_path / "engines"
    (engines / "engine-b12994").mkdir(parents=True)
    alternative = SimpleNamespace(runtime="llamacpp", file="q.gguf", engine_path="engine-b12994/llama-server.exe")
    settings = RuntimeSettings(engine_path=tmp_path / "default" / "llama-server.exe", models_dir=models,
                               engines_dir=engines)
    assert integration._model_available(settings, alternative) is False        # b12994 missing
    (engines / "engine-b12994" / "llama-server.exe").write_bytes(b"x")
    assert integration._model_available(settings, alternative) is True         # default engine absent: fine
    outside = SimpleNamespace(runtime="llamacpp", file="q.gguf", engine_path="../elsewhere/llama-server.exe")
    assert integration._model_available(settings, outside) is False


# ------------------------------------------------------------------------------------- DD-60 (one version everywhere)
def test_dd_60_the_package_version_agrees_with_pyproject():
    import tomllib
    from themis_shield import __version__
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert project == __version__


def test_dd_60_the_readme_status_line_and_security_policy_name_the_package_version():
    from themis_shield import __version__
    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert f"**Status: {__version__} (" in readme
    assert f"`themis --version` prints **{__version__}**" in readme
    assert f"git clone --branch v{__version__} " in readme
    assert f"themis-shield {__version__}" in (root / "SECURITY.md").read_text(encoding="utf-8")
