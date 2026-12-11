"""0.6.1: `themis serve` hands GET /api/status the configuration in force (DD-78 closed at integration).

The record is captured just before the gate is built and confirmed just after: a file edited while the gate was being
built gives no record at all (the page then says the configuration is not available), never the edited file."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import themis_shield.web.__main__ as serve_module

GATE = (
    '[gate]\nsynthetic_only = true\nrequester_identity = "synthetic-requester-01"\n'
    'operator_identity = "synthetic-operator-01"\n'
    # DD-61: every start needs a reviewed revision label (40 hex after the @).
    '[detection]\ntracer_artefact_manifest_id = "example/tracer@' + "0123456789abcdef" * 2 + '01234567"\n'
)


def _serve(tmp_path, monkeypatch, *, during_build=None, extra=""):
    path = tmp_path / "gate.toml"
    path.write_text(GATE + extra, encoding="utf-8")
    seen = {}

    def build(config, builder):
        if during_build is not None:
            during_build(path)
        closing = SimpleNamespace(close=lambda: None)
        return SimpleNamespace(cloud=closing, vault=closing, runtime=closing)

    def create_app(router, **arguments):
        seen.update(arguments)
        raise SystemExit(0)                      # stop before any server starts

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(serve_module.startup, "check_token", lambda *a, **k: "t" * 43)
    monkeypatch.setattr(serve_module, "provision_operator_token", lambda token: "o" * 43)
    monkeypatch.setattr(serve_module.startup, "check_port", lambda port: None)
    monkeypatch.setattr(serve_module.startup, "build", build)
    monkeypatch.setattr(serve_module.startup, "check_vault", lambda router: None)
    monkeypatch.setattr(serve_module, "create_app", create_app)
    with pytest.raises(SystemExit):
        serve_module.main(["--config", str(path), "--skip-model-check"])
    return path, seen


def test_serve_gives_the_app_the_configuration_it_loaded(tmp_path, monkeypatch):
    path, seen = _serve(tmp_path, monkeypatch, extra="[tripwire]\nenabled = true\n")
    facts = seen["config_facts"]
    assert facts is not None
    assert facts.path.endswith("gate.toml") and len(facts.sha256) == 64
    assert facts.synthetic_only is True
    assert facts.tables["gate"]["requester_identity"] == "synthetic-requester-01"
    assert list(facts.notices) == ["TRIPWIRE_ENABLED_ALIAS"]


def test_a_file_edited_while_the_gate_was_built_gives_no_record(tmp_path, monkeypatch):
    def edit(path):
        path.write_text(GATE + '[cloud]\nmodel = "changed-after-capture"\n', encoding="utf-8")

    _, seen = _serve(tmp_path, monkeypatch, during_build=edit)
    assert "config_facts" in seen and seen["config_facts"] is None
