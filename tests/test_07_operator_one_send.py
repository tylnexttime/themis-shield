"""0.7 security review, finding 10: one approval is one send, and an unused approval can be taken back.

The approval is used up, and that is committed, before the first byte leaves. Whatever becomes of the send (a client
that stops reading, a connection that fails, a register that is busy when the job should close) the same approval never
authorises another, the job ends closed, and the next request says what to do. Invented data only."""

from __future__ import annotations

import asyncio
import json
import threading
import time

import httpx
import pytest

from themis_shield.register.client import JobStatus as S
from themis_shield.register import models
from themis_shield.web.app import create_app

from catalogue_fakes import TripwireCloud, with_cloud
from router_fakes import NOW, MemoryRegister, harness, request

CLIENT = "SYNTHETIC_LOCAL_GATE_TOKEN_1234567890"
OPERATOR = "SYNTHETIC_LOCAL_OPERATOR_TOKEN_0987654321"
ORIGIN = "http://127.0.0.1:8742"


def _gate(tmp_path):
    h = harness(tmp_path)
    h.router.operator_console_enabled, h.router.operator_identity = True, "synthetic-operator"
    return h


def _approved(h, body):
    job = h.router.handle(body).job_id
    h.register.approve(job)
    return job


def _app(h):
    return create_app(h.router, token=CLIENT, operator_token=OPERATOR)


def _uses(h, job):
    with h.register._transaction() as db:
        return db.execute("SELECT COUNT(*) FROM approval_uses WHERE job_id=?", (job,)).fetchone()[0]


@pytest.mark.parametrize("pieces", [0, 1, 2])
def test_a_client_that_stops_reading_ends_the_job_and_never_gets_a_second_send(tmp_path, pieces):
    """The reviewer's case (probe p04), with 0 pieces for a client gone before the answer began."""
    h = _gate(tmp_path)
    try:
        body = request(stream=True)
        job = _approved(h, body)
        response = h.router.handle(body)
        assert response.reason == "APPROVED_TOKENISED"
        events = response.sse()
        for _ in range(pieces):
            next(events)
        events.close()
        response.close()
        row = h.register.get_details(job)
        assert (row["status"], row["completion_outcome_code"]) == ("Completed", "STOPPED")
        assert h.register.audit_rows(job)[-1]["reason_code"] == "SEND_STOPPED"
        # The same request again is new work (round 2, R3): one new job, waiting for an approval of its own.
        again = [h.router.handle(body) for _ in range(3)]
        assert {(item.route, item.reason) for item in again} == {("held", "OPERATOR_APPROVAL_REQUIRED")}
        (fresh,) = {item.job_id for item in again}
        assert fresh != job and len(h.fake.requests) == 1 and _uses(h, job) == 1 and _uses(h, fresh) == 0
        # And approving that one sends it, once.
        h.register.approve(fresh)
        assert "Mara Lindahl" in "".join(h.router.handle(body).sse()) and len(h.fake.requests) == 2
        assert h.router.handle(body).reason == "JOB_ALREADY_COMPLETED" and len(h.fake.requests) == 2
    finally:
        h.cloud.close()


def test_a_whole_answer_still_completes_the_job_as_before(tmp_path):
    h = _gate(tmp_path)
    try:
        body = request(stream=True)
        job = _approved(h, body)
        assert "Mara Lindahl" in "".join(h.router.handle(body).sse())
        assert h.register.get_details(job)["completion_outcome_code"] == "FINISHED"
        assert h.router.handle(body).reason == "JOB_ALREADY_COMPLETED"
    finally:
        h.cloud.close()


def _asgi(app, path, body, *, leave_after):
    """One POST through the app whose client goes away once ``leave_after`` messages of the answer were sent to it: the
    server then sees http.disconnect, as with a browser tab that is closed. Returns what was sent before."""
    sent, gone = [], asyncio.Event()
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "headers": [(b"host", b"127.0.0.1:8742"), (b"authorization", b"Bearer " + CLIENT.encode()),
                    (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 12345), "server": ("127.0.0.1", 8742),
    }
    messages = [{"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}]

    async def receive():
        if messages:
            return messages.pop()
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        # As uvicorn does: once the client is gone, what the app still sends is dropped without an error.
        if not gone.is_set():
            sent.append(message)
        if len(sent) >= leave_after:
            gone.set()

    return app(scope, receive, send), sent


class SlowCloud(TripwireCloud):
    """An answer of 200 pieces, one every 20 ms: 4 s, unless somebody stops reading."""

    def __init__(self):
        super().__init__()
        self.pieces = 0

    def __call__(self, http_request):
        self.requests.append(1)

        def pieces():
            for _ in range(200):
                time.sleep(.02)
                self.pieces += 1
                yield b'data: {"choices": [{"index": 0, "delta": {"content": "word "}, "finish_reason": null}]}\n\n'
            yield b'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n'

        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=pieces())


@pytest.mark.parametrize("leave_after", [1, 2, 3])
def test_a_browser_tab_closed_during_the_answer_ends_the_job_at_once(tmp_path, leave_after):
    h = _gate(tmp_path)
    with_cloud(h, tmp_path, SlowCloud())
    try:
        body = request(stream=True)
        job = _approved(h, body)

        async def exercise():
            call, sent = _asgi(_app(h), "/v1/chat/completions", body, leave_after=leave_after)
            try:
                await asyncio.wait_for(call, 20)
            except TimeoutError:
                pytest.fail("the server kept working for a client that went away")
            assert len(sent) == leave_after

        asyncio.run(exercise())
        assert h.fake.pieces < 100  # it stopped, it did not read the answer to its end
        row = h.register.get_details(job)
        assert (row["status"], row["completion_outcome_code"]) == ("Completed", "STOPPED")
        # The conversation is free: the next request answers at once instead of waiting for a lock nobody releases.
        assert not any(state.lock.locked() for state in h.router._conversations.values())
        assert h.router.handle(body).reason == "OPERATOR_APPROVAL_REQUIRED" and len(h.fake.requests) == 1
    finally:
        h.cloud.close()


def test_the_approval_is_used_up_before_the_first_byte_leaves(tmp_path):
    """Seen from another connection to the register at the moment the request reaches the cloud service."""
    h = _gate(tmp_path)
    seen = {}

    class Watching(TripwireCloud):
        def __call__(self, http_request):
            other = MemoryRegister(tmp_path / "register.db")
            seen["used"] = other.approval_used(seen["job"])
            seen["current"] = other.current_approval(seen["job"], NOW)
            with pytest.raises(models.ApprovalUsed):
                other.withdraw_approval(seen["job"], approver_identity="synthetic-operator", now=NOW)
            with pytest.raises(models.ApprovalUsed):
                with other.release_guard(seen["job"], other.get_details(seen["job"])["manifest_hash"], now=NOW):
                    pytest.fail("a second send was authorised")
            return super().__call__(http_request)

    with_cloud(h, tmp_path, Watching())
    try:
        body = request()
        seen["job"] = _approved(h, body)
        assert h.register.approval_used(seen["job"]) is False
        assert h.router.handle(body).reason == "APPROVED_TOKENISED"
        assert seen["used"] is True and seen["current"] is None
    finally:
        h.cloud.close()


@pytest.mark.parametrize("failure, code", [
    (httpx.ConnectError("synthetic refusal"), "CLOUD_TRANSPORT"),  # nothing reached the service
    (httpx.ReadTimeout("synthetic timeout"), "CLOUD_TRANSPORT"),   # it may have
    (None, "CLOUD_HTTP"),                                           # it did, and answered with an error
])
def test_a_send_that_fails_uses_the_approval_and_the_retry_says_what_to_do(tmp_path, failure, code):
    from themis_shield.web.reasons import next_steps
    h = _gate(tmp_path)

    class Failing(TripwireCloud):
        def __call__(self, http_request):
            self.requests.append(1)
            if failure is not None:
                raise failure
            return httpx.Response(500, text="synthetic")

    with_cloud(h, tmp_path, Failing())
    try:
        body = request()
        job = _approved(h, body)
        first = h.router.handle(body)
        assert (first.route, first.reason) == ("blocked", code)
        assert h.register.get_job(job).status == S.REFUSED and _uses(h, job) == 1
        # The retry sends nothing: it is a new job that waits for its own approval, in this conversation or another.
        assert "again" in next_steps()[code] and "approval" in next_steps()[code]
        retry = h.router.handle(body)
        assert (retry.reason, retry.job_id != job) == ("OPERATOR_APPROVAL_REQUIRED", True)
        fresh = h.router.handle(body, {"X-Themis-Conversation": "another"})
        assert fresh.reason == "OPERATOR_APPROVAL_REQUIRED" and fresh.job_id not in (job, retry.job_id)
        assert len(h.fake.requests) == 1 and h.register.get_job(job).status == S.REFUSED
    finally:
        h.cloud.close()


@pytest.mark.parametrize("closed", [True, False])
def test_identical_requests_at_the_same_moment_make_one_new_job_and_no_send(tmp_path, monkeypatch, closed):
    """Round 2, R3: they wait behind a stream that is then cut. ``closed`` False: the old job could not even be closed
    at the cut (the register was busy), so the first of them does it."""
    h = _gate(tmp_path)
    try:
        body = request(stream=True)
        job = _approved(h, body)
        response = h.router.handle(body)
        events = response.sse()
        next(events)
        answers = []
        waiting = [threading.Thread(target=lambda: answers.append(h.router.handle(body))) for _ in range(5)]
        for thread in waiting:
            thread.start()
        time.sleep(.2)
        assert answers == []  # behind the conversation's lock
        real, calls = h.register.complete, []

        def busy_once(*args, **kwargs):
            calls.append(1)
            if not closed and len(calls) == 1:
                raise RuntimeError("busy")
            return real(*args, **kwargs)

        monkeypatch.setattr(h.register, "complete", busy_once)
        events.close()
        for thread in waiting:
            thread.join(20)
        assert {(item.route, item.reason) for item in answers} == {("held", "OPERATOR_APPROVAL_REQUIRED")}
        assert len({item.job_id for item in answers}) == 1 and job not in {item.job_id for item in answers}
        assert h.register.get_job(job).status == S.COMPLETED and len(h.register.jobs) == 2
        assert len(h.fake.requests) == 1
    finally:
        h.cloud.close()


def test_a_refused_or_withdrawn_job_is_not_forgotten(tmp_path):
    """Only a send that used the approval makes the same request new work: a refusal still answers it."""
    h = _gate(tmp_path)
    try:
        for text, end in (("one", lambda job: h.register.refuse(job, "operator", "REFUSED", NOW, approver_identity="synthetic-operator")),
                          ("two", lambda job: h.register.withdraw_approval(job, approver_identity="synthetic-operator", now=NOW))):
            body = request(f"What is synthetic widget {text}?")
            job = h.router.handle(body).job_id
            if text == "two":
                h.register.approve(job)
            end(job)
            again = h.router.handle(body)
            assert (again.reason, again.job_id) == ("APPROVAL_NOT_ACTIVE", job)
        assert h.fake.requests == []
    finally:
        h.cloud.close()


def test_a_job_that_cannot_be_closed_stays_unsent_and_is_closed_later(tmp_path, monkeypatch):
    h = _gate(tmp_path)
    try:
        body = request(stream=True)
        job = _approved(h, body)
        events = h.router.handle(body).sse()
        next(events)
        with monkeypatch.context() as patch:
            patch.setattr(h.register, "complete", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("busy")))
            events.close()
            assert h.register.get_job(job).status == S.APPROVED and h.register.current_approval(job, NOW) is None
            blocked = h.router.handle(body)
            assert (blocked.route, blocked.reason, blocked.job_id) == ("blocked", "APPROVAL_USED", job)
        fresh = h.router.handle(body)
        assert fresh.reason == "OPERATOR_APPROVAL_REQUIRED" and fresh.job_id != job
        assert h.register.get_job(job).status == S.COMPLETED and len(h.fake.requests) == 1
    finally:
        h.cloud.close()


def _run(h, exercise):
    app = _app(h)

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


def test_an_operator_withdraws_an_approval_that_was_not_used(tmp_path):
    h = _gate(tmp_path)

    async def exercise(requester, operator):
        body = request()
        job = _approved(h, body)
        path = f"/api/operator/{job}/withdraw-approval"
        assert (await requester.post(path, json={})).status_code == 403  # not the requester's credential
        assert (await operator.post(path, json={"reason": "x"})).status_code == 400
        assert h.register.get_job(job).status == S.APPROVED
        answer = await operator.post(path, json={})
        assert answer.status_code == 200 and answer.json()["status"] == "Refused"
        last = h.register.audit_rows(job)[-1]
        assert (last["reason_code"], last["actor_role"]) == ("APPROVAL_WITHDRAWN", "operator")
        sent = await requester.post("/v1/chat/completions", json=body)
        assert sent.headers["x-themis-reason"] == "APPROVAL_NOT_ACTIVE" and h.fake.requests == []
        assert (await operator.post(path, json={})).status_code == 403  # nothing left to withdraw

    _run(h, exercise)


def test_a_used_approval_is_not_withdrawn_and_a_waiting_job_has_none(tmp_path, monkeypatch):
    h = _gate(tmp_path)

    async def exercise(requester, operator):
        waiting = h.router.handle(request("What is a synthetic widget?")).job_id
        assert (await operator.post(f"/api/operator/{waiting}/withdraw-approval", json={})).status_code == 403
        assert h.register.get_job(waiting).status == S.AWAITING_OPERATOR
        body = request(stream=True)
        job = _approved(h, body)
        events = h.router.handle(body).sse()
        next(events)  # the answer is on its way: the job is still Approved, its approval used
        late = await operator.post(f"/api/operator/{job}/withdraw-approval", json={})
        assert (late.status_code, late.json()["error"]["code"]) == (409, "APPROVAL_USED")
        assert "Mara Lindahl" in "".join(events) and h.register.get_job(job).status == S.COMPLETED

    _run(h, exercise)


def test_a_withdrawal_and_a_send_at_the_same_moment_leave_exactly_one(tmp_path):
    for number in range(6):
        (tmp_path / str(number)).mkdir()
        h = _gate(tmp_path / str(number))
        try:
            body = request()
            job, out = _approved(h, body), {}

            def withdraw():
                try:
                    h.register.withdraw_approval(job, approver_identity="synthetic-operator", now=NOW)
                    out["withdrawn"] = True
                except PermissionError:
                    out["withdrawn"] = False

            threads = [threading.Thread(target=withdraw),
                       threading.Thread(target=lambda: out.update(sent=h.router.handle(body).route == "cloud-tokenised"))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            assert out["withdrawn"] != out["sent"] and len(h.fake.requests) == int(out["sent"])
        finally:
            h.cloud.close()


def test_the_record_of_a_use_is_append_only(tmp_path):
    import sqlite3
    h = _gate(tmp_path)
    try:
        body = request()
        _approved(h, body)
        h.router.handle(body)
        for change in ("DELETE FROM approval_uses", "UPDATE approval_uses SET occurred_utc='x'"):
            with pytest.raises(sqlite3.DatabaseError):
                with h.register._transaction() as db:
                    db.execute(change)
    finally:
        h.cloud.close()


def test_a_released_prompt_of_the_coding_assistant_keeps_its_approval_for_the_session(tmp_path):
    """The hooks do not send through the gate: every tool call of the session asks for the approval of its prompt
    again, so using it once must not end it. Withdrawing it does."""
    from themis_shield.hooks.service import HookPolicy, HookService
    h = _gate(tmp_path)
    try:
        service = HookService(h.router, HookPolicy(cloud_authorised=True, roots=(tmp_path,), drafts_dir=tmp_path))
        held = service.prompt("synthetic-session", "What is a synthetic retention schedule?")
        job = held["reason"].split("approval ")[1].split(";")[0]
        h.register.approve(job)
        assert service.prompt("synthetic-session", "What is a synthetic retention schedule?") == {}
        assert _uses(h, job) == 1 and h.register.approval_used(job) is False
        assert h.register.current_approval(job, NOW) is not None
        h.register.withdraw_approval(job, approver_identity="synthetic-operator", now=NOW)
        assert h.register.current_approval(job, NOW) is None
    finally:
        h.cloud.close()
