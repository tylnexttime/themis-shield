"""0.7 security review, round 2, L2: the approvals of an older register that were sent on count as used.

Up to 0.6.1 a send left only a SEND_AUTHORISED row in the audit, and a job whose client went away stayed Approved. After
the upgrade that approval counted as unused: a handover package could be built from it, and an Operator could "withdraw"
it. The older register is made here by taking out the table that records a use. Invented data only."""

from __future__ import annotations

from datetime import timedelta

import pytest

from themis_shield.app_services import HandoverStore
from themis_shield.register import models
from themis_shield.register.client import JobStatus as S
from themis_shield.router import GateFailure

from router_fakes import NOW, MemoryRegister, harness, request


def _older(h):
    """The same file as 0.6.1 would have left it: no table of uses."""
    with h.register._transaction() as db:
        db.execute("DROP TABLE approval_uses")
    return MemoryRegister(h.register.path)


def _uses(register):
    with register._transaction() as db:
        return [tuple(row) for row in db.execute(
            "SELECT u.job_id, p.approval_revision, u.occurred_utc FROM approval_uses u JOIN approvals p USING(approval_id) "
            "ORDER BY u.approval_id")]


def test_an_approval_that_was_sent_on_before_the_upgrade_is_used_and_an_unsent_one_is_not(tmp_path):
    h = harness(tmp_path)
    try:
        cut, unsent = (h.router.handle(request(f"Synthetic question {name}?", stream=True), {"X-Themis-Conversation": name}).job_id
                       for name in ("one", "two"))
        h.register.approve(cut)
        h.register.approve(unsent)
        with h.register.release_guard(cut, h.register.get_details(cut)["manifest_hash"], now=NOW):
            pass  # 0.6.1: the client went away here, and the job stayed Approved
        assert h.register.get_job(cut).status == S.APPROVED
        register = h.router.register = _older(h)
        assert _uses(register) == [(cut, 1, "2026-10-22T00:00:00.000000Z")]
        assert register.approval_used(cut) and register.current_approval(cut, NOW) is None
        with pytest.raises(models.ApprovalUsed):
            register.withdraw_approval(cut, approver_identity="synthetic-operator", now=NOW)
        with pytest.raises(GateFailure, match="HANDOVER_NOT_APPROVED"):
            HandoverStore().build(h.router, cut)
        assert not register.approval_used(unsent) and register.current_approval(unsent, NOW) is not None
        HandoverStore().build(h.router, unsent)
        # Opening it again adds nothing.
        assert _uses(MemoryRegister(register.path)) == _uses(register)
    finally:
        h.cloud.close()


def test_only_the_revision_that_was_sent_is_used(tmp_path):
    """A job that was sent, reassessed and approved again: the first approval is used, the second is not."""
    h = harness(tmp_path)
    try:
        job = h.router.handle(request("Synthetic question?")).job_id
        h.register.approve(job)
        digest = h.register.get_details(job)["manifest_hash"]
        with h.register.release_guard(job, digest, now=NOW):
            pass
        h.register.hold_offline(job, now=NOW)
        h.register.reconcile(job, now=NOW)  # back to Logged, under a new revision
        h.register.request_stage1(job, now=NOW)
        with h.register._transaction() as db:
            h.register._stage_update(db, job, package="ready")
        h.register.approve(job)
        assert h.register.get_details(job)["approval_revision"] == 2
        register = _older(h)
        assert [row[:2] for row in _uses(register)] == [(job, 1)]
        assert not register.approval_used(job)
        with register.release_guard(job, digest, now=NOW + timedelta(minutes=1)):
            pass
        assert [row[:2] for row in _uses(register)] == [(job, 1), (job, 2)] and register.approval_used(job)
    finally:
        h.cloud.close()
