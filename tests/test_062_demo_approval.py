"""The rehearsal script (demo/scenarios.py) approves as a person does: it reads the package, then names it.

Its own tests stand in for the gate, so an approval the real gate refuses would only show in a live rehearsal."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient

from themis_shield.web.app import create_app

from router_fakes import harness, request

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demo"))
import scenarios  # noqa: E402

CLIENT = "SYNTHETIC_LOCAL_GATE_TOKEN_1234567890"
OPERATOR = "SYNTHETIC_LOCAL_OPERATOR_TOKEN_0987654321"


def test_the_rehearsal_approves_both_stages_of_the_package_it_read(tmp_path):
    h = harness(tmp_path)
    h.router.operator_console_enabled, h.router.operator_identity = True, "synthetic-operator"
    app = create_app(h.router, token=CLIENT, operator_token=OPERATOR)
    try:
        job = h.router.handle(request()).job_id
        demo = scenarios.Demo.__new__(scenarios.Demo)
        demo.args, demo.current = SimpleNamespace(timeout=30), None
        with TestClient(app, base_url="http://127.0.0.1:8742", client=("127.0.0.1", 12345),
                        headers={"Authorization": "Bearer " + OPERATOR}) as demo.client:
            demo.approve(job, 1)
            demo.approve(job, 2)
        assert h.register.get_details(job)["status"] == "Approved"
    finally:
        h.cloud.close()
