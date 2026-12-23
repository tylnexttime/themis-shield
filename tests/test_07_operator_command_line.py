"""0.7 security review, round 2, M4: `themis register approve` names the package that was read.

Jobs for the review board can be approved only there. On the command line an approval took whatever package was current,
so a text nobody had read could be approved (the reviewer's probe q10). Now `--package` is required; another package is
refused with the web page's code, text and next step, and the command says what it approved. Invented data only."""

from __future__ import annotations

import pytest

from themis_shield import review
from themis_shield.register.cli import main, parser
from themis_shield.register.sqlite_store import SqliteRegister
from themis_shield.router import utc_now
from themis_shield.web.reasons import catalogue, next_steps

from catalogue_fakes import plain_harness
from router_fakes import harness, request

TEXT = "Blake Morrison ships the widget with Casey Invented on Tuesday."
NAMED = {"actor": "synthetic-operator"}


def _on_the_wall_clock(h):
    """The command line uses the real clock, so the gate of these tests does too."""
    h.router.clock, h.router.operator_identity = utc_now, "synthetic-operator"
    h.register = h.router.register = SqliteRegister(h.register.path, requester_identity="synthetic-requester")
    return h


def _run(h, capsys, *arguments):
    code = main(["--db", str(h.register.path), *arguments])
    said = capsys.readouterr()
    return code, said.out, said.err


def _approve(h, capsys, job, package, *more):
    return _run(h, capsys, "approve", job, "--reason", "ROUTINE_APPROVED", "--identity", "synthetic-operator",
                "--package", package, *more)


def _shown(h, capsys, job):
    code, out, _ = _run(h, capsys, "show", job)
    assert code == 0
    return next(line for line in out.splitlines() if line.startswith("Package (")).split(": ")[1]


def test_a_text_that_changed_after_it_was_read_is_not_approved(tmp_path, capsys):
    h = _on_the_wall_clock(plain_harness(tmp_path, phrases=("Blake Morrison",)))
    try:
        send = lambda job=None: h.router.handle(request(TEXT), {"X-Themis-Confirm": job} if job else {})
        job = send().job_id
        first = review.view(h.router, job)
        point = first["points"][0]["id"]
        review.replace(h.router, job, point, 0, first["text"].index(" on Tuesday"), "person",
                       manifest_hash=first["manifest_hash"], **NAMED)
        send(job)
        read = review.view(h.router, job)  # what the approver has read
        assert "Casey" not in read["text"] and _shown(h, capsys, job) == read["manifest_hash"]
        review.undo(h.router, job, point, manifest_hash=read["manifest_hash"], **NAMED)
        send(job)
        now = review.view(h.router, job)
        review.not_personal(h.router, job, point, manifest_hash=now["manifest_hash"], **NAMED)
        code, out, err = _approve(h, capsys, job, read["manifest_hash"])
        assert code == 2 and out == ""
        assert "[PACKAGE_NOT_SHOWN]" in err and catalogue()["PACKAGE_NOT_SHOWN"] in err
        assert "What to do: " + next_steps()["PACKAGE_NOT_SHOWN"] in err and read["manifest_hash"] not in err
        row = h.register.get_details(job)
        assert (row["stage1"], row["stage2"], row["status"]) == ("requested", "pending", "Awaiting-Operator")
        assert send(job).route == "held" and h.fake.requests == []
        # The current one, named: the command says what it approved.
        code, out, _ = _approve(h, capsys, job, now["manifest_hash"])
        assert code == 0 and "the summary (step 1) and the exact text (step 2)" in out and now["manifest_hash"] in out
        assert send(job).reason == "APPROVED_TOKENISED"
    finally:
        h.cloud.close()


def test_the_review_board_names_the_package_too(tmp_path, capsys):
    h = _on_the_wall_clock(harness(tmp_path))
    try:
        body = request("What is a synthetic widget?")
        job = h.router.handle(body).job_id
        code, out, _ = _run(h, capsys, "escalate", job, "--reason", "OPERATOR_DOUBT", "--identity", "synthetic-operator")
        assert code == 0 and "Escalated-Review" in out
        board = ("--as-role", "review-board", "--board-decision-id", "BOARD-1")
        package = _shown(h, capsys, job)
        code, _, err = _run(h, capsys, "approve", job, "--reason", "BOARD_APPROVED", "--identity", "synthetic-board",
                            "--package", "0" * 64, *board)
        assert code == 2 and "[PACKAGE_NOT_SHOWN]" in err
        assert h.register.get_details(job)["status"] == "Escalated-Review" and h.router.handle(body).route == "held"
        code, out, _ = _run(h, capsys, "approve", job, "--reason", "BOARD_APPROVED", "--identity", "synthetic-board",
                            "--package", package, *board)
        assert code == 0 and f"Package: {package}" in out and "Approved" in out
        assert h.router.handle(body).reason == "APPROVED_TOKENISED"
    finally:
        h.cloud.close()


@pytest.mark.parametrize("role", ["operator", "security-admin", "review-board"])
def test_an_approval_without_a_package_does_not_start(tmp_path, capsys, role):
    with pytest.raises(SystemExit) as stopped:
        main(["--db", str(tmp_path / "register.db"), "approve", "JOB-2026-0001", "--reason", "ROUTINE_APPROVED",
              "--as-role", role])
    assert stopped.value.code == 2 and "--package" in capsys.readouterr().err
    assert not (tmp_path / "register.db").exists()


def test_the_command_says_when_it_approved_nothing_or_only_a_part(tmp_path, capsys):
    from test_sqlite_register import intake
    h = _on_the_wall_clock(plain_harness(tmp_path, phrases=("Blake Morrison",)))
    try:
        job = h.router.handle(request(TEXT)).job_id  # needs the requester's confirmation as well
        seen = review.view(h.router, job)
        review.not_personal(h.router, job, seen["points"][0]["id"], manifest_hash=seen["manifest_hash"], **NAMED)
        code, out, _ = _approve(h, capsys, job, seen["manifest_hash"])
        assert code == 0 and "Awaiting-Operator" in out and "the requester has not confirmed this package yet" in out
        major = h.register.log_job(intake(manifest_hash="a" * 64, new_data_source=True)).job_id
        h.register.request_stage1(major)
        code, out, _ = _approve(h, capsys, major, "a" * 64)
        assert code == 0 and "Nothing was approved" in out and "Approved now" not in out
        assert h.register.get_details(major)["stage1"] == "requested"
    finally:
        h.cloud.close()


def test_only_an_approval_names_a_package_because_the_other_decisions_send_nothing():
    """Refuse, escalate and withdraw close a job or pass it on; none of them can make a text leave. If a command is
    added that can, it must name the package too."""
    commands = parser()._subparsers._group_actions[0].choices
    assert set(commands) == {
        "list", "show", "approve", "refuse", "escalate", "withdraw", "expire", "report", "export-interim", "reason-codes"}
    naming = {name for name, sub in commands.items() if any("--package" in item.option_strings for item in sub._actions)}
    assert naming == {"approve"}
