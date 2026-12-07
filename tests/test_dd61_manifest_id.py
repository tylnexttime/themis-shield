"""DD-61: an empty or placeholder `[detection] tracer_artefact_manifest_id` is refused at start, value-free."""

from __future__ import annotations

from pathlib import Path

import pytest

from themis_shield import startup, vetting
from themis_shield.integration import build_router
from themis_shield.startup import StartupRefused
from themis_shield.web.__main__ import main as serve

ROOT = Path(__file__).resolve().parents[1]
MINIMAL = ROOT / "config" / "themis.example.toml"
REHEARSAL = ROOT / "config" / "rehearsal.example.toml"
SHIPPED_LINE = 'tracer_artefact_manifest_id = "perplexity-ai/PII-Tracer@<commit you reviewed>"'
REAL_ID = "perplexity-ai/PII-Tracer@" + "0123456789abcdef" * 2 + "01234567"   # 40 hex
SETTING = "[detection] tracer_artefact_manifest_id"
CODE = "TRACER_MANIFEST_PLACEHOLDER"


def _minimal_copy(tmp_path, value: str | None = None) -> Path:
    """The shipped minimal example; with ``value`` its manifest line is set to that TOML string."""
    text = MINIMAL.read_text(encoding="utf-8")
    assert text.count(SHIPPED_LINE) == 1
    if value is not None:
        text = text.replace(SHIPPED_LINE, f"tracer_artefact_manifest_id = {value}")
    path = tmp_path / "local.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _refused(call) -> StartupRefused:
    with pytest.raises(StartupRefused) as caught:
        call()
    assert caught.value.code == CODE
    assert SETTING in caught.value.message and caught.value.detail is None
    return caught.value


@pytest.mark.parametrize("value", [
    None,                                          # the shipped minimal example, untouched
    '"<your-reviewed-artefact-manifest>"',         # the placeholder shipped before DD-61
    '""',                                          # empty
    '"   \\t "',                                   # whitespace only
    '"perplexity-ai/PII-Tracer@<40-hex commit>"',  # the README's template, copied as is
    '"perplexity-ai/PII-Tracer@abc>"',             # a stray angle bracket
])
def test_placeholder_empty_blank_and_bracketed_values_are_refused(tmp_path, value):
    path = _minimal_copy(tmp_path, value)
    refusal = _refused(lambda: startup.check_config(path))
    if value not in (None, '""'):
        assert value.strip('"') not in refusal.message   # value-free


def test_a_missing_setting_is_refused_like_an_empty_one(tmp_path):
    text = MINIMAL.read_text(encoding="utf-8").replace(SHIPPED_LINE + "\n", "")
    path = tmp_path / "local.toml"
    path.write_text(text, encoding="utf-8")
    _refused(lambda: startup.check_config(path))
    _refused(lambda: startup.check_tracer_manifest({"gate": {}}))
    _refused(lambda: startup.check_tracer_manifest({"detection": {"tracer_artefact_manifest_id": 7}}))


def test_a_reviewed_revision_is_accepted_after_the_one_documented_step(tmp_path):
    config = startup.check_config(_minimal_copy(tmp_path, f'"{REAL_ID}"'))
    assert config["detection"]["tracer_artefact_manifest_id"] == REAL_ID


def test_the_rehearsal_example_still_passes_the_start_up_config_check():
    config = startup.check_config(REHEARSAL)
    assert config["detection"]["tracer_artefact_manifest_id"] == "synthetic-rehearsal"


def test_serve_refuses_with_the_code_and_the_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    with pytest.raises(SystemExit) as caught:
        serve(["--config", str(_minimal_copy(tmp_path))])
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert f"[{CODE}]" in err and SETTING in err and "GATE_TOKEN_MISSING" not in err


def test_vet_refuses_with_the_code_and_the_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "note.txt").write_text("A synthetic note with nothing in it.", encoding="utf-8")
    argv = [str(folder), "--out", str(tmp_path / "out"), "--codebook", str(tmp_path / "codebook.db"),
            "--asset", "DA-0042", "--object", "synthetic", "--release", "R-1", "--purpose", "Coverage",
            "--route", "cloud-deidentified", "--config", str(_minimal_copy(tmp_path))]
    assert vetting.main(argv) == 2
    err = capsys.readouterr().err
    assert f"[{CODE}]" in err and SETTING in err
    assert not (tmp_path / "out").exists() and not (tmp_path / "codebook.db").exists()


def test_build_router_refuses_before_opening_anything(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    _refused(lambda: build_router(_minimal_copy(tmp_path, '""')))
    assert not (tmp_path / "local").exists()
