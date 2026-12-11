"""0.6.1, package B: refusals that say what to do (text and classification only).

Every message here is value-free: it names no value and no name taken from the configuration file. A table is named
only when it is one of the code's fixed table names, and a key only when it is a name from the code's own fixed key
lists. Every planted marker below starts with "zz" so that one substring check finds any echo.
"""

from __future__ import annotations

import tomllib

import pytest

from themis_shield import startup
from themis_shield.dpapi import ProtectionError
from themis_shield.integration import (
    CONFIG_TABLES, check_detection_settings, cloud_settings, configure_legend_settings, configure_markings,
    configure_typed_tier, configure_versions, hooks_policy, runtime_settings,
)
from themis_shield.protectors import PassphraseMismatch, build_protector
from themis_shield.startup import StartupRefused

MARK = "zz"


def _refusal(call) -> StartupRefused:
    with pytest.raises(Exception) as caught:
        call()
    return startup.classify(caught.value)


def _value_free(refusal: StartupRefused) -> str:
    message = refusal.message
    assert MARK not in message.lower() and "\n" not in message
    return message


# ---------------------------------------------------------------------------------------------- classification fixes
@pytest.mark.parametrize("vault", [
    {"protectr_zz": "dpapi"},                                    # a misspelt key
    {"protector": "dpapi", "zz_passphrase_env": "ZZ_SECRET"},    # an extra key beside a good one
])
def test_a_misspelt_vault_key_is_config_invalid_not_a_protector_failure(vault):
    refusal = _refusal(lambda: build_protector(vault))
    assert refusal.code == "CONFIG_INVALID"
    assert "an unknown setting in [vault]" in _value_free(refusal)


@pytest.mark.parametrize("vault", [
    {"protector": "zz-dpapi"},
    {"protector": "auto", "insecure_test_only": "zz-yes"},
    {"protector": "null"},                                       # the null protector needs insecure_test_only = true
])
def test_a_wrong_vault_value_is_config_invalid_and_names_only_the_table(vault):
    refusal = _refusal(lambda: build_protector(vault, platform="nt"))
    assert refusal.code == "CONFIG_INVALID"
    assert "a setting in [vault] has the wrong type or value" in _value_free(refusal)


def test_a_vault_setting_error_is_still_a_protection_error_so_nothing_else_changes():
    with pytest.raises(ProtectionError):
        build_protector({"protectr_zz": "dpapi"})
    # The protector failures that are not a configuration mistake keep their codes.
    assert startup.classify(ProtectionError("DPAPI is only available on Windows")).code == "VAULT_PROTECTOR_UNAVAILABLE"
    assert startup.classify(PassphraseMismatch("vault passphrase does not match")).code == "VAULT_KEY_REJECTED"
    refusal = _refusal(lambda: build_protector({"protector": "passphrase", "passphrase_env": "ZZ_UNSET_VARIABLE"},
                                               platform="posix"))
    assert refusal.code == "VAULT_PROTECTOR_UNAVAILABLE"


def test_an_unknown_time_zone_is_config_invalid_and_does_not_talk_about_gate_keys():
    from themis_shield.timezone import set_business_timezone
    refusal = _refusal(lambda: set_business_timezone("Zz_Nowhere/Zz_Town"))
    assert refusal.code == "CONFIG_INVALID"
    message = _value_free(refusal)
    assert "[register] business_timezone" in message and "THEMIS_BUSINESS_TIMEZONE" in message
    assert "[gate]" not in message and "synthetic_only" not in message


def test_any_other_missing_key_no_longer_claims_it_is_a_gate_key():
    # A KeyError from somewhere other than check_config: the text must not send the person to [gate].
    message = startup.classify(KeyError("zz-key")).message
    assert "[gate]" not in message and MARK not in message
    # check_config's own refusal still names the two [gate] keys it checks.
    refusal = StartupRefused("CONFIG_INCOMPLETE", startup.GATE_KEYS_DETAIL)
    assert "[gate]" in refusal.message and "requester_identity" in refusal.message


def test_check_config_names_the_two_gate_keys_when_they_are_missing(tmp_path):
    path = tmp_path / "gate.toml"
    path.write_text('[cloud]\nmodel = "zz-model"\n', encoding="utf-8")
    with pytest.raises(StartupRefused) as caught:
        startup.check_config(path)
    assert caught.value.code == "CONFIG_INCOMPLETE"
    assert "synthetic_only" in caught.value.message and "requester_identity" in caught.value.message
    assert MARK not in caught.value.message


# ------------------------------------------------------------------------------------------- CONFIG_INVALID says where
@pytest.mark.parametrize("call, where", [
    (lambda: hooks_policy({"hooks": {"zz_key": 1}}), "an unknown setting in [hooks]"),
    (lambda: configure_markings({"markings": {"zz_key": 1}}), "an unknown setting in [markings]"),
    (lambda: configure_versions({"policy": {"zz_key": 1}}), "an unknown setting in [policy]"),
    (lambda: configure_legend_settings({"legend": {"zz_key": 1}}), "an unknown setting in [legend]"),
    (lambda: configure_typed_tier({"typed": {"zz_key": 1}}), "an unknown setting in [typed]"),
    (lambda: runtime_settings({"runtime": {"zz_key": "1"}}), "an unknown setting in [runtime]"),
    # (not "zz_key": a key name holding "key" is refused as a credential-like setting, tested below)
    (lambda: cloud_settings({"cloud": {"zz_setting": "1"}}), "an unknown setting in [cloud]"),
    (lambda: check_detection_settings({"detection": {"zz_key": 1}}), "an unknown setting in [detection]"),
    (lambda: __import__("themis_shield.canary", fromlist=["x"]).canary_settings({"canary": {"zz_key": 1}}),
     "an unknown setting in [canary]"),
])
def test_an_unknown_key_is_refused_naming_its_table_and_never_the_key(call, where):
    refusal = _refusal(call)
    assert refusal.code == "CONFIG_INVALID"
    assert where in _value_free(refusal)


@pytest.mark.parametrize("call, where", [
    (lambda: hooks_policy({"hooks": {"cloud_authorised": "zz-yes"}}), "a setting in [hooks]"),
    (lambda: hooks_policy({"hooks": {"roots": "zz-root"}}), "a setting in [hooks]"),
    (lambda: configure_typed_tier({"typed": {"temperatures": "zz"}}), "a setting in [typed]"),
    (lambda: runtime_settings({"runtime": {"engines_dir": 7}}), "a setting in [runtime]"),
    (lambda: __import__("themis_shield.canary", fromlist=["x"]).canary_settings({"canary": {"enabled": "zz"}}),
     "a setting in [canary]"),
])
def test_a_wrong_value_is_refused_naming_its_table_and_never_the_value(call, where):
    refusal = _refusal(call)
    assert refusal.code == "CONFIG_INVALID"
    assert where + " has the wrong type or value" in _value_free(refusal)


def test_a_credential_written_into_cloud_is_refused_naming_api_key_env():
    refusal = _refusal(lambda: cloud_settings({"cloud": {"zz_api_token": "zz-secret-value"}}))
    assert refusal.code == "CONFIG_INVALID"
    message = _value_free(refusal)
    assert "[cloud]" in message and "api_key_env" in message


def test_an_unknown_key_in_the_cloud_profile_is_told_apart_from_one_in_the_table(tmp_path):
    (tmp_path / "cloud").mkdir()
    (tmp_path / "cloud" / "synthetic.json").write_text('{"zz_setting": 1}', encoding="utf-8")
    config = {"profiles": {"dir": str(tmp_path)}, "cloud": {"profile": "synthetic"}}
    refusal = _refusal(lambda: cloud_settings(config))
    assert refusal.code == "CONFIG_INVALID"
    assert "an unknown setting in the cloud profile named by [cloud] profile" in _value_free(refusal)


def test_an_unknown_table_is_refused_without_its_name():
    refusal = _refusal(lambda: check_detection_settings(tomllib.loads('[zz_secret_table]\nzz_key = "zz"\n')))
    assert refusal.code == "CONFIG_INVALID"
    assert "a table the gate does not read" in _value_free(refusal)


def test_a_known_detection_key_in_the_wrong_table_names_the_key_and_the_table():
    refusal = _refusal(lambda: check_detection_settings(tomllib.loads('[gate]\nfinder_context = "zz-value"\n')))
    assert refusal.code == "CONFIG_INVALID"
    assert "the [detection] setting finder_context is written in [gate]" in _value_free(refusal)


def test_a_known_detection_key_above_every_table_names_the_key_only():
    refusal = _refusal(lambda: check_detection_settings(tomllib.loads('finder_prompt = "zz"\n[gate]\n')))
    assert refusal.code == "CONFIG_INVALID"
    assert "the [detection] setting finder_prompt is written above the first table" in _value_free(refusal)


def test_a_where_that_is_not_one_of_the_fixed_names_is_never_printed():
    """Defence in depth: classify checks the table, kind and key against the code's own lists before printing."""
    error = ValueError("zz")
    error.config_table, error.config_kind, error.config_key = "zz_table", "unknown-setting", None
    assert "where" not in _value_free(startup.classify(error))
    error.config_table, error.config_kind, error.config_key = "gate", "misplaced-setting", "zz_key"
    assert "where" not in _value_free(startup.classify(error))
    error.config_table, error.config_kind, error.config_key = "gate", "zz-kind", None
    assert "where" not in _value_free(startup.classify(error))
    error.config_table, error.config_kind, error.config_key = "zz_table", None, None
    assert "where" not in _value_free(startup.classify(error))
    for table in CONFIG_TABLES:  # every fixed table name can be printed
        error.config_table, error.config_kind = table, "unknown-setting"
        assert f"an unknown setting in [{table}]" in startup.classify(error).message


def test_build_router_refuses_a_misspelt_vault_key_as_config_invalid(tmp_path, monkeypatch):
    """Through the start path itself (`themis serve` calls startup.build(path, build_router))."""
    from test_cli_and_config import _rehearsal_copy
    from themis_shield.integration import build_router

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    path = _rehearsal_copy(tmp_path)
    text = path.read_text(encoding="utf-8")
    assert text.count("insecure_test_only = true\n") == 1
    path.write_text(text.replace("insecure_test_only = true\n", "insecure_test_only = true\nprotectr_zz = 1\n"),
                    encoding="utf-8")
    with pytest.raises(StartupRefused) as refused:
        startup.build(path, build_router)
    assert refused.value.code == "CONFIG_INVALID"
    assert "an unknown setting in [vault]" in _value_free(refused.value)


def test_build_router_refuses_an_unknown_time_zone_as_config_invalid(tmp_path, monkeypatch):
    from test_cli_and_config import _rehearsal_copy
    from themis_shield.integration import build_router

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    path = _rehearsal_copy(tmp_path)
    text = path.read_text(encoding="utf-8")
    assert text.count('business_timezone = "UTC"') == 1
    path.write_text(text.replace('business_timezone = "UTC"', 'business_timezone = "Zz_Nowhere/Zz_Town"'),
                    encoding="utf-8")
    with pytest.raises(StartupRefused) as refused:
        startup.build(path, build_router)
    assert refused.value.code == "CONFIG_INVALID"
    assert "[register] business_timezone" in _value_free(refused.value)
    assert not (tmp_path / "register.db").exists()  # refused before the register is opened, as before


# ------------------------------------------------------------------------------------- CONFIG_UNREADABLE says where
def test_unreadable_toml_gives_the_parser_line_and_column_and_nothing_else(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text('[gate]\nsynthetic_only = true\n[zz_secret\nzz_key = "zz-value"\n', encoding="utf-8")
    with pytest.raises(StartupRefused) as caught:
        startup.check_config(path)
    assert caught.value.code == "CONFIG_UNREADABLE"
    assert "line 3" in _value_free(caught.value)


def test_a_toml_error_whose_parser_message_quotes_the_file_still_prints_only_numbers(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text('[zz_secret_table]\nkey = 1\n[zz_secret_table]\n', encoding="utf-8")
    with pytest.raises(tomllib.TOMLDecodeError) as parsed:
        tomllib.loads(path.read_text(encoding="utf-8"))
    assert MARK in str(parsed.value)  # the parser itself quotes the key: it must not reach the person
    with pytest.raises(StartupRefused) as caught:
        startup.check_config(path)
    assert caught.value.code == "CONFIG_UNREADABLE"
    assert "line 3" in _value_free(caught.value)


def test_load_config_refuses_bad_toml_without_quoting_the_file(tmp_path):
    """`themis vet` prints str(error) of what integration.load_config raises: it must not quote the file either."""
    from themis_shield.integration import load_config

    path = tmp_path / "bad.toml"
    path.write_text('[zz_secret_table]\nkey = 1\n[zz_secret_table]\n', encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        load_config(path)
    assert isinstance(caught.value, tomllib.TOMLDecodeError)  # the same class, so every caller catches it as before
    assert MARK not in str(caught.value) and "line 3" in str(caught.value)


# ---------------------------------------------------------------------------------------- start-up: "What to do:"
# A next step names no value: no angle-bracket or brace placeholder, no format field, no gate placeholder.
PLACEHOLDER_MARKS = ("<", ">", "{", "}", "%s", "%(", "\u27e6", "\u27e7")


def _plain_step(step: str) -> None:
    assert isinstance(step, str) and step.strip() == step and step.endswith(".")
    assert "\n" not in step and not any(mark in step for mark in PLACEHOLDER_MARKS), step
    assert "\u2013" not in step and "\u2014" not in step  # no en or em dash


def test_every_start_up_refusal_has_one_what_to_do_sentence():
    assert set(startup.NEXT_STEPS) == set(startup.REASONS)
    for code, step in startup.NEXT_STEPS.items():
        _plain_step(step)
        for detail in (None, "at line 3, column 1"):
            message = StartupRefused(code, detail).message
            assert message.startswith(f"Themis startup refused [{code}]: {startup.REASONS[code]}")
            assert message.count(" What to do: ") == 1 and message.endswith(" What to do: " + step)
            assert "\n" not in message and (detail is None or f"({detail})" in message)


def test_serve_prints_the_what_to_do_sentence_and_still_exits_2(tmp_path, monkeypatch, capsys):
    from themis_shield.web.__main__ import main as serve

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    with pytest.raises(SystemExit) as caught:
        serve(["--config", str(tmp_path / "absent.toml")])
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert "[CONFIG_MISSING]" in err and "What to do: " + startup.NEXT_STEPS["CONFIG_MISSING"] in err


def test_vet_prints_the_what_to_do_sentence_because_it_prints_str_of_the_refusal():
    refusal = StartupRefused("MODEL_MISSING", "finder.gguf")
    assert str(refusal) == refusal.message and "What to do: " in str(refusal)


# ------------------------------------------------------------------------------------------- the reason catalogue
CLOUD_CODES = (
    "CREDENTIAL_UNAVAILABLE", "CREDENTIAL_IN_PAYLOAD", "CLOUD_HTTP", "CLOUD_TRANSPORT", "CLOUD_PROTOCOL",
    "CLOUD_INCOMPLETE", "CLOUD_REFUSED", "CLOUD_RESPONSE_BOUND", "CLOUD_EVENT_BOUND", "CLOUD_RELEASE_LOCK",
    "CAPTURE_UNAVAILABLE", "UNSUPPORTED_REQUEST", "UNSUPPORTED_TOOL", "INVALID_JOB_ID",
)


def test_every_code_in_the_catalogue_has_plain_one_line_text():
    from themis_shield.web.reasons import catalogue
    for code, text in catalogue().items():
        assert isinstance(text, str) and text.strip() == text and text, code
        assert "\n" not in text and not text.startswith("Technical policy reason:"), code
        assert "\u2013" not in text and "\u2014" not in text, code


def test_the_cloud_failures_and_the_other_codes_without_text_now_have_text():
    """Map 10.1: the 14 cloud failure codes and OUTBOUND_MESSAGES_MISMATCH fell through to the page's unknown-code
    fallback; so did the bare KNOWN_MISS_DEADLINE a known-miss hold or refusal carries (catalogues.gate)."""
    from themis_shield.catalogues.gate import KnownMissSweep  # noqa: F401  (the code's own source of the bare code)
    from themis_shield.web.reasons import catalogue
    reasons = catalogue()
    for code in (*CLOUD_CODES, "OUTBOUND_MESSAGES_MISMATCH", "KNOWN_MISS_DEADLINE"):
        assert code in reasons, code


TRIPWIRE_HELD = ("TRIPWIRE_NOT_CONVERGED", "TRIPWIRE_REVIEW_REQUIRED", "TRIPWIRE_FLAGGED")


def test_held_reasons_say_waiting_for_a_person_and_only_what_is_true_with_the_trip_wire_on():
    """Review H1: with `[tripwire] before_human` on, the cloud double-check reads the de-identified package before any
    person confirms or approves it (router_flow.handle); the after-approval check reads the approved package. So no
    held text may say "nothing was sent", and the static texts of the two approval holds must hold either way."""
    from themis_shield.web.reasons import HELD_CODES, catalogue, next_steps
    reasons, steps = catalogue(), next_steps()
    assert set(TRIPWIRE_HELD) <= set(HELD_CODES)
    assert "OPERATOR_APPROVAL_REQUIRED" in HELD_CODES and "REQUESTER_CONFIRM_REQUIRED" in HELD_CODES
    for code in HELD_CODES:
        text = reasons[code].lower()
        # One held sentence, at the end, starting with the words the page recognises (it then says it once, not twice).
        assert text.count("waiting for a person:") == 1, code
        assert reasons[code].rsplit(" Waiting for a person:", 1)[1], code
        assert "nothing was sent" not in text and "nothing was removed and nothing" not in text, code
    for code in TRIPWIRE_HELD:
        assert "has read" in reasons[code] and "trip-wire" in reasons[code], code
    assert "replaced" in reasons["TRIPWIRE_NOT_CONVERGED"].split("Waiting for a person:")[1]
    for code in ("OPERATOR_APPROVAL_REQUIRED", "REQUESTER_CONFIRM_REQUIRED"):
        assert "nothing has been sent to the cloud answer model" in reasons[code]
        assert "where the cloud double-check (trip-wire) runs before the person" in reasons[code]
    assert reasons["TRIPWIRE_NOT_CONVERGED"].startswith("NOT CONVERGED:")
    # The cloud route's next step no longer promises that an Operator approves before anything is sent.
    assert "before anything is sent" not in steps["ROUTE_CLOUD_PII"]
    assert "trip-wire" in steps["ROUTE_CLOUD_PII"] and "approval" in steps["ROUTE_CLOUD_PII"]


def test_every_code_in_the_catalogue_has_a_next_step_and_none_holds_a_value_placeholder():
    from themis_shield.web.reasons import catalogue, next_steps
    steps, reasons = next_steps(), catalogue()
    assert set(steps) == set(reasons)
    for code, step in steps.items():
        _plain_step(step)
        assert step != reasons[code], code  # what to do, not a repeat of what happened


def test_next_steps_are_fixed_text_that_no_configuration_reaches(tmp_path, monkeypatch):
    """Built from a configuration holding a marker in free-text settings, the route still answers only fixed text."""
    import asyncio
    import httpx
    from test_cli_and_config import _rehearsal_copy
    from themis_shield.integration import build_router
    from themis_shield.web.app import create_app

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    path = _rehearsal_copy(tmp_path)
    text = path.read_text(encoding="utf-8")
    for old, new in (('requester_identity = "', 'requester_identity = "zz-marker-'),
                     ('operator_identity = "', 'operator_identity = "zz-marker-')):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")
    router = build_router(path)
    try:
        assert router.identity.startswith("zz-marker-")

        async def fetch():
            app = create_app(router, token="synthetic-token")
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                base_url="http://127.0.0.1:8742", headers={"Authorization": "Bearer synthetic-token"},
            ) as client:
                return await client.get("/api/reasons")

        response = asyncio.run(fetch())
        assert response.status_code == 200 and MARK not in response.text.lower()
    finally:
        router.cloud.close()
        router.vault.close()
        router.runtime.close()


def test_api_reasons_keeps_reasons_unchanged_and_adds_next_steps(tmp_path):
    import asyncio
    import httpx
    from router_fakes import harness
    from themis_shield.web.app import create_app
    from themis_shield.web.reasons import catalogue, next_steps

    h = harness(tmp_path)

    async def fetch(headers):
        app = create_app(h.router, token="synthetic-token")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8742", headers=headers,
        ) as client:
            return await client.get("/api/reasons")

    try:
        refused = asyncio.run(fetch({}))
        assert refused.status_code == 401  # the credential rule of the route is as before
        body = asyncio.run(fetch({"Authorization": "Bearer synthetic-token"})).json()
        assert set(body) == {"reasons", "next_steps"}
        assert body["reasons"] == catalogue() and all(isinstance(text, str) for text in body["reasons"].values())
        assert body["next_steps"] == next_steps() and set(body["next_steps"]) <= set(body["reasons"])
    finally:
        h.cloud.close()


def test_the_stage_failure_kinds_the_self_test_reports_have_text_and_a_next_step():
    """GET /api/canary reports a failed detector's error_code (detectors.contracts failure_code, the engine's
    stage-timeout); the person meets these words on the self-test panel."""
    from themis_shield.detectors.contracts import _FAILURE_KINDS
    from themis_shield.web.reasons import catalogue, next_steps
    reasons, steps = catalogue(), next_steps()
    for code in ("stage-failed", "stage-timeout", *(code for _, code in _FAILURE_KINDS)):
        assert code in reasons and code in steps, code


def _codes_the_page_can_show():
    """Every code the page can put in a reason block, derived from the code that makes them (review M2): the hold
    points' reasons, the start-up notice codes, the OCR reasons, and every code the server answers a refused request
    with (the page's error banner shows its reason block since review M1)."""
    import ast
    import inspect
    import re
    from pathlib import Path
    from themis_shield.formats import ocr
    from themis_shield.register.review_records import POINT_REASONS as REGISTER_POINT_REASONS
    from themis_shield.startup import config_notices
    from themis_shield.web.reasons import POINT_REASONS
    from themis_shield.web.status import _NOTICE_CODE

    codes = {}
    for code in (*POINT_REASONS, *REGISTER_POINT_REASONS):
        codes[code] = "hold point"
    for line in config_notices({"tripwire": {"enabled": True}}):
        codes[_NOTICE_CODE.search(line).group(1)] = "start-up notice"
    returns = [node.value.value for node in ast.walk(ast.parse(inspect.getsource(ocr.available)))
               if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant) and node.value.value]
    assert len(returns) == 3, returns  # the three reasons OCR can be unavailable
    for code in returns:
        codes[code] = "OCR reason"
    package = Path(__file__).parents[1] / "themis_shield"
    for path in package.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for pattern in (r"\berror\(\s*\"([A-Za-z_:\-]+)\"", r"GateFailure\(\s*\"([A-Za-z_:\-]+)\"",
                        r"CloudFailure\(\s*\"([A-Za-z_:\-]+)\""):
            for match in re.finditer(pattern, source):
                codes.setdefault(match.group(1), f"refusal in {path.name}")
    return codes


def test_every_code_the_page_can_show_has_text_and_a_next_step():
    from themis_shield.web.reasons import catalogue, next_steps
    reasons, steps = catalogue(), next_steps()
    codes = _codes_the_page_can_show()
    for code in ("TRIPWIRE_ENABLED_ALIAS", "TRIPWIRE_UNREPLACED", "ocr-unavailable", "ocr-models-missing",
                 "ocr-models-changed", "GATE_BUSY", "PREVIEW_EXPIRED", "CLOUD_HTTP"):
        assert code in codes, code  # the derivation finds the codes the review named
    missing = sorted(f"{code} ({where})" for code, where in codes.items() if code not in reasons or code not in steps)
    assert missing == []
    from themis_shield.catalogues.gate import TRIPWIRE_ALIAS_TEXT
    assert reasons["TRIPWIRE_ENABLED_ALIAS"] == TRIPWIRE_ALIAS_TEXT


def test_next_steps_name_only_controls_the_page_has():
    """Review L1: a next step names the page's controls by their real labels, in double quotes, and never a control
    the page calls something else or does not have ("stage 1", "the local route", a "Confirm" button, "send again"
    for an approved job, "the laptop", "the trip-wire section")."""
    import re
    from pathlib import Path
    from themis_shield.web.reasons import next_steps
    static = Path(__file__).parents[1] / "themis_shield" / "web" / "static"
    page = (static / "index.html").read_text(encoding="utf-8") + (static / "app.js").read_text(encoding="utf-8")
    quoted = 0
    for code, step in next_steps().items():
        for label in re.findall(r'"([^"]+)"', re.sub(r"`[^`]*`", "", step)):  # a command in backticks is not a label
            quoted += 1
            assert label in page, (code, label)
        lowered = step.lower()
        for wrong in ("local route", "stage 1", "stage 2", "both stages", "trip-wire section", "the laptop",
                      "(not personal, replace", "then confirm", "and confirm it", "confirm or edit"):
            assert wrong not in lowered, (code, wrong)
        assert not lowered.startswith("confirm"), code
        if code in ("ROUTINE_APPROVED", "BOARD_APPROVED", "OPERATOR_APPROVAL_REQUIRED"):
            assert '"Send now"' in step, code
    assert quoted > 40


def test_what_to_do_never_invites_weakening_a_check_and_fits_both_roles():
    """Review L9: the reviewed revision comes first and the plain label is for a rehearsal only; a tool refusal does
    not suggest widening the allowed list as the way past it; the missing-credential step is right for the Operator
    (a new Operator link, never a restart) and for the requester."""
    from themis_shield.web.reasons import next_steps
    steps = next_steps()
    tracer = startup.NEXT_STEPS["TRACER_MANIFEST_PLACEHOLDER"]
    assert tracer.index("revision you reviewed") < tracer.index("plain label")
    assert "rehearsal" in tracer[tracer.index("plain label"):] and " or to a plain label" not in tracer
    assert "allowed_local_tools" not in steps["TOOL_NOT_ALLOWED"]
    assert not steps["TOOL_NOT_ALLOWED"].lower().startswith("ask the maintainer")
    bearer = steps["LOCAL_BEARER_REQUIRED"]
    operator, requester = bearer.split("requester:", 1)
    assert operator.startswith("Operator:") and "--open-operator" in operator
    assert "stop" not in operator.lower() and "restart" not in operator.lower() and "start it" not in operator
    assert "--open" in requester
