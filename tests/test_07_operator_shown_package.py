"""0.7 security review, finding 4: a decision binds the package the Operator read, not whatever is current.

Approve, "not personal", "replace it" and undo carry the hash of the package on the Operator's screen
(`manifest_hash`, from the review view). A hash that is not the job's current one, or none at all, is refused with 409
PACKAGE_NOT_SHOWN and nothing is recorded; the register compares it again inside the transaction that writes. Invented
data only; these requests are written out in full (no ReadingClient)."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from themis_shield.web.app import create_app

from catalogue_fakes import plain_harness
from router_fakes import harness, request

CLIENT = "SYNTHETIC_LOCAL_GATE_TOKEN_1234567890"
OPERATOR = "SYNTHETIC_LOCAL_OPERATOR_TOKEN_0987654321"
ORIGIN = "http://127.0.0.1:8742"
# The stand-in finders see "Blake Morrison" and miss "Casey Invented".
TEXT = "Blake Morrison ships the widget with Casey Invented on Tuesday."


def _gate(tmp_path):
    h = plain_harness(tmp_path, phrases=("Blake Morrison",))
    h.router.operator_console_enabled, h.router.operator_identity = True, "synthetic-operator"
    return h


def _run(h, exercise):
    app = create_app(h.router, token=CLIENT, operator_token=OPERATOR)

    def client(token):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)), base_url=ORIGIN,
            headers={"Authorization": "Bearer " + token},
        )

    async def wrapped():
        async with client(CLIENT) as requester, client(OPERATOR) as operator:
            await exercise(requester, operator)

    try:
        asyncio.run(wrapped())
    finally:
        h.cloud.close()


async def _send(requester, job=None):
    answer = await requester.post(
        "/v1/chat/completions", json=request(TEXT), headers={"X-Themis-Confirm": job} if job else {})
    return answer.headers["x-themis-job"], answer.headers["x-themis-reason"]


async def _view(operator, job):
    return (await operator.get(f"/api/operator/{job}/review")).json()


def _code(answer):
    return answer.status_code, answer.json()["error"]["code"]


REFUSED = (409, "PACKAGE_NOT_SHOWN")


def _state(h, job):
    row = h.register.get_details(job)
    return row["status"], row["stage1"], row["stage2"], row["package"], row["manifest_hash"], len(h.register.audit_rows(job))


def test_an_approval_from_a_tab_that_shows_an_older_package_is_refused(tmp_path):
    """The reviewer's case (probe p03): tab 1 shows a package without the second name; in tab 2 the package becomes one
    with it. On the base commit tab 1's approvals answered 200 and the name went out in clear."""
    h = _gate(tmp_path)

    async def exercise(requester, operator):
        job, reason = await _send(requester)
        assert reason == "REQUESTER_CONFIRM_REQUIRED"
        first = await _view(operator, job)
        base = f"/api/operator/{job}/points/{first['points'][0]['id']}"
        end = first["text"].index(" on Tuesday")
        assert (await operator.post(f"{base}/replace", json={
            "start": 0, "end": end, "category": "person", "manifest_hash": first["manifest_hash"],
        })).status_code == 200
        await _send(requester, job)
        shown = await _view(operator, job)  # what tab 1 has on screen
        assert "Casey Invented" not in shown["text"]
        assert (await operator.post(f"{base}/undo", json={"manifest_hash": shown["manifest_hash"]})).status_code == 200
        await _send(requester, job)
        current = await _view(operator, job)
        assert "Casey Invented" in current["text"] and current["manifest_hash"] != shown["manifest_hash"]
        assert (await operator.post(
            f"{base}/not-personal", json={"manifest_hash": current["manifest_hash"]})).status_code == 200
        before = _state(h, job)
        for stage in (1, 2):
            stale = await operator.post(f"/api/operator/{job}/approve", json={
                "stage": stage, "reason": "ROUTINE_APPROVED", "manifest_hash": shown["manifest_hash"]})
            assert _code(stale) == REFUSED
            assert "Casey" not in stale.text and shown["manifest_hash"] not in stale.text
        assert _state(h, job) == before
        await _send(requester, job)
        assert h.fake.requests == []
        # Tab 2, which shows the current text, can approve it.
        for stage in (1, 2):
            assert (await operator.post(f"/api/operator/{job}/approve", json={
                "stage": stage, "reason": "ROUTINE_APPROVED", "manifest_hash": current["manifest_hash"],
            })).status_code == 200
        assert (await _send(requester, job))[1] == "APPROVED_TOKENISED" and len(h.fake.requests) == 1

    _run(h, exercise)


@pytest.mark.parametrize("shown", ["absent", None, "", "0" * 64, 7])
def test_every_decision_needs_the_current_package_named(tmp_path, shown):
    """Absent (a page opened before an upgrade), empty, another package's or not a hash at all: the same refusal, and
    nothing is recorded, whichever decision it is."""
    h = _gate(tmp_path)
    named = {} if shown == "absent" else {"manifest_hash": shown}

    async def exercise(requester, operator):
        job, _ = await _send(requester)
        view = await _view(operator, job)
        base = f"/api/operator/{job}/points/{view['points'][0]['id']}"
        span = {"start": 0, "end": view["text"].index(" on Tuesday"), "category": "person"}
        before = _state(h, job)
        mapping = h.router.vault.mapping(h.router._reviews[job].conversation_id)
        assert _code(await operator.post(f"{base}/not-personal", json=named)) == REFUSED
        assert _code(await operator.post(f"{base}/replace", json={**span, **named})) == REFUSED
        assert _state(h, job) == before and (await _view(operator, job))["unresolved"] == 1
        assert h.router.vault.mapping(h.router._reviews[job].conversation_id) == mapping
        good = {"manifest_hash": view["manifest_hash"]}
        assert (await operator.post(f"{base}/not-personal", json=good)).status_code == 200
        assert _code(await operator.post(f"{base}/undo", json=named)) == REFUSED
        assert (await _view(operator, job))["unresolved"] == 0  # still settled
        for stage in (1, 2):
            refused = await operator.post(
                f"/api/operator/{job}/approve", json={"stage": stage, "reason": "ROUTINE_APPROVED", **named})
            assert _code(refused) == REFUSED
        assert _state(h, job) == before

    _run(h, exercise)


@pytest.mark.parametrize("decision", ["approve-1", "approve-2", "not-personal", "replace", "undo"])
def test_the_register_compares_the_package_in_the_transaction_that_records(tmp_path, monkeypatch, decision):
    """The package changes after the first look at it and before the decision is written: the register itself refuses.
    A replacement refused there leaves nothing in the codebook (the next send would need a placeholder nobody set)."""
    h = _gate(tmp_path)

    async def exercise(requester, operator):
        job, _ = await _send(requester)
        view = await _view(operator, job)
        good = {"manifest_hash": view["manifest_hash"]}
        base = f"/api/operator/{job}/points/{view['points'][0]['id']}"
        if decision in {"undo", "approve-1", "approve-2"}:
            assert (await operator.post(f"{base}/not-personal", json=good)).status_code == 200
        conversation = h.router._reviews[job].conversation_id
        mapping = h.router.vault.mapping(conversation)
        name = {"undo": "undo_point"}.get(decision, "approve_stage" if decision.startswith("approve") else "resolve_point")
        real = getattr(h.register, name)

        def meanwhile(*args, **kwargs):
            with h.register._transaction() as db:
                h.register._update(db, job, {"manifest_hash": "c" * 64})
            return real(*args, **kwargs)

        monkeypatch.setattr(h.register, name, meanwhile)
        if decision.startswith("approve"):
            answer = await operator.post(f"/api/operator/{job}/approve", json={
                "stage": int(decision[-1]), "reason": "ROUTINE_APPROVED", **good})
        elif decision == "replace":
            answer = await operator.post(f"{base}/replace", json={
                "start": 0, "end": view["text"].index(" on Tuesday"), "category": "person", **good})
        else:
            answer = await operator.post(f"{base}/{decision}", json=good)
        assert _code(answer) == REFUSED
        row = h.register.get_details(job)
        assert (row["stage1"], row["stage2"], row["status"]) == ("requested", "pending", "Awaiting-Operator")
        assert h.router.vault.mapping(conversation) == mapping
        assert not h.router._operator_tokens.get(job) and not h.router._operator_points.get(job)

    _run(h, exercise)


def test_an_approval_before_there_is_a_finished_text_is_refused(tmp_path):
    """Before the package is built there is nothing on screen to approve (the summary is a stand-in, and its approval
    was thrown away when the real one arrived)."""
    from test_sqlite_register import intake
    from router_fakes import NOW
    h = harness(tmp_path)
    h.router.operator_console_enabled, h.router.operator_identity = True, "synthetic-operator"
    job = h.register.log_job(intake(manifest_hash=None), now=NOW).job_id
    h.register.request_stage1(job, now=NOW)

    async def exercise(requester, operator):
        assert (await _view(operator, job))["manifest_hash"] is None
        refused = await operator.post(
            f"/api/operator/{job}/approve", json={"stage": 1, "reason": "ROUTINE_APPROVED", "manifest_hash": None})
        assert _code(refused) == REFUSED and h.register.get_details(job)["stage1"] == "requested"

    _run(h, exercise)


def test_the_refusal_says_what_to_do():
    from themis_shield.web.reasons import catalogue, next_steps
    assert "Nothing was recorded" in catalogue()["PACKAGE_NOT_SHOWN"]
    assert "read the text as it is now" in next_steps()["PACKAGE_NOT_SHOWN"]
