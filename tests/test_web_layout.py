"""Real layout falsifiers at the reference viewports, against a fake gate served through Playwright's router.

Requires Playwright and a browser (its own Chromium, or an installed Google Chrome). Missing browser tooling
is reported as a skip, not a layout pass.

The fake gate answers the page's routes with invented data. `/api/status` and the `next_steps` key of `/api/reasons`
are optional (a 0.6.0 gate has neither): the page must say "not available" without them and use them when present.
Any other path under /api/ that the fake does not know answers 404, as a real gate does.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from themis_shield.web.reasons import catalogue

# Existing marking cases use the au-pspf example profile.
pytestmark = pytest.mark.usefixtures("au_pspf_markings")

ROOT = Path(__file__).parents[1] / "themis_shield" / "web" / "static"
ORIGIN = "http://127.0.0.1:8742"
HOSTILE = '<img src=x onerror="window.__owned=1">'


def _iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_model():
    return {
        "id": "gemma4-e4b", "display_name": "Synthetic E4B", "runtime": "llamacpp",
        "roles": ["answer", "finder-fast"], "available": True, "tokens_per_hour_estimate": 7_200_000,
        "variants": [{
            "mode": "full", "fits_now": True, "expected_prompt_tok_s": 2000,
            "expected_gen_tok_s": 50, "measured": True,
            "measured_label": "measured on this device 22/10/2026",
        }],
    }


def preview_body(decision="RELEASE"):
    return {
        "preview_id": "pre-synthetic", "marking": {
            "class": "OFFICIAL", "reason_code": "ROUTE_CLOUD_PII", "banner": "",
        },
        "route_options": ["local", "cloud"],
        "route_reasons": {"local": "ROUTE_CLOUD_PII", "cloud": "ROUTE_CLOUD_PII"},
        "findings": {"counts_by_label": {"PERSON": 20}, "replacements": [
            {"category": "P", "label": "PERSON", "length": 12} for _ in range(20)
        ]},
        "tiers": {str(tier): {"ms": 100, "ran": True} for tier in (1, 2, 3)},
        "decision": decision, "reasons": [],
        "size": {"documents": 1, "words": 20, "routine": True},
    }


LOCAL_JOB = {
    "job_id": "JOB-2026-0001", "route": "local", "marking_class": "PROTECTED",
    "status": "Completed", "stage1": None, "package": None, "stage2": None,
    "due": None, "expiry": None, "counts": {}, "timings": {},
}
QUEUE_JOB = {
    **LOCAL_JOB, "job_id": "JOB-2026-0002", "route": "cloud-tokenised", "status": "Awaiting-Operator",
    "summary": "Explain a synthetic request for ⟦P:abcdef⟧.",
    "stage1": "requested", "package": "ready", "stage2": "pending",
    "size": {"documents": 2, "words": 123}, "major_flags": ["VOLUME", "NEW_SOURCE"],
    "due": "2026-10-22T10:00:00Z",
}
REVIEW_TEXT = "A synthetic note.\n\n⟦P:abcdef⟧ will ship the widget."
POINT = {
    "id": "pt-0123456789ab", "number": 1, "reason": "ASK:disagreement-empty-llm", "label": "PERSON",
    "kind": "placeholder", "start": 19, "end": 29, "location": "paragraph 2, line 3",
    "why": "the detectors disagreed on whether this is a name", "placeholder": "⟦P:abcdef⟧",
    "category": "person", "resolution": None,
}
SHOWN = "5e" * 32  # the hash of the package the review shows: every decision on it names it (0.7, finding 4)
REVIEW_JOB = {
    "job_id": "JOB-2026-0003", "route": "cloud-tokenised", "marking_class": "NONE", "status": "Awaiting-Operator",
    "stage1": "requested", "package": "ready", "stage2": "pending", "due": None, "expiry": None,
    "counts": {"PERSON": 1}, "timings": {}, "summary": "A synthetic note.", "size": {"documents": 1, "words": 9},
    "major_flags": [], "review": {
        "job_id": "JOB-2026-0003", "package": "ready", "text": REVIEW_TEXT, "text_available": True,
        "manifest_hash": SHOWN,
        "points": [POINT], "gate_settled": [], "unresolved": 1, "total": 1, "stopped": False,
        "categories": ["person", "contact", "address", "identifier", "date", "statement", "quasi-identifier"],
    },
}


def status_body(role="client", **changes):
    body = {
        "version": "0.6.1", "role": role, "session_expires_at": _iso(timedelta(hours=6, minutes=12)),
        "synthetic_only": True,
        "config": {
            "path": "C:\\synthetic\\themis\\config\\local.toml", "sha256": "ab" * 32,
            "loaded_at": _iso(timedelta(hours=-2)),
            "tables": {
                "gate": {"synthetic_only": True, "requester_identity": "synthetic-requester",
                         "synthetic_cloud_authorised": True, "local_authorised": True,
                         "pilot_fixture_enabled": False, "operator_console_enabled": True,
                         "operator_identity": HOSTILE},
                "detection": {"rule_packs": ["core"], "finder_prompt": "v2",
                              "finder_prompt_by_slot": {"gemma4-26b-a4b": "v3"}},
                "markings": {"profile": "generic"},
            },
        },
        # No start-up notice: the alias notice comes only with [tripwire] enabled = true, which these tables lack.
        "notices": [],
        "detection": {"active": False, "stage": None, "started_at": None, "elapsed_seconds": 0,
                      "deadline_seconds": 600, "waiting": 0},
        "ocr": {"available": True, "reason": None, "setting": "auto", "gate_process": "gpu", "pdf_child": "cpu"},
        "finders": [
            {"slot": "gemma4-e4b", "job": "fast", "model_id": "gemma4-e4b",
             "display_name": "Synthetic small finder", "prompt": "v2"},
            {"slot": "gemma4-26b-a4b", "job": "thorough", "model_id": "gemma4-26b-a4b",
             "display_name": "Synthetic large finder", "prompt": "v3"},
        ],
        "stores": {"vault": {"conversations": 3, "mappings": 17},
                   "known_miss": {"entries": 4, "snapshot_age_seconds": 5400},
                   "false_positives": {"entries": 2}},
    }
    body.update(changes)
    return body


class FakeGate:
    """Answers the page's routes with invented data. `status=None` makes /api/status answer 404 (a 0.6.0 gate);
    `next_steps=None` leaves the key out of /api/reasons. `hold_preview=True` keeps POST /api/preview waiting
    until `release_preview()` (so a test can look at the progress panel)."""

    def __init__(self, *, status=None, next_steps=None, operator_enabled=True, jobs=None, queue=None,
                 preview=None, health_status=200, hold_preview=False, chat=None, pilot=False, errors=None):
        self.responses = {
            "/api/reasons": {"reasons": catalogue(), **({"next_steps": next_steps} if next_steps is not None else {})},
            "/api/settings": {
                "local_target": "laptop", "default_local_model": "gemma4-e4b",
                "default_cloud_model": "themis/cloud:example-cloud-model",
                "operator_console_enabled": operator_enabled, "pilot_fixture_enabled": pilot,
            },
            "/api/models": {"local": [local_model()], "cloud": [{
                "id": "themis/cloud:example-cloud-model", "display_name": "Synthetic cloud",
                "destination_id": "cloud", "deployment_type": "global-standard",
            }]},
            "/api/runtime": {"loaded_models": ["gemma4-e4b"], "queue": 0, "resources": {
                "ram_available_gb": 11.2, "ram_total_gb": 32, "vram_free_gb": 6.1, "vram_total_gb": 8}},
            "/api/capacity": {
                "tiers": [], "end_to_end_input_tokens_per_hour": 40272,
                "measured_utc": "2026-10-22T00:00:00Z",
                "reference_job": {"documents": 20, "measured": True},
            },
            "/api/canary": {"enabled": True, "state": "healthy", "cloud_blocked": False, "detectors": {
                name: {"detector": name, "status": "pass", "failed": [], "checked_utc": _iso(timedelta(minutes=-12))}
                for name in ("markings", "rules", "pii-tracer", "gemma4-e4b", "gemma4-26b-a4b")}},
            "/api/preview": preview or preview_body(),
            "/api/jobs": {"jobs": jobs if jobs is not None else [LOCAL_JOB]},
            "/api/operator/queue": {"label": "SYNTHETIC REHEARSAL", "jobs": queue if queue is not None else [QUEUE_JOB]},
        }
        if status is not None:
            self.responses["/api/status"] = status
        self.health_status = health_status
        self.health = {"gate": "ok", "register": "ok", "vault": "ok", "detection": "ok",
                       "scheduler": {"status": "ready"}, "canary": {"enabled": True}, "synthetic_only": True,
                       "pilot_fixture": False}
        self.hold_preview = hold_preview
        # {(method, path): (status, code)}: the gate refuses that request with that code (value-free error body).
        self.errors = errors or {}
        self.bodies = []
        self.held = []
        self.chat = chat
        self.calls = []
        self.revealed = []

    def job(self, identifier):
        for job in self.responses["/api/jobs"]["jobs"] + self.responses["/api/operator/queue"]["jobs"]:
            if job["job_id"] == identifier:
                return {key: value for key, value in job.items() if key not in {"review", "size", "major_flags"}}
        return None

    def release_preview(self):
        while self.held:
            self.held.pop().fulfill(content_type="application/json", body=json.dumps(self.responses["/api/preview"]))

    def __call__(self, route):
        path = route.request.url.split("8742", 1)[-1].split("?", 1)[0]
        self.calls.append((route.request.method, path))
        if route.request.method == "POST":
            self.bodies.append((path, route.request.post_data))
        if (route.request.method, path) in self.errors:
            status, code = self.errors[(route.request.method, path)]
            route.fulfill(status=status, content_type="application/json",
                          body=json.dumps({"error": {"message": code, "type": "themis_error", "code": code}}))
        elif route.request.method == "POST" and path.split("/")[-1] in ("approve", "refuse", "escalate"):
            route.fulfill(content_type="application/json", body=json.dumps(self.job(path.split("/")[-2]) or {}))
        elif path.endswith("/reveal"):
            self.revealed.append(route.request.method)
            route.fulfill(content_type="application/json",
                          body=json.dumps({"point_id": POINT["id"], "original": "Synthetic Blake", "reveals": 1}))
        elif path == "/health":
            if self.health_status in (200, 503):
                route.fulfill(status=self.health_status, content_type="application/json", body=json.dumps(self.health))
            else:
                route.fulfill(status=self.health_status, content_type="application/json",
                              body=json.dumps({"error": {"code": "LOCAL_BEARER_REQUIRED"}}))
        elif path == "/api/preview" and self.hold_preview:
            self.held.append(route)
        elif path == "/api/chat" and self.chat is not None:
            events = "".join(f"data: {json.dumps(event)}\n\n" for event in self.chat) + "data: [DONE]\n\n"
            route.fulfill(content_type="text/event-stream", body=events)
        elif path in self.responses:
            route.fulfill(content_type="application/json", body=json.dumps(self.responses[path]))
        elif path.startswith("/api/jobs/") and self.job(path.rsplit("/", 1)[-1]) is not None:
            route.fulfill(content_type="application/json", body=json.dumps(self.job(path.rsplit("/", 1)[-1])))
        elif path.startswith("/api/") or path.startswith("/v1"):
            route.fulfill(status=404, content_type="application/json",
                          body=json.dumps({"error": {"code": "NOT_FOUND_OR_EXPIRED"}}))
        else:
            file = ROOT / ("index.html" if path == "/" else path.lstrip("/"))
            if not file.is_file():
                route.fulfill(status=404, content_type="text/plain", body="not found")
                return
            kind = {".html": "text/html", ".css": "text/css", ".svg": "image/svg+xml"}.get(file.suffix, "text/javascript")
            route.fulfill(content_type=kind, body=file.read_text(encoding="utf-8"))


def launch(playwright):
    manager = playwright.sync_playwright().start()
    for options in ({}, {"channel": "chrome"}):  # Playwright's own Chromium, then an installed Google Chrome
        try:
            return manager, manager.chromium.launch(**options)
        except playwright.Error:
            continue
    manager.stop()
    pytest.skip("Neither Playwright Chromium nor an installed Google Chrome can be launched")


def open_page(browser, gate, *, width=1280, height=900, scheme="light", **options):
    page = browser.new_page(viewport={"width": width, "height": height}, color_scheme=scheme, **options)
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.route(f"{ORIGIN}/**", gate)
    page.goto(f"{ORIGIN}/")
    page.locator("body[data-booted]").wait_for(state="attached")
    return page


@pytest.fixture(scope="module")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    manager, launched = launch(playwright)
    try:
        yield launched
    finally:
        launched.close()
        manager.stop()


@pytest.mark.parametrize("width,height", [(1280, 800), (1440, 1000)])
def test_findings_single_scroll_column_and_polish(browser, width, height):
    # Review H1: "An Operator still approves every cloud send" is said only when the gate reports a configuration in
    # which it is true (here: the trip-wire off, the test mode off), so this test's gate now supplies its status.
    gate = FakeGate(status=status_body("client"))
    page = open_page(browser, gate, width=width, height=height, timezone_id="Europe/Lisbon")
    page.locator('[data-screen="chat"]').click()  # 0.6.1 opens on the Overview; Chat is one click away
    page.locator("#prompt").fill("Synthetic question.")
    page.locator("#check").click()
    page.locator("#findings").wait_for(state="visible")
    assert page.evaluate("""
        () => {
            const panel = document.getElementById("findings");
            const composer = document.getElementById("composer");
            const messages = document.getElementById("messages");
            const style = getComputedStyle(panel);
            const box = composer.getBoundingClientRect();
            return messages.contains(panel) && !composer.contains(panel)
              && style.overflowY === "visible" && style.maxHeight === "none"
              && panel.scrollHeight <= panel.clientHeight + 2
              && box.bottom <= innerHeight && box.top >= 0;
        }
    """)
    findings_text = page.locator("#findings").inner_text()
    # Map 9.1 item 2: RELEASE never reads as "sent"; every cloud send waits for the Operator.
    assert "Technical decision" not in findings_text and "No problems found" in findings_text
    assert "An Operator still approves every cloud send" in findings_text
    page.locator('[data-screen="models"]').click()
    assert "Reading rate (prefill), tokens/hour" in page.locator("#local-models").inner_text()
    assert "40,300" in page.locator("#capacity").inner_text()
    assert "22/10/2026" in page.locator("#capacity").inner_text()
    page.locator('[data-screen="jobs"]').click()
    page.locator("#jobs-list .row").first.wait_for()  # the screen loads its rows after the click
    assert "Local only: no cloud approval stages" in page.locator("#jobs-list").inner_text()
    assert "Stage 1: unknown" not in page.locator("#jobs-list").inner_text()
    page.locator('[data-screen="queue"]').click()
    page.locator("#operator-queue .row").first.wait_for()
    text = page.locator("#operator-queue").inner_text()
    assert "2 documents · 123 words" in text
    assert "new data source" in text.lower()
    assert "22/10/2026, 11:00 local time" in text
    assert '"documents"' not in text and '["VOLUME"' not in text
    assert page.errors == []


def test_operator_review_highlights_points_and_reveals_one_original_only_on_request(browser):
    """The Operator's Review screen renders each held point highlighted in the de-identified text with its reason
    and place; approval stays disabled while a point is open; "Show original" asks the server for that one point
    and the original is shown in that point only, never in storage."""
    gate = FakeGate(queue=[REVIEW_JOB])
    page = open_page(browser, gate)
    page.locator('[data-screen="queue"]').click()
    page.locator("#operator-queue").get_by_role("button", name="Review").click()
    page.locator(".review-point").wait_for()
    mark = page.locator(".review-text mark")
    assert mark.count() == 1 and mark.inner_text().startswith("⟦P:abcdef⟧")
    item = page.locator(".review-point").inner_text()
    assert "paragraph 2, line 3: The detectors disagreed on whether this is a name." in item
    assert page.get_by_role("button", name="Approve the summary").is_disabled()
    assert page.get_by_role("button", name="Approve the exact text that will be sent").is_disabled()
    assert "settle every highlighted point first (1 still open)" in page.locator("#review-content").inner_text()
    assert "Synthetic Blake" not in page.content() and gate.revealed == []
    counts = page.locator(".reveal-count")
    assert counts.count() == 2 and all(text.startswith("0 originals shown") for text in counts.all_inner_texts())
    page.get_by_role("button", name="Show original").click()
    page.locator(".original").wait_for(state="visible")
    assert gate.revealed == ["POST"] and "Synthetic Blake" in page.locator(".original").inner_text()
    # DD-30: the facts and the job's reveal audit show the count the server recorded (never the value).
    assert all(text.startswith("1 original shown") for text in counts.all_inner_texts())
    page.get_by_role("button", name="Hide original").click()
    assert "Synthetic Blake" not in page.content()
    assert page.evaluate("localStorage.length + sessionStorage.length") == 0
    page.get_by_role("button", name="Replace it").click()
    form = page.locator(".replace-form")
    form.get_by_role("button", name="Extend to the next word").click()
    assert "⟦P:abcdef⟧ will" in form.locator(".muted").inner_text()
    # Escalation is honest about what it does (map 9.2). Review L3: it does not take the job out of this browser for
    # good (the Operator can still stop the document at an open point), so the page no longer says so.
    review = page.locator("#review-content").inner_text()
    assert "only the board can approve it" in review and "out of this browser for good" not in review
    assert page.errors == []


def test_a_gate_without_status_or_next_steps_says_not_available_and_never_breaks(browser):
    """0.6.0 has no GET /api/status and no next_steps: every place that would use them says so in plain words."""
    gate = FakeGate(status=None, next_steps=None)
    page = open_page(browser, gate)
    assert ("GET", "/api/status") in gate.calls
    assert page.locator("#role-title").inner_text() == "Your role: not available"
    machine = page.locator("#ov-machine").inner_text()
    assert "Fast finder" in machine and "Thorough finder" in machine
    assert "not available from this version of the gate" in machine.lower()
    assert "11.2 GB of 32 GB memory free" in machine  # what /api/runtime does supply is still shown
    assert "Not available from this version of the gate" in page.locator("#ov-gate").inner_text()
    page.locator('[data-screen="settings"]').click()
    assert "Not available from this version of the gate" in page.locator("#config-in-force").inner_text()
    page.locator('[data-screen="chat"]').click()
    page.locator("#prompt").fill("Synthetic question.")
    page.locator("#check").click()
    page.locator("#findings").wait_for(state="visible")
    assert "What to do: not given by this version of the gate." in page.locator("#findings").inner_text()
    assert page.locator("#error").is_hidden()
    assert page.errors == []


def test_status_and_next_steps_are_shown_and_every_value_is_text(browser):
    steps = {"ROUTE_CLOUD_PII": "Send it, then wait for the Operator's two approvals."}
    gate = FakeGate(status=status_body("client"), next_steps=steps,
                    jobs=[{**LOCAL_JOB, "job_id": "JOB-2026-0009", "summary": HOSTILE}])
    page = open_page(browser, gate)
    assert page.locator("#role-title").inner_text() == "You are the requester"
    assert "Session ends" in page.locator("#role-session").inner_text()
    machine = page.locator("#ov-machine").inner_text()
    assert "Synthetic small finder, prompt v2" in machine and "Synthetic large finder, prompt v3" in machine
    assert "scanned PDFs are read in a separate, memory-limited process on the CPU" in machine
    assert "No check running" in machine
    gate_text = page.locator("#ov-gate").inner_text()
    assert "themis-shield 0.6.1" in gate_text and "17 placeholders" in gate_text
    page.locator('[data-screen="settings"]').click()
    config = page.locator("#config-in-force").inner_text()
    assert "[gate]" in config and "[detection]" in config and "ab" * 32 in config
    assert "Allows the cloud route at all" in config  # the one-line meaning from the settings map
    assert "Changes what is released" in config and "Needs a restart" in config
    assert HOSTILE in config  # a value is text, even when it looks like markup
    page.locator('[data-screen="jobs"]').click()
    page.locator("#jobs-list .row").first.wait_for()
    page.get_by_role("button", name="Details").click()
    page.locator("#drawer-content dl").wait_for()
    assert HOSTILE in page.locator("#drawer-content").inner_text()
    page.locator("#close-drawer").click()
    assert page.evaluate("document.querySelectorAll('img').length") == 0
    assert page.evaluate("window.__owned === undefined")
    page.locator('[data-screen="chat"]').click()
    page.locator("#prompt").fill("Synthetic question.")
    page.locator("#check").click()
    page.locator("#findings").wait_for(state="visible")
    assert "What to do: Send it, then wait for the Operator's two approvals." in page.locator("#findings").inner_text()
    assert page.errors == []


def test_the_operator_lands_on_the_queue_and_requester_actions_say_why_they_are_refused(browser):
    gate = FakeGate(status=status_body("operator"), health_status=401)
    page = open_page(browser, gate)
    page.locator("#screen-queue").wait_for(state="visible")
    assert page.locator("#role-title").inner_text() == "You are the Operator"
    assert "same Windows user can hold both roles" in page.locator("#role-note").inner_text()
    page.locator('[data-screen="chat"]').click()
    assert "holds the Operator's session" in page.locator("#screen-chat").inner_text()
    page.locator('[data-screen="overview"]').click()
    assert "Only the requester's session can read the gate's health" in page.locator("#ov-health").inner_text()
    assert page.errors == []


def test_progress_is_shown_while_a_check_runs(browser):
    # Review L6: the stage is one the gate really sends (web/detection.py DETECTION_STAGES), and the panel says the
    # step is the gate's current check, which may be another request's while this one waits.
    from themis_shield.web.detection import DETECTION_STAGES
    assert "detecting" in DETECTION_STAGES
    status = status_body("client", detection={"active": True, "stage": "detecting", "started_at": _iso(timedelta()),
                                               "elapsed_seconds": 41, "deadline_seconds": 600, "waiting": 1})
    gate = FakeGate(status=status, hold_preview=True)
    page = open_page(browser, gate)
    page.locator('[data-screen="chat"]').click()
    page.locator("#prompt").fill("Synthetic question.")
    page.locator("#check").click()
    progress = page.locator("#check-progress")
    progress.get_by_text("Checking a text").wait_for(timeout=10000)
    text = progress.inner_text()
    assert "41 s of the 10 min allowed" in text and "1 more waiting behind it" in text
    assert "The gate's current check, which may be another request's while this one waits" in text
    gate.release_preview()
    page.locator("#findings").wait_for(state="visible")
    assert progress.is_hidden()
    assert page.errors == []


def test_the_operator_console_stays_hidden_unless_enabled(browser):
    gate = FakeGate(operator_enabled=False)
    page = open_page(browser, gate)
    assert page.locator("#operator-group").is_hidden()
    assert page.locator('[data-screen="queue"]').is_hidden()
    assert ("GET", "/api/operator/queue") not in gate.calls  # never asked for while the console is disabled
    assert page.errors == []


def test_theme_follows_the_system_first_and_remembers_only_a_choice(browser):
    page = open_page(browser, FakeGate(), scheme="dark")
    background = "getComputedStyle(document.body).backgroundColor"
    assert page.evaluate(background) == "rgb(15, 18, 23)"  # dark, from the system setting
    assert page.evaluate("localStorage.length") == 0  # nothing stored until a person chooses
    page.locator('label:has(input[name="theme"][value="light"])').click()
    assert page.evaluate(background) == "rgb(246, 247, 249)"
    assert page.evaluate("JSON.stringify(Object.entries(localStorage))") == '[["themis-theme","light"]]'
    page.reload()
    page.locator("body[data-booted]").wait_for(state="attached")
    assert page.evaluate(background) == "rgb(246, 247, 249)"  # remembered over the dark system setting
    assert page.locator('input[name="theme"][value="light"]').is_checked()
    page.locator('label:has(input[name="theme"][value="system"])').click()
    assert page.evaluate("localStorage.length") == 0 and page.evaluate(background) == "rgb(15, 18, 23)"
    assert page.errors == []


CONTRAST = """
() => {
    const parse = value => {
        const m = value.match(/rgba?\\(([^)]+)\\)/);
        if (!m) return null;
        const parts = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number);
        return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
    };
    const lum = c => {
        const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
        return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
    };
    const background = element => {
        for (let el = element; el; el = el.parentElement) {
            const c = parse(getComputedStyle(el).backgroundColor);
            if (c && c.a > 0.5) return c;
        }
        return parse(getComputedStyle(document.documentElement).backgroundColor) || { r: 255, g: 255, b: 255 };
    };
    const failures = [];
    for (const el of document.querySelectorAll("body *")) {
        if (!el.getClientRects().length || el.closest("[hidden], [disabled], option, script, style, svg")) continue;
        const style = getComputedStyle(el);
        if (style.visibility === "hidden" || Number(style.opacity) === 0) continue;
        const text = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join("").trim();
        if (!text) continue;
        const fg = parse(style.color), bg = background(el);
        const [a, b] = [lum(fg), lum(bg)].sort((x, y) => y - x);
        const ratio = (a + 0.05) / (b + 0.05);
        if (ratio < 4.5) failures.push(`${el.tagName}.${el.className}: ${text.slice(0, 30)} ${ratio.toFixed(2)}`);
    }
    return failures;
}
"""
NO_SIDEWAYS_SCROLL = "() => document.scrollingElement.scrollWidth <= innerWidth + 1"


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width,height", [(1440, 1000), (390, 844)])
def test_every_screen_has_readable_contrast_no_sideways_scroll_and_a_visible_label(browser, scheme, width, height):
    steps = {"ROUTE_CLOUD_PII": "Send it, then wait for the Operator's two approvals."}
    gate = FakeGate(status=status_body("client"), next_steps=steps,
                    jobs=[LOCAL_JOB, {**QUEUE_JOB, "summary": "A synthetic summary."}], queue=[REVIEW_JOB, QUEUE_JOB])
    page = open_page(browser, gate, width=width, height=height, scheme=scheme)
    problems = {}
    for screen in ("overview", "chat", "jobs", "handover", "queue", "review", "models", "settings"):
        if screen == "review":  # one job's review opens from its row in the queue
            page.locator("#operator-queue").get_by_role("button", name="Review").first.click()
        else:
            page.locator(f'[data-screen="{screen}"]').click()
        page.locator(f"#screen-{screen}").wait_for(state="visible")
        if screen in ("jobs", "queue"):
            page.locator(f"#screen-{screen} .row").first.wait_for()
        if screen == "chat":
            page.locator("#prompt").fill("Synthetic question.")
            page.locator("#check").click()
            page.locator("#findings").wait_for(state="visible")
        if screen == "review":
            page.locator(".review-point").first.wait_for()
        failures = page.evaluate(CONTRAST)
        if failures:
            problems[screen] = failures
        if not page.evaluate(NO_SIDEWAYS_SCROLL):
            problems.setdefault(screen, []).append("the page scrolls sideways")
        label = page.locator("#rehearsal-label")
        if not label.is_visible():
            problems.setdefault(screen, []).append("the Synthetic rehearsal label is not visible")
    assert problems == {}
    assert page.errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_keyboard_focus_is_visible(browser, scheme):
    page = open_page(browser, FakeGate(), scheme=scheme)
    page.keyboard.press("Tab")  # the skip link
    assert page.evaluate("document.activeElement.className") == "skip"
    page.keyboard.press("Tab")  # the first screen button
    focused = page.evaluate("""() => {
        const el = document.activeElement, style = getComputedStyle(el);
        return { screen: el.dataset.screen, outline: style.outlineStyle, width: parseFloat(style.outlineWidth) };
    }""")
    assert focused["screen"] == "overview" and focused["outline"] != "none" and focused["width"] >= 2
    assert page.errors == []


# -- review fixes (0.6.1 pre-release review) ---------------------------------------------------------------------

HELD_CHAT = [{"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
              "themis": {"route": "held", "reason": "OPERATOR_APPROVAL_REQUIRED", "job_id": "JOB-2026-0002"}}]
# The three held sentences and the RELEASE sentences the page may use (review H1), by configuration.
HELD_OFF = "Held means waiting for a person. Nothing was removed and nothing was sent."
HELD_BEFORE = ("Held means waiting for a person. The de-identified text has already been read by the cloud "
               "double-check (trip-wire); nothing else was sent.")
HELD_ANY = ("Held means waiting for a person. Nothing has been sent to the cloud answer model; where the cloud "
            "double-check (trip-wire) runs before the person, it has already read the de-identified text.")
RELEASE_OFF = "An Operator still approves every cloud send before anything leaves this computer."
RELEASE_BEFORE = ("An Operator still approves every send to the cloud answer model. Before that approval the cloud "
                  "double-check (trip-wire) reads the de-identified text; nothing else leaves this computer first.")
RELEASE_ANY = ("Nothing is sent to the cloud answer model until the job is approved. Where the cloud double-check "
               "(trip-wire) runs before the person, it reads the de-identified text first.")


def _with_tripwire(tripwire):
    body = status_body("client")
    if tripwire is not None:
        body["config"]["tables"]["tripwire"] = tripwire
    return body


@pytest.mark.parametrize("status,held,release", [
    (_with_tripwire(None), HELD_OFF, RELEASE_OFF),                                       # no [tripwire]: off
    (_with_tripwire({"enabled": False}), HELD_OFF, RELEASE_OFF),
    (_with_tripwire({"before_human": True}), HELD_BEFORE, RELEASE_BEFORE),
    ({**_with_tripwire({"enabled": True}), "notices": ["TRIPWIRE_ENABLED_ALIAS"]}, HELD_BEFORE, RELEASE_BEFORE),
    ({**_with_tripwire(None), "notices": ["TRIPWIRE_ENABLED_ALIAS"]}, HELD_BEFORE, RELEASE_BEFORE),  # notice alone
    (_with_tripwire({"enabled": True, "after_human": True}), None, RELEASE_OFF),        # toggles decide: after only
    (None, HELD_ANY, RELEASE_ANY),                                                       # no /api/status (0.6.0)
    ({**status_body("client"), "config": None, "unavailable": ["config"]}, HELD_ANY, RELEASE_ANY),
], ids=["no-table", "off", "before", "alias", "alias-notice", "after-only", "no-status", "config-unavailable"])
def test_held_and_release_wording_says_only_what_is_true_for_the_trip_wire(browser, status, held, release):
    """Review H1: "nothing was sent" and "an Operator approves before anything leaves" only when the gate reports a
    configuration where that is true; with the trip-wire before the person it says the cloud double-check has read
    the text; without the configuration, the wording that is true in every configuration."""
    gate = FakeGate(status=status, chat=HELD_CHAT, jobs=[LOCAL_JOB, {**QUEUE_JOB, "status": "Awaiting-Operator"}])
    page = open_page(browser, gate)
    hint = page.locator("#ov-waiting-hint").inner_text()
    if held:
        assert held in hint
    else:
        assert "sent back after approval has already been read" in hint and "Nothing was removed" not in hint
    page.locator('[data-screen="chat"]').click()
    page.locator("#prompt").fill("Synthetic question.")
    page.locator("#check").click()
    page.locator("#findings").wait_for(state="visible")
    findings = page.locator("#findings").inner_text()
    assert release in findings
    if release != RELEASE_OFF:
        assert RELEASE_OFF not in findings
    page.get_by_role("button", name="Send to the cloud, de-identified").click()
    box = page.locator(".held-box")
    box.wait_for()
    callout = box.locator(".callout").inner_text()
    if held:
        assert callout == held
    # Said once: the reason above the box leaves out the catalogue's own "Waiting for a person" sentence.
    answer = page.locator("article.message.assistant").inner_text()
    assert answer.count("Waiting for a person") == 0 and answer.count("Held means waiting for a person") == 1
    if held != HELD_OFF:
        assert "Nothing was removed and nothing was sent" not in page.locator("main").inner_text()
    assert page.errors == []


def test_the_test_mode_that_approves_by_itself_is_never_called_an_operator_approval(browser):
    gate = FakeGate(status=_with_tripwire(None), pilot=True)
    page = open_page(browser, gate)
    page.locator('[data-screen="chat"]').click()
    page.locator("#prompt").fill("Synthetic question.")
    page.locator("#check").click()
    page.locator("#findings").wait_for(state="visible")
    findings = page.locator("#findings").inner_text()
    assert "Test mode is on: the gate may approve a routine cloud job by itself, with no person." in findings
    assert "An Operator still approves every" not in findings
    assert page.errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_refused_request_shows_its_reason_what_to_do_and_the_code(browser, scheme):
    """Review M1: a refusal reaches the person through the same reason block as the rest of the page: the plain
    text, "What to do" and the code small; for a refused request and for an error inside the answer's stream."""
    from themis_shield.web.reasons import catalogue, next_steps
    reasons, steps = catalogue(), next_steps()
    gate = FakeGate(status=status_body("client"), next_steps=steps,
                    errors={("POST", "/api/preview"): (503, "GATE_BUSY")})
    page = open_page(browser, gate, scheme=scheme)
    page.locator('[data-screen="chat"]').click()
    page.locator("#prompt").fill("Synthetic question.")
    page.locator("#check").click()
    banner = page.locator("#error")
    banner.wait_for(state="visible")
    text = banner.inner_text()
    assert reasons["GATE_BUSY"] in text
    assert "What to do: " + steps["GATE_BUSY"] in text and "Code GATE_BUSY" in text
    assert banner.locator(".reason-code").inner_text() == "Code GATE_BUSY"
    assert page.evaluate(CONTRAST) == []
    # An error event inside the streamed answer is shown the same way.
    del gate.errors[("POST", "/api/preview")]
    gate.chat = [{"error": {"code": "CLOUD_HTTP", "message": "CLOUD_HTTP"}}]
    page.locator("#check").click()
    page.locator("#findings").wait_for(state="visible")
    page.get_by_role("button", name="Send to the cloud, de-identified").click()
    page.locator("#error .reason-code").get_by_text("Code CLOUD_HTTP").wait_for()
    assert "What to do: " + steps["CLOUD_HTTP"] in banner.inner_text()
    assert page.errors == []


def test_a_browser_holding_both_sessions_is_named_as_such(browser):
    """Review M3: after --open and then --open-operator in one browser, /api/status says role "client" and roles
    [client, operator]; the role card names both, and both the requester's and the Operator's screens work."""
    gate = FakeGate(status=status_body("client", roles=["client", "operator"]), queue=[REVIEW_JOB])
    page = open_page(browser, gate)
    title = page.locator("#role-title").inner_text()
    assert title == "This browser holds both the requester's and the Operator's session"
    assert "You are the requester" not in page.locator(".role-card").inner_text()
    session = page.locator("#role-session").inner_text()
    assert session.startswith("The requester's session ends") and "Operator's session end is not shown" in session
    assert page.locator("#check").is_enabled()  # the requester's actions work in this browser
    page.locator('[data-screen="queue"]').click()
    page.locator("#operator-queue .row").first.wait_for()
    assert page.errors == []


def test_settings_say_the_file_as_loaded_and_count_the_settings_the_gate_does_not_read(browser):
    """Review M4: the Settings screen shows the configuration file as loaded (not "in full": no defaults, no expanded
    cloud profile, no environment override), and says how many settings the gate does not read, per table."""
    status = status_body("client")
    status["config"]["unlisted_keys"] = {"gate": 2, "(top level)": 1}
    gate = FakeGate(status=status)
    page = open_page(browser, gate)
    assert "Shown in full" not in page.locator("#ov-gate").inner_text()
    page.locator('[data-screen="settings"]').click()
    screen = page.locator("#screen-settings").inner_text()
    assert "The configuration file as loaded" in screen and "Configuration in force" not in screen
    assert "defaults" in screen and "environment" in screen
    config = page.locator("#config-in-force").inner_text()
    assert "2 settings in [gate] are not read by the gate and are not shown." in config
    assert "1 setting outside every table is not read by the gate and is not shown." in config
    assert page.errors == []


def test_l2_review_text_shown_is_never_said_to_be_not_shown(browser):
    """Review L2: with the text available and no hold points, the text is shown and nothing says it is not."""
    job = {**REVIEW_JOB, "review": {**REVIEW_JOB["review"], "points": [], "unresolved": 0, "total": 0}}
    gate = FakeGate(status=status_body("operator"), queue=[job], health_status=401)
    page = open_page(browser, gate)
    page.locator("#operator-queue").get_by_role("button", name="Review").click()
    page.locator(".review-text").wait_for()
    assert "is not shown for this job" not in page.locator("#review-content").inner_text()
    assert page.errors == []


ESCALATED_JOB = {**REVIEW_JOB, "job_id": "JOB-2026-0004", "status": "Escalated-Review", "major_flags": ["VOLUME"]}
MAJOR_JOB = {**REVIEW_JOB, "job_id": "JOB-2026-0005", "major_flags": ["VOLUME"],
             "review": {**REVIEW_JOB["review"], "points": [], "unresolved": 0, "total": 0}}


def test_l3_an_escalated_job_says_what_the_operator_can_still_do_and_refuse_on_a_major_job_is_a_referral(browser):
    """Review L3: on an escalated job the Operator can still stop the document at an open point (which refuses the
    job), so the page does not say it cannot refuse it or that the job leaves the browser for good; on a major job
    waiting for the Operator, "Refuse" refers it to the review board, and the button says so."""
    gate = FakeGate(status=status_body("operator"), queue=[ESCALATED_JOB, MAJOR_JOB], health_status=401)
    page = open_page(browser, gate)
    page.locator("#operator-queue").get_by_role("button", name="Review").first.click()
    page.locator(".review-point").wait_for()
    text = page.locator("#review-content").inner_text()
    assert "cannot approve or refuse it" not in text and "out of this browser for good" not in text
    assert "Stop the document" in text and "refuses the job" in text
    assert page.get_by_role("button", name="Stop the document").is_enabled()
    page.locator("#back-to-queue").click()
    page.locator("#operator-queue .row").nth(1).get_by_role("button", name="Review").click()
    page.get_by_role("button", name="Refer (major job)").wait_for()
    assert page.get_by_role("button", name="Refuse: nothing is sent").count() == 0
    assert page.errors == []


def test_l11_no_fixed_approval_length_and_the_board_command_is_complete(browser):
    requester = open_page(browser, FakeGate(status=status_body("client")))
    assert "approved, ready to send" in requester.locator("#screen-overview").inner_text().lower()
    assert "7 days" not in requester.locator("#screen-overview").inner_text()
    gate = FakeGate(status=status_body("operator"), queue=[ESCALATED_JOB], health_status=401)
    page = open_page(browser, gate)
    page.locator("#operator-queue").get_by_role("button", name="Review").click()
    page.locator(".review-point").wait_for()
    text = page.locator("#review-content").inner_text()
    assert "themis register approve JOB-2026-0004 --as-role review-board --reason BOARD_APPROVED" in text
    assert "--board-decision-id" in text
    assert f"--package {SHOWN}" in text  # 0.7 security review, round 2, M4: the board names the text shown here
    assert page.errors == []


def test_l4_requester_only_controls_are_disabled_in_the_operators_session(browser):
    gate = FakeGate(status=status_body("operator"), health_status=401, jobs=[{**QUEUE_JOB, "status": "Approved"}])
    page = open_page(browser, gate)
    page.locator('[data-screen="chat"]').click()
    assert page.locator("#check").is_disabled() and page.locator("#files").is_disabled()
    assert page.locator("#prompt").is_disabled()
    page.locator('[data-screen="handover"]').click()
    assert page.get_by_role("button", name="Build package").is_disabled()
    page.locator('[data-screen="jobs"]').click()
    page.locator("#jobs-list .row").first.wait_for()
    assert page.locator("#jobs-list").get_by_role("button", name="Handover").is_disabled()
    assert page.errors == []


def test_l5_store_counts_read_the_status_contract(browser):
    """Review L5: a store switched off reads "off", an unavailable one "not available" (the server names it with a
    dotted name, stores.vault), never "not supplied entries"."""
    status = status_body("client", unavailable=["stores.vault"])
    status["stores"] = {"vault": None,
                        "known_miss": {"enabled": False, "entries": None, "snapshot_age_seconds": None},
                        "false_positives": {"enabled": True, "entries": 2}}
    page = open_page(browser, FakeGate(status=status))
    stores = page.locator("#ov-gate").inner_text()
    assert "Vault: not available" in stores and "Previously missed details: off" in stores
    assert "Accepted false positives: 2" in stores and "not supplied" not in stores.lower()
    assert page.errors == []


def test_l12_each_decision_records_its_own_reason_and_none_is_preset(browser):
    """Review L12: no shared reason list with a default; each button sends the one reason the register accepts for it
    (ROUTINE_APPROVED, REFUSED, OPERATOR_DOUBT for a routine referral)."""
    routine = {**MAJOR_JOB, "job_id": "JOB-2026-0006", "major_flags": []}
    gate = FakeGate(status=status_body("operator"), queue=[routine], health_status=401)
    page = open_page(browser, gate)
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator("#operator-queue").get_by_role("button", name="Review").click()
    page.get_by_role("button", name="Approve the summary").wait_for()
    assert page.locator("#review-content select").count() == 0  # no reason list, no preset reason
    for count, name in enumerate(("Approve the summary", "Refuse: nothing is sent", "Refer to the review board"), 1):
        page.get_by_role("button", name=name).click()
        for _ in range(100):
            if len([1 for path, _ in gate.bodies if "/api/operator/JOB" in path]) >= count:
                break
            page.wait_for_timeout(50)
    sent = [(path.rsplit("/", 1)[-1], json.loads(body)) for path, body in gate.bodies if "/api/operator/JOB" in path]
    assert sent == [("approve", {"stage": 1, "reason": "ROUTINE_APPROVED", "manifest_hash": SHOWN}),
                    ("refuse", {"reason": "REFUSED"}),
                    ("escalate", {"reason": "OPERATOR_DOUBT"})]
    assert page.errors == []


def test_every_decision_on_a_text_names_the_package_the_page_shows(browser):
    """0.7 security review, finding 4: "Not personal", "Replace it" and Undo send the hash of the package on screen, as
    the approvals do (test_l12); a refusal because the package changed is shown with what to do."""
    from themis_shield.web.reasons import next_steps
    settled = {**POINT, "id": "pt-0123456789ac", "number": 2, "undo": True, "resolution": {
        "action": "not-personal", "category": None, "by": "synthetic-operator", "at": "2026-10-22T09:00:00Z"}}
    job = {**REVIEW_JOB, "review": {**REVIEW_JOB["review"], "points": [POINT, settled], "total": 2}}
    base = f"/api/operator/{job['job_id']}/points"
    refusals = {("POST", f"{base}/{point}"): (409, "PACKAGE_NOT_SHOWN") for point in (
        f"{POINT['id']}/not-personal", f"{POINT['id']}/replace", f"{settled['id']}/undo")}
    gate = FakeGate(status=status_body("operator"), queue=[job], health_status=401, next_steps=next_steps(), errors=refusals)
    page = open_page(browser, gate)
    page.locator("#operator-queue").get_by_role("button", name="Review").click()
    page.locator(".review-point").first.wait_for()
    for name in ("Not personal: leave it", "Undo"):
        page.get_by_role("button", name=name, exact=True).click()
        page.locator("#error .reason-code").get_by_text("Code PACKAGE_NOT_SHOWN").wait_for()
        assert "What to do: " + next_steps()["PACKAGE_NOT_SHOWN"] in page.locator("#error").inner_text()
    page.get_by_role("button", name="Replace it").click()
    page.get_by_role("button", name="Confirm replacement").click()
    for _ in range(100):
        sent = {path.rsplit("/", 1)[-1]: json.loads(body) for path, body in gate.bodies if path.startswith(base)}
        if len(sent) == 3:
            break
        page.wait_for_timeout(50)
    assert sent == {
        "not-personal": {"manifest_hash": SHOWN}, "undo": {"manifest_hash": SHOWN},
        "replace": {"start": POINT["start"], "end": POINT["end"], "category": "person", "manifest_hash": SHOWN},
    }
    assert page.errors == []


def test_an_operator_can_withdraw_an_unused_approval_from_the_jobs_screen(browser):
    """0.7 security review, finding 10: the button is there for the Operator's session (alone or beside the
    requester's) on an Approved job only, asks first, and says so when the gate answers that the approval was used."""
    from themis_shield.web.reasons import next_steps
    approved = {**QUEUE_JOB, "job_id": "JOB-2026-0007", "status": "Approved", "stage1": "approved", "stage2": "approved"}
    path = f"/api/operator/{approved['job_id']}/withdraw-approval"
    requester = open_page(browser, FakeGate(status=status_body("client", roles=["client"]), jobs=[approved]))
    requester.locator('[data-screen="jobs"]').click()
    requester.locator("#jobs-list .row").first.wait_for()
    assert requester.get_by_role("button", name="Withdraw the approval").count() == 0
    for status in (status_body("operator"), status_body("client", roles=["client", "operator"])):
        gate = FakeGate(status=status, jobs=[QUEUE_JOB, approved], next_steps=next_steps(),
                        errors={("POST", path): (409, "APPROVAL_USED")})
        page = open_page(browser, gate)
        page.locator('[data-screen="jobs"]').click()
        page.locator("#jobs-list .row").first.wait_for()
        button = page.get_by_role("button", name="Withdraw the approval")
        assert button.count() == 1
        page.once("dialog", lambda dialog: dialog.dismiss())
        button.click()
        assert ("POST", path) not in gate.calls
        page.once("dialog", lambda dialog: dialog.accept())
        button.click()
        page.locator("#error .reason-code").get_by_text("Code APPROVAL_USED").wait_for()
        assert "What to do: " + next_steps()["APPROVAL_USED"] in page.locator("#error").inner_text()
        assert ("POST", path) in gate.calls and page.errors == []


REAL_CONFIG = """
stray_setting = "synthetic"

[gate]
synthetic_only = true
requester_identity = "synthetic-requester"
operator_console_enabled = true
operator_console_enable = "a misspelt synthetic key"

[detection]
tracer_artefact_manifest_id = "synthetic-rehearsal"
finder_prompt = "v2"

[tripwire]
before_human = true
"""


def real_status(tmp_path, role="client"):
    """GET /api/status from the real app (web/app.py and web/status.py) over test doubles, as tests/test_web_status.py
    builds it: the real router harness, a real configuration record, a fixed OCR answer. Review L10."""
    import asyncio
    import httpx
    from router_fakes import harness
    from themis_shield.web import status as status_sources
    from themis_shield.web.app import create_app

    path = tmp_path / "local.toml"
    path.write_text(REAL_CONFIG, encoding="utf-8")
    facts = status_sources.confirm_config(status_sources.capture_config(path), path)
    h = harness(tmp_path)
    h.router.operator_console_enabled = True
    h.router.operator_identity = "synthetic-operator"
    ocr = {"available": False, "reason": "ocr-models-missing", "setting": "auto", "gate_process": "cpu",
           "pdf_child": "cpu"}
    app = create_app(h.router, token="synthetic-client-token", operator_token="synthetic-operator-token",
                     config_facts=facts, ocr_source=lambda: dict(ocr))
    token = "synthetic-client-token" if role == "client" else "synthetic-operator-token"

    async def fetch():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)), base_url=ORIGIN,
            headers={"Authorization": "Bearer " + token},
        ) as client:
            return (await client.get("/api/status")).json()

    from concurrent.futures import ThreadPoolExecutor
    try:
        # Playwright's sync API keeps an event loop in this thread, so the app is asked from another thread.
        with ThreadPoolExecutor(1) as pool:
            return pool.submit(asyncio.run, fetch()).result()
    finally:
        h.cloud.close()


def test_l10_the_page_renders_the_real_status_shape(browser, tmp_path):
    """Review L10: the fake gate serves the real GET /api/status body (roles, unavailable, enabled, maintenance,
    unlisted_keys present), so the page is checked against the shape the server actually sends."""
    from themis_shield.web.reasons import next_steps
    body = real_status(tmp_path)
    assert {"roles", "unavailable"} <= set(body) and "maintenance" in body["detection"]
    assert "enabled" in body["stores"]["known_miss"] and body["config"]["unlisted_keys"]
    page = open_page(browser, FakeGate(status=body, next_steps=next_steps()))
    assert page.locator("#role-title").inner_text() == "You are the requester"
    assert "Signed in with a token" in page.locator("#role-session").inner_text()
    machine = page.locator("#ov-machine").inner_text()
    assert "No check running" in machine and "Fast finder" in machine
    assert "OCR model files are missing" in machine  # the OCR reason through its reason block
    gate_text = page.locator("#ov-gate").inner_text()
    assert "Vault: not available" in gate_text and "Previously missed details: off" in gate_text
    assert "TRIPWIRE" not in gate_text or "deprecated" in gate_text
    # [tripwire] before_human = true in the real record: the held sentence says the double-check has read the text.
    assert "already been read by the cloud double-check" in page.locator("#ov-waiting-hint").inner_text()
    page.locator('[data-screen="settings"]').click()
    config = page.locator("#config-in-force").inner_text()
    assert "[gate]" in config and "[tripwire]" in config
    assert "1 setting in [gate] is not read by the gate" in config
    assert "1 setting outside every table is not read by the gate" in config
    assert "a misspelt synthetic key" not in config and "stray_setting" not in config
    assert page.errors == []


def test_l10_an_operator_session_from_the_real_status_lands_on_the_queue(browser, tmp_path):
    body = real_status(tmp_path, role="operator")
    assert body["role"] == "operator" and body["roles"] == ["operator"]
    page = open_page(browser, FakeGate(status=body, health_status=401))
    page.locator("#screen-queue").wait_for(state="visible")
    assert page.locator("#role-title").inner_text() == "You are the Operator"
    assert page.errors == []
