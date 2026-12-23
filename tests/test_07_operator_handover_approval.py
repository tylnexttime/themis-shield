"""0.7 security review, finding 8: the handover zip leaves only on a current approval for exactly its package.

On the base commit only the page checked: with the client credential the zip downloaded for a job nobody approved and
for one the Operator refused. Now the server asks the register in build and again in download, before and after the
slow re-check. Invented data only."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import io
import zipfile

import httpx
import pytest

from themis_shield.web.app import create_app

from router_fakes import NOW, harness, request

CLIENT = "SYNTHETIC_LOCAL_GATE_TOKEN_1234567890"
REFUSED = (409, "HANDOVER_NOT_APPROVED")


def _run(h, exercise):
    app = create_app(h.router, token=CLIENT)

    async def wrapped():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)), base_url="http://127.0.0.1:8742",
            headers={"Authorization": "Bearer " + CLIENT},
        ) as client:
            await exercise(client)

    try:
        asyncio.run(wrapped())
    finally:
        h.cloud.close()


def _code(answer):
    return answer.status_code, answer.json()["error"]["code"]


async def _build(client, job):
    return await client.post("/api/handover", json={"job_id": job})


async def _download(client, job):
    return await client.get(f"/api/handover/{job}/download")


def _refuse(h, job):
    h.register.refuse(job, "operator", "REFUSED", NOW, approver_identity="synthetic-operator")


def test_no_package_is_built_for_a_job_that_waits_or_was_refused(tmp_path):
    """The reviewer's two cases (probe p05)."""
    h = harness(tmp_path)

    async def exercise(client):
        for text, end in (("one", None), ("two", _refuse)):
            job = h.router.handle(request(f"Mara Lindahl asks about case {text}.")).job_id
            if end:
                end(h, job)
            assert _code(await _build(client, job)) == REFUSED
            assert (await _download(client, job)).status_code == 404  # nothing was built, so nothing is there
            assert (await client.get(f"/api/handover/{job}/peer-view")).status_code == 404

    _run(h, exercise)


@pytest.mark.parametrize("ending", ["withdrawn", "lapsed", "sent", "another-package"])
def test_a_built_package_stays_here_once_its_approval_ends(tmp_path, ending):
    h = harness(tmp_path)

    async def exercise(client):
        body = request("Mara Lindahl asks a synthetic question.")
        job = h.router.handle(body).job_id
        h.register.approve(job)
        assert (await _build(client, job)).status_code == 200
        good = await _download(client, job)
        assert good.status_code == 200
        assert b"Mara Lindahl" not in zipfile.ZipFile(io.BytesIO(good.content)).read("inputs/clean.json")
        if ending == "withdrawn":
            h.register.withdraw(job, requester_identity="synthetic-requester", now=NOW)
        elif ending == "lapsed":
            h.router.clock = lambda: NOW + timedelta(days=7)
        elif ending == "sent":
            assert h.router.handle(body).route == "cloud-tokenised"
        else:
            with h.register._transaction() as db:
                h.register._update(db, job, {"manifest_hash": "c" * 64})
        refused = await _download(client, job)
        assert _code(refused) == REFUSED and b"PK" not in refused.content
        assert _code(await _build(client, job)) == REFUSED or ending == "another-package"

    _run(h, exercise)


@pytest.mark.parametrize("step", ["build", "download"])
def test_an_approval_that_ends_during_the_recheck_lets_nothing_out(tmp_path, step):
    """The re-check runs every detector and can take minutes; the approval is asked for again after it."""
    h = harness(tmp_path)

    async def exercise(client):
        job = h.router.handle(request("Mara Lindahl asks a synthetic question.")).job_id
        h.register.approve(job)
        if step == "download":
            assert (await _build(client, job)).status_code == 200
        detect = h.router.batch_detector

        def meanwhile(*args, **kwargs):
            h.register.withdraw(job, requester_identity="synthetic-requester", now=NOW)
            return detect(*args, **kwargs)

        h.router.batch_detector = meanwhile
        assert _code(await (_build if step == "build" else _download)(client, job)) == REFUSED
        h.router.batch_detector = detect
        assert (await _download(client, job)).status_code != 200

    _run(h, exercise)


def test_the_refusal_says_what_to_do():
    from themis_shield.web.reasons import catalogue, next_steps
    assert "current approval for exactly that package" in catalogue()["HANDOVER_NOT_APPROVED"]
    assert "two approvals" in next_steps()["HANDOVER_NOT_APPROVED"]
