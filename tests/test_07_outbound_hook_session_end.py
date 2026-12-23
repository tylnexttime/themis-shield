"""When a hook session stops, its originals are deleted from the vault: nothing else deletes them. Invented values."""

import pytest

from themis_shield.dpapi import NullProtector
from themis_shield.hooks.service import HookPolicy, HookService
from themis_shield.vault import Vault

from router_fakes import NOW, harness

pytestmark = pytest.mark.usefixtures("au_pspf_markings")

SESSION = "synthetic-end"
PROMPT = "Mara Lindahl asks a synthetic question."


@pytest.fixture
def gate(tmp_path):
    h = harness(tmp_path)
    h.router.vault = Vault(
        tmp_path / "vault.db", protector=NullProtector(), clock=lambda: NOW, insecure_test_only=True,
    )
    h.service = HookService(h.router, HookPolicy(
        cloud_authorised=True, drafts_dir=(tmp_path / "drafts").resolve(),
    ))
    h.rows = lambda: tuple(
        h.router.vault._db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("mappings", "conversation_keys")
    )
    yield h
    h.router.vault.close()
    h.cloud.close()


def test_stop_deletes_the_values_and_the_key_of_the_session(gate):
    assert gate.service.prompt(SESSION, PROMPT)["decision"] == "block"
    assert gate.rows() == (1, 1)
    assert gate.service.stop(SESSION) == {}
    assert gate.rows() == (0, 0)
    assert gate.service.stop(SESSION) == {}


def test_stop_leaves_another_session_alone(gate):
    gate.service.prompt(SESSION, PROMPT)
    gate.service.prompt("synthetic-other", "Ravi Example asks a synthetic question.")
    gate.service.stop(SESSION)
    assert gate.router.vault.mapping(gate.service.key(SESSION)) == {}
    assert list(gate.router.vault.mapping(gate.service.key("synthetic-other")).values()) == ["Ravi Example"]


def test_stop_deletes_what_an_earlier_run_of_the_gate_left(gate):
    gate.service.prompt(SESSION, PROMPT)
    restarted = HookService(gate.router, gate.service.policy)  # the sessions of the run before are not in memory
    assert restarted.stop(SESSION) == {}
    assert gate.rows() == (0, 0)


def test_the_values_go_even_when_closing_a_job_fails_and_stop_can_be_repeated(gate, monkeypatch):
    gate.service.prompt(SESSION, PROMPT)
    gate.service.prompt(SESSION, "What is a retention schedule?")  # a held job to withdraw
    working = gate.router._register_call

    def failing(name, *args, **kwargs):
        if name == "withdraw":
            raise RuntimeError("SYNTHETIC_PRIVATE_ERROR")
        return working(name, *args, **kwargs)

    monkeypatch.setattr(gate.router, "_register_call", failing)
    with pytest.raises(RuntimeError):
        gate.service.stop(SESSION)
    assert gate.rows() == (0, 0)
    monkeypatch.setattr(gate.router, "_register_call", working)
    assert gate.service.stop(SESSION) == {}
    assert {job.status.value for job in gate.register.jobs.values()} == {"Withdrawn"}


def test_a_message_shown_after_stop_keeps_its_placeholders(gate):
    gate.service.prompt(SESSION, PROMPT)
    token, = gate.router.vault.mapping(gate.service.key(SESSION))
    assert gate.service.display(SESSION, "Hello " + token) == {"displayContent": "Hello Mara Lindahl"}
    gate.service.stop(SESSION)
    assert gate.service.display(SESSION, "Hello " + token) == {"displayContent": "Hello " + token}
