"""0.7, security review finding 9: originals past the chat vault's four-hour expiry stayed in vault.db for ever after a
restart, and could still be decrypted with the user's key. They are deleted at start and by the hourly cleanup. A
`themis vet` codebook never is. Every value is invented."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from themis_shield.dpapi import NullProtector
from themis_shield.integration import build_router
from themis_shield.vault import InMemoryVault, Vault

from test_cli_and_config import _rehearsal_copy

PERSON, HOOK = "\u27e6P:abcdef\u27e7", "\u27e6P:123456\u27e7"
CHAT = "4" * 64                                    # a chat conversation's identifier is a sha256
SESSION = "claude:hook-session-1"                  # a Claude Code session's


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    from themis_shield.detectors import llm_finder
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    yield
    llm_finder.configure_finder(context=llm_finder.DEFAULT_FINDER_CONTEXT, prompt_version=None, do_not_flag=None)


def _earlier_run(path, *, ago: timedelta, conversations=((CHAT, PERSON), (SESSION, HOOK))):
    """A gate that ran ``ago`` and stopped, so this start is a restart on a clock moved that far."""
    then = datetime.now(timezone.utc) - ago
    with Vault(path, protector=NullProtector(), insecure_test_only=True, clock=lambda: then) as vault:
        for conversation, token in conversations:
            vault.put(conversation, token, "Mara Lindahl")


def _rows(path) -> tuple[int, int]:
    db = sqlite3.connect(path)
    try:
        return tuple(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("conversation_keys", "mappings"))
    finally:
        db.close()


def _close(router):
    router.cloud.close()
    router.vault.close()
    router.runtime.close()


def test_a_restart_deletes_what_expired_while_the_gate_was_off(tmp_path):
    config, path = _rehearsal_copy(tmp_path), tmp_path / "vault.db"
    _earlier_run(path, ago=timedelta(days=60))
    assert _rows(path) == (2, 2)
    _close(build_router(config))
    assert _rows(path) == (0, 0)


def test_a_restart_within_the_expiry_keeps_the_conversation(tmp_path):
    config, path = _rehearsal_copy(tmp_path), tmp_path / "vault.db"
    _earlier_run(path, ago=timedelta(hours=3))
    router = build_router(config)
    try:
        assert _rows(path) == (2, 2)
        assert router.vault.mapping(CHAT) == {PERSON: "Mara Lindahl"}
    finally:
        _close(router)


def test_a_conversation_from_before_the_restart_can_be_continued(tmp_path):
    """The expired rows also blocked their conversation: storing a value for it raised VaultExpired at every send."""
    config, path = _rehearsal_copy(tmp_path), tmp_path / "vault.db"
    _earlier_run(path, ago=timedelta(hours=5))
    router = build_router(config)
    try:
        router.vault.put(CHAT, HOOK, "Ravi Example")
        assert router.vault.mapping(CHAT) == {HOOK: "Ravi Example"}
    finally:
        _close(router)


def test_the_hourly_task_deletes_what_expires_while_the_gate_runs(tmp_path, monkeypatch):
    """Through the app's own cleanup task, with no request arriving: a hook session's originals too."""
    from themis_shield.web import app as web_app
    config, path = _rehearsal_copy(tmp_path), tmp_path / "vault.db"
    router = build_router(config)
    router.vault.put(CHAT, PERSON, "Mara Lindahl")
    router.vault.put(SESSION, HOOK, "Ravi Example")
    now = [datetime.now(timezone.utc)]                # read after both were stored: four ticks later both are due
    router.clock = lambda: now[0]
    real_sleep, hours, seen = asyncio.sleep, [], []

    async def sleep(seconds, *args):
        if seconds != 3600:
            return await real_sleep(seconds, *args)
        seen.append(_rows(path))                      # what is in the file when the task goes back to sleep
        hours.append(seconds)
        if len(hours) > 5:
            await asyncio.Event().wait()
        now[0] += timedelta(seconds=seconds)

    async def run():
        app = web_app.create_app(router, token="synthetic-token")
        async with app.router.lifespan_context(app):
            while len(hours) <= 5:
                await real_sleep(0.01)
            return app.state.cleanup_status

    monkeypatch.setattr(web_app.asyncio, "sleep", sleep)
    try:
        assert asyncio.run(asyncio.wait_for(run(), 60)) == "ok"
        # At start and after 1, 2 and 3 hours both are there; from the fourth hour on neither is.
        assert seen == [(2, 2)] * 4 + [(0, 0)] * 2
    finally:
        _close(router)


def test_a_failed_purge_is_reported_and_abandoned_jobs_are_still_withdrawn(tmp_path, monkeypatch):
    router = build_router(_rehearsal_copy(tmp_path))
    called = []
    monkeypatch.setattr(router, "_register_call", lambda *args, **kwargs: called.append(args[0]) or ())
    monkeypatch.setattr(router.vault, "purge_expired", lambda now: (_ for _ in ()).throw(sqlite3.OperationalError()))
    try:
        with pytest.raises(sqlite3.OperationalError):       # web/app.py shows it as cleanup "unavailable"
            router.cleanup_abandoned()
        assert called == ["withdraw_abandoned"]
    finally:
        _close(router)


# ------------------------------------------------------------------------------------------------------ what is left
def test_nothing_of_a_purged_conversation_is_left_in_the_file(tmp_path):
    """secure_delete zeroes the freed cells and pages, and there is no write-ahead log: neither the identifiers nor the
    encrypted values nor the wrapped keys stay in vault.db, and no journal file is left beside it."""
    config, path = _rehearsal_copy(tmp_path), tmp_path / "vault.db"
    # Enough rows to fill whole pages, so that the purge frees pages and not only cells.
    many = [(f"{index:064x}", f"\u27e6P:{index:06x}\u27e7") for index in range(1, 201)]
    _earlier_run(path, ago=timedelta(days=60), conversations=many)
    db = sqlite3.connect(path)
    traces = [bytes(value) if isinstance(value, (bytes, memoryview)) else value.encode()
              for row in db.execute("SELECT conversation_id, nonce, wrapped_data_key FROM conversation_keys")
              for value in row]
    traces += [bytes(value) for row in db.execute("SELECT nonce, ciphertext FROM mappings") for value in row]
    db.close()
    assert len(traces) == 1000 and all(trace in path.read_bytes() for trace in traces)
    _close(build_router(config))
    raw = path.read_bytes()
    assert [trace for trace in traces if trace in raw] == []
    assert sorted(item.name for item in tmp_path.glob("vault.db*")) == ["vault.db"]


# -------------------------------------------------------------------------------------------------------- codebooks
def test_a_vet_codebook_is_never_purged_even_when_the_gate_opens_its_file(tmp_path):
    """A codebook has its own file and a 25-year expiry. The expiry is not in the file, so a gate whose [vault] path
    names a codebook by mistake would see a release from last month as expired: it must still not delete it."""
    from themis_shield.vetting import _codebook_vault
    config, path = _rehearsal_copy(tmp_path), tmp_path / "vault.db"          # the path [vault] names
    with _codebook_vault(path, {"vault": {"protector": "null", "insecure_test_only": True}}) as codebook:
        codebook.put("vet-0123456789abcdef", PERSON, "Mara Lindahl")
    db = sqlite3.connect(path)
    db.execute("UPDATE conversation_keys SET last_used_utc=?",
               ((datetime.now(timezone.utc) - timedelta(days=60)).isoformat(timespec="microseconds"),))
    db.commit()
    db.close()
    router = build_router(config)
    try:
        router.cleanup_abandoned()
        assert _rows(path) == (1, 1)
    finally:
        _close(router)
    with _codebook_vault(path, {"vault": {"protector": "null", "insecure_test_only": True}}) as codebook:
        assert codebook.mapping("vet-0123456789abcdef") == {PERSON: "Mara Lindahl"}


def test_the_handle_a_release_gets_is_one_the_purge_leaves_alone(tmp_path):
    """The guard rests on the handle's prefix, so it is tied here to the handle `themis vet` really makes."""
    from router_fakes import NOW, harness
    from themis_shield.vetting import ReleaseInfo, vet_release
    codebook = InMemoryVault(clock=lambda: NOW)
    h = harness(tmp_path)
    try:
        record = vet_release(
            h.router, [("contacts.csv", "name,email\nMara Lindahl,mara.lindahl@example.org\n")],
            ReleaseInfo("DA-0042", "synthetic-roster", "R-1", "Coverage", "cloud-deidentified", ()),
            tmp_path / "out", codebook_vault=codebook, now=NOW,
        )
    finally:
        h.cloud.close()
    assert record["part5_codebook"]["entries"] > 0
    assert codebook.purge_expired(NOW + timedelta(days=60)) == ()
    assert codebook.mapping(record["part5_codebook"]["handle"])
