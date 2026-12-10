"""The opt-in per-slot finder prompt version ([detection] finder_prompt_by_slot, configure_finder(prompt_by_slot=...)).

Default unchanged (every finder call hashed against values recorded at the base commit 4465f3e), the mixed
arrangement sends each slot exactly its single-version prompt, unknown slots and versions fail closed, and the run
records say what each slot used. No model, no server.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tomllib

import pytest

from themis_shield import vetting
from themis_shield.detectors import llm_finder
from themis_shield.detectors.contracts import Status
from themis_shield.detectors.llm_finder import FinderModel, LLMFinder
from themis_shield.integration import configure_finder_prompt
from themis_shield.startup import classify

from test_finder_pair_choice import V2_SHA256, V3_1_SHA256

ROOT = Path(__file__).resolve().parents[1]
FAST, THOROUGH = "gemma4-e4b", "gemma4-26b-a4b"
TEXT = "Synthetic note: Alex Example rang the front desk on 01/02/2026 about the parking permit."
# sha256 of json.dumps({"model", "messages", "schema", "max_tokens"}, sort_keys=True) for the one finder call each
# slot makes on TEXT, default context and do-not-flag list, recorded at 4465f3e (before the per-slot setting existed)
# with a fake client; the script is kept with the work notes (candidate-0.6/slot-prompt/baseline_hashes.py).
BASELINE = {
    ("v2", FAST): "03c4243a20022f61af991f80aab71cd9ffa80debe849f7625a78c5b0c3c31411",
    ("v2", THOROUGH): "b724cbe07d9a6c45370acd0c1eb47c999d4f5167031c54a5a93930c7c9237680",
    ("v3", FAST): "2d522ce01812df685028face9432ebee267b142936f787819d49b8f806fc425a",
    ("v3", THOROUGH): "02e01a64596ea00c6fa952a27cf3ae71ff77e8af4db47465d76e723f8d637d23",
}


@pytest.fixture(autouse=True)
def _reset():
    llm_finder.configure_finder(context=llm_finder.DEFAULT_FINDER_CONTEXT, prompt_version=None, do_not_flag=None)
    yield
    llm_finder.configure_finder(context=llm_finder.DEFAULT_FINDER_CONTEXT, prompt_version=None, do_not_flag=None)


class Recorder:
    def __init__(self):
        self.calls = []

    def chat_json(self, model, messages, schema, max_tokens):
        self.calls.append({"model": model, "messages": messages, "schema": schema, "max_tokens": max_tokens})
        return {"entities": []}


def _call(slot: str) -> dict:
    recorder = Recorder()
    LLMFinder(FinderModel(slot), recorder).detect(TEXT)
    (call,) = recorder.calls
    return call


def _sha(call: dict) -> str:
    return hashlib.sha256(json.dumps(call, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _system_sha(call: dict) -> str:
    return hashlib.sha256(call["messages"][0]["content"].encode("utf-8")).hexdigest()


# ----------------------------------------------------------------------------------------------------------------------
# Default unchanged
# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("version", ["v2", "v3"])
@pytest.mark.parametrize("overrides", [None, {}])
def test_without_an_override_both_slots_send_what_they_sent_before(version, overrides):
    settings = llm_finder.configure_finder(prompt_version=version, prompt_by_slot=overrides)
    assert set(settings) == {"context", "prompt_version", "do_not_flag"}  # the result shape is unchanged too
    for slot in (FAST, THOROUGH):
        assert _sha(_call(slot)) == BASELINE[(version, slot)]
    assert llm_finder.finder_prompt_label() == version and not llm_finder.finder_prompt_overridden()


def test_the_default_is_still_v2_for_both_slots():
    assert configure_finder_prompt({}, None) == {
        "context": llm_finder.DEFAULT_FINDER_CONTEXT, "prompt_version": "v2", "do_not_flag": None}
    for slot in (FAST, THOROUGH):
        assert _sha(_call(slot)) == BASELINE[("v2", slot)]
        assert _system_sha(_call(slot)) == V2_SHA256


# ----------------------------------------------------------------------------------------------------------------------
# The mixed arrangement
# ----------------------------------------------------------------------------------------------------------------------
def test_mixed_sends_the_fast_slot_exactly_v2_and_the_thorough_slot_exactly_v3():
    single = {}
    for version in ("v2", "v3"):
        llm_finder.configure_finder(prompt_version=version)
        single[version] = {slot: _call(slot) for slot in (FAST, THOROUGH)}
    settings = llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={THOROUGH: "v3"})
    assert settings["prompt_by_slot"] == {FAST: "v2", THOROUGH: "v3"}
    fast, thorough = _call(FAST), _call(THOROUGH)
    assert fast == single["v2"][FAST] and thorough == single["v3"][THOROUGH]
    assert _sha(fast) == BASELINE[("v2", FAST)] and _sha(thorough) == BASELINE[("v3", THOROUGH)]
    assert _system_sha(fast) == V2_SHA256 and _system_sha(thorough) == V3_1_SHA256
    assert llm_finder.finder_prompt_label() == llm_finder.MIXED_PROMPT


def test_both_slots_can_be_named_and_the_base_is_then_unused():
    llm_finder.configure_finder(prompt_version="v1", prompt_by_slot={FAST: "v2", THOROUGH: "v3"})
    assert _sha(_call(FAST)) == BASELINE[("v2", FAST)] and _sha(_call(THOROUGH)) == BASELINE[("v3", THOROUGH)]
    assert llm_finder.finder_prompt_version() == "v1"  # the base setting itself is still reported as set


def test_a_v1_slot_gets_the_v1_prompt_schema_and_labels():
    llm_finder.configure_finder(prompt_version="v1")
    v1_fast = _call(FAST)
    llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={FAST: "v1"})
    assert _call(FAST) == v1_fast and _sha(_call(THOROUGH)) == BASELINE[("v2", THOROUGH)]
    assert v1_fast["schema"] == llm_finder.SCHEMA and len(v1_fast["messages"]) == 1


def test_an_override_naming_the_base_version_changes_no_prompt():
    llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={FAST: "v2"})
    for slot in (FAST, THOROUGH):
        assert _sha(_call(slot)) == BASELINE[("v2", slot)]
    assert llm_finder.finder_prompt_label() == "v2" and llm_finder.finder_prompt_overridden()


def test_each_slot_validates_its_answer_against_its_own_labels():
    class Answers:
        def chat_json(self, model, messages, schema, max_tokens):
            return {"entities": [{"label": "INTERNAL_ID", "value": "Alex"}]}  # a v2/v3 label, not a v1 label

    llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={FAST: "v1"})
    with pytest.raises(ValueError):
        LLMFinder(FinderModel.E4B, Answers())._detect(TEXT)
    assert LLMFinder(FinderModel.GEMMA_26B_A4B, Answers())._detect(TEXT).report.status == Status.OK


# ----------------------------------------------------------------------------------------------------------------------
# Fail closed at configuration time
# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("overrides", [
    {"gemma4-e2b": "v2"}, {"fast": "v2"}, {"E4B": "v3"}, {"": "v3"}, {"qwen4-35b-a3b": "v3"},
    {FAST: "v4"}, {FAST: "V2"}, {FAST: ""}, {FAST: 3}, {THOROUGH: None}, {THOROUGH: ["v3"]},
    "v3", ["gemma4-e4b"], 1,
])
def test_unknown_slots_versions_and_shapes_are_refused_and_nothing_is_applied(overrides):
    llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={THOROUGH: "v3"})
    with pytest.raises(ValueError):
        llm_finder.configure_finder(prompt_version="v1", prompt_by_slot=overrides)
    # The refused call changed nothing: the earlier settings stand (no fallback, no half-applied state).
    assert llm_finder.finder_prompt_versions() == {FAST: "v2", THOROUGH: "v3"}
    with pytest.raises(ValueError):
        llm_finder.set_finder_prompt_by_slot(overrides)
    assert llm_finder.finder_prompt_versions() == {FAST: "v2", THOROUGH: "v3"}


@pytest.mark.parametrize("bad, match", [
    ({"do_not_flag": "not a list"}, "invalid finder do-not-flag list"),
    ({"do_not_flag": ["fine", "{brace}"]}, "invalid finder setting"),
    ({"context": "   "}, "invalid finder context"),
    ({"prompt_version": "v4"}, "unknown finder prompt version"),
    ({"prompt_by_slot": {"gemma4-e2b": "v3"}}, "unknown finder slot"),
])
def test_a_refused_configure_finder_call_leaves_every_earlier_setting_in_place(bad, match):
    """Review of a41f0b9, finding 2: before, a bad do-not-flag list was found only after the base version had been
    applied, leaving base v1 with the old override (fast v1, thorough v3): an arrangement nobody configured."""
    before = llm_finder.configure_finder(context="a test lab", prompt_version="v2", do_not_flag=["room numbers"],
                                         prompt_by_slot={THOROUGH: "v3"})
    calls = {slot: _call(slot) for slot in (FAST, THOROUGH)}
    good = {"context": "another lab", "prompt_version": "v1", "do_not_flag": ["desk codes"],
            "prompt_by_slot": {FAST: "v3"}}
    with pytest.raises(ValueError, match=match):
        llm_finder.configure_finder(**{**good, **bad})
    assert llm_finder.finder_prompt_version() == "v2"
    assert llm_finder.finder_prompt_versions() == {FAST: "v2", THOROUGH: "v3"}
    # Same calls (messages carry the context and the do-not-flag list), so nothing at all was applied.
    assert {slot: _call(slot) for slot in (FAST, THOROUGH)} == calls
    assert before["context"] == "a test lab" and before["do_not_flag"] == ("room numbers",)
    assert "a test lab" in calls[FAST]["messages"][0]["content"] + calls[FAST]["messages"][-1]["content"]


def test_set_finder_prompt_alone_keeps_the_override_and_configure_finder_clears_it():
    """Review of a41f0b9, finding 3: the behaviour set_finder_prompt's docstring now states."""
    llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={THOROUGH: "v3"})
    llm_finder.set_finder_prompt("v1")
    assert llm_finder.finder_prompt_versions() == {FAST: "v1", THOROUGH: "v3"}
    assert "does not clear a per-slot override" in llm_finder.set_finder_prompt.__doc__
    llm_finder.configure_finder(prompt_version="v1")
    assert llm_finder.finder_prompt_versions() == {FAST: "v1", THOROUGH: "v1"}


def test_the_error_names_the_known_slots_and_versions():
    with pytest.raises(ValueError, match="gemma4-e4b, gemma4-26b-a4b"):
        llm_finder.check_prompt_by_slot({"gemma4-e2b": "v2"})
    with pytest.raises(ValueError, match="v1, v2, v3"):
        llm_finder.check_prompt_by_slot({FAST: "v4"})
    with pytest.raises(ValueError):
        llm_finder.finder_prompt_version("gemma4-e2b")


def test_a_bad_override_refuses_the_start_as_config_invalid():
    for detection, match in (
        ({"finder_prompt_by_slot": {"gemma4-e2b": "v3"}}, "unknown finder slot 'gemma4-e2b'"),
        ({"finder_prompt_by_slot": {FAST: "v9"}}, f"unknown finder prompt version for slot {FAST}"),
        ({"finder_prompt_by_slot": "v3"}, "invalid finder_prompt_by_slot"),
    ):
        with pytest.raises(ValueError, match=match) as caught:
            configure_finder_prompt({"detection": detection}, None)
        assert classify(caught.value).code == "CONFIG_INVALID"


def _rehearsal_with(tmp_path, line: str) -> Path:
    """The rehearsal example (made buildable in a test, as test_cli_and_config does) with one [detection] line added."""
    from test_cli_and_config import _rehearsal_copy
    path = _rehearsal_copy(tmp_path)
    text = path.read_text(encoding="utf-8")
    anchor = 'finder_prompt = "v2"\n'
    assert text.count(anchor) == 1
    path.write_text(text.replace(anchor, anchor + line + "\n"), encoding="utf-8")
    return path


@pytest.mark.parametrize("line, match", [
    ('finder_prompt_by_slot = { gemma4-e2b = "v3" }', "unknown finder slot"),
    ('finder_prompt_by_slot = { gemma4-26b-a4b = "v9" }', "unknown finder prompt version for slot gemma4-26b-a4b"),
    ('finder_prompt_by_slots = { gemma4-26b-a4b = "v3" }', r"unknown \[detection\] settings"),
    # Pre-release review of 0.6, finding 1: a table name nothing reads (the rest of [detection] falls under it too).
    ('[detections]\nfinder_prompt_by_slot = { gemma4-26b-a4b = "v3" }', "unknown configuration table"),
])
def test_build_router_refuses_a_bad_override_and_the_start_is_config_invalid(tmp_path, monkeypatch, line, match):
    """Review of a41f0b9, finding 5: the refusal through the start path itself (build_router, which `themis serve`
    and `themis vet` call), not only through configure_finder_prompt. Fails if the refusal is removed: the same
    file with a valid line builds (next test)."""
    from themis_shield import startup
    from themis_shield.integration import build_router

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    path = _rehearsal_with(tmp_path, line)
    with pytest.raises(ValueError, match=match):
        build_router(path)
    with pytest.raises(startup.StartupRefused) as refused:
        startup.build(path, build_router)
    assert refused.value.code == "CONFIG_INVALID"
    assert not llm_finder.finder_prompt_overridden()
    assert not (tmp_path / "register.db").exists()  # refused before the register is opened


def test_build_router_applies_a_valid_override(tmp_path, monkeypatch):
    from themis_shield.integration import build_router

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    router = build_router(_rehearsal_with(tmp_path, 'finder_prompt_by_slot = { gemma4-26b-a4b = "v3" }'))
    try:
        assert llm_finder.finder_prompt_versions() == {FAST: "v2", THOROUGH: "v3"}
        assert vetting._finder_configuration(router)["prompt_by_slot"] == {FAST: "v2", THOROUGH: "v3"}
    finally:
        router.cloud.close()
        router.vault.close()
        router.runtime.close()


def test_the_canary_finder_check_sends_each_slot_its_own_version():
    """Review of a41f0b9, finding 6: the canary's finder check under an override (the reviewer checked it by hand).
    Each slot's canary calls equal that slot's calls under its single version, and its system prompt is that
    version's."""
    from themis_shield import canary

    def canary_calls(slot):
        recorder = Recorder()
        canary.check_finder(FinderModel(slot), recorder)
        assert recorder.calls
        return recorder.calls

    single = {}
    for version in ("v2", "v3"):
        llm_finder.configure_finder(prompt_version=version)
        single.update({(version, slot): canary_calls(slot) for slot in (FAST, THOROUGH)})
    assert _system_sha(single[("v2", FAST)][0]) == V2_SHA256 != V3_1_SHA256 == _system_sha(single[("v3", FAST)][0])
    for base, overrides, expected in (("v2", {THOROUGH: "v3"}, {FAST: "v2", THOROUGH: "v3"}),
                                      ("v3", {THOROUGH: "v2"}, {FAST: "v3", THOROUGH: "v2"})):
        llm_finder.configure_finder(prompt_version=base, prompt_by_slot=overrides)
        for slot, version in expected.items():
            calls = canary_calls(slot)
            assert calls == single[(version, slot)]
            assert _system_sha(calls[0]) == {"v2": V2_SHA256, "v3": V3_1_SHA256}[version]


# ----------------------------------------------------------------------------------------------------------------------
# Config parsing
# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    '[detection]\nfinder_prompt = "v2"\nfinder_prompt_by_slot = { gemma4-26b-a4b = "v3" }\n',
    '[detection]\nfinder_prompt = "v2"\n\n[detection.finder_prompt_by_slot]\ngemma4-26b-a4b = "v3"\n',
    '[detection]\nfinder_prompt_by_slot = { gemma4-e4b = "v2", gemma4-26b-a4b = "v3" }\n',
])
def test_the_inline_and_table_forms_parse_to_the_mixed_arrangement(text):
    settings = configure_finder_prompt(tomllib.loads(text), None)
    assert settings["prompt_version"] == "v2" and settings["prompt_by_slot"] == {FAST: "v2", THOROUGH: "v3"}
    assert _sha(_call(FAST)) == BASELINE[("v2", FAST)] and _sha(_call(THOROUGH)) == BASELINE[("v3", THOROUGH)]


def test_an_empty_table_is_no_override():
    settings = configure_finder_prompt(tomllib.loads("[detection]\nfinder_prompt_by_slot = {}\n"), None)
    assert "prompt_by_slot" not in settings and not llm_finder.finder_prompt_overridden()


def test_the_example_config_leaves_it_off_and_its_commented_example_is_valid():
    text = (ROOT / "config" / "themis.example.toml").read_text(encoding="utf-8")
    assert "finder_prompt_by_slot" not in tomllib.loads(text)["detection"]
    (line,) = [line for line in text.splitlines() if line.startswith("# finder_prompt_by_slot = ")]
    settings = configure_finder_prompt(tomllib.loads("[detection]\n" + line[2:] + "\n"), None)
    assert settings["prompt_by_slot"] == {FAST: "v2", THOROUGH: "v3"}


# ----------------------------------------------------------------------------------------------------------------------
# Review of a41f0b9, finding 1: a misspelt or misplaced [detection] key is refused, never ignored
# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, match", [
    # The reviewer's three triggers: one letter too many, the table form misspelt, the key above the [detection] header.
    ('[detection]\nfinder_prompt = "v2"\nfinder_prompt_by_slots = { gemma4-26b-a4b = "v3" }\n',
     r"unknown \[detection\] settings"),
    ('[detection]\nfinder_prompt = "v2"\n\n[detection.finder_prompts_by_slot]\ngemma4-26b-a4b = "v3"\n',
     r"unknown \[detection\] settings"),
    ('finder_prompt_by_slot = { gemma4-26b-a4b = "v3" }\n\n[detection]\nfinder_prompt = "v2"\n',
     r"\[detection\] settings outside the \[detection\] table"),
    # The same for the older keys.
    ('[detection]\nfinder_promt = "v3"\n', r"unknown \[detection\] settings"),
    ('finder_prompt = "v3"\n\n[detection]\n', r"\[detection\] settings outside the \[detection\] table"),
    ('[detection]\nrule_pack = ["core", "au"]\n', r"unknown \[detection\] settings"),
    # finder_prompt = false (and other non-versions) used to give v2 without a word; refused like a bad version.
    ('[detection]\nfinder_prompt = false\n', "unknown finder prompt version"),
    ('[detection]\nfinder_prompt = 0\n', "unknown finder prompt version"),
    ('[detection]\nfinder_prompt = []\n', "unknown finder prompt version"),
    # Pre-release review of 0.6, finding 9: finder_context = false (0, an empty list or table) gave the default
    # context without a word; refused like any other value that is not a phrase.
    ('[detection]\nfinder_context = false\n', "invalid finder context"),
    ('[detection]\nfinder_context = 0\n', "invalid finder context"),
    ('[detection]\nfinder_context = 0.0\n', "invalid finder context"),
    ('[detection]\nfinder_context = []\n', "invalid finder context"),
    ('[detection]\nfinder_context = {}\n', "invalid finder context"),
    ('[detection]\nfinder_context = true\n', "invalid finder context"),
    # Pre-release review of 0.6, finding 1: the six cases that were still accepted (both slots stayed on the default).
    # A table name nothing reads, beside a good [detection]:
    ('[detection]\nfinder_prompt = "v2"\n\n[detections]\nfinder_prompt_by_slot = { gemma4-26b-a4b = "v3" }\n',
     "unknown configuration table"),
    ('[detection]\nfinder_prompt = "v2"\n\n[Detection]\nfinder_prompt_by_slot = { gemma4-26b-a4b = "v3" }\n',
     "unknown configuration table"),
    ('[detection]\nfinder_prompt = "v2"\n\n[detections.finder_prompt_by_slot]\ngemma4-26b-a4b = "v3"\n',
     "unknown configuration table"),
    # The line written under another table the gate reads:
    ('[gate]\nfinder_prompt_by_slot = { gemma4-26b-a4b = "v3" }\n\n[detection]\nfinder_prompt = "v2"\n',
     r"\[detection\] settings outside the \[detection\] table"),
    ('[profiles]\ndir = ""\nfinder_prompt_by_slot = { gemma4-26b-a4b = "v3" }\n\n[detection]\nfinder_prompt = "v2"\n',
     r"\[detection\] settings outside the \[detection\] table"),
    ('[register]\nfinder_prompt_by_slot = { gemma4-26b-a4b = "v3" }\n\n[detection]\nfinder_prompt = "v2"\n',
     r"\[detection\] settings outside the \[detection\] table"),
    # The same for an older key, for an array of tables, and for a table that is simply not the gate's.
    ('[gate]\nfinder_prompt = "v3"\n', r"\[detection\] settings outside the \[detection\] table"),
    ('[register.finder_prompt_by_slot]\ngemma4-26b-a4b = "v3"\n',
     r"\[detection\] settings outside the \[detection\] table"),
    ('[[detections]]\nfinder_prompt = "v3"\n', "unknown configuration table"),
    ('[detection]\nfinder_prompt = "v2"\n\n[finder]\nprompt = "v3"\n', "unknown configuration table"),
])
def test_a_misspelt_or_misplaced_detection_key_refuses_and_changes_nothing(text, match):
    llm_finder.configure_finder(prompt_version="v1", prompt_by_slot={FAST: "v3"})
    with pytest.raises(ValueError, match=match):
        configure_finder_prompt(tomllib.loads(text), None)
    assert llm_finder.finder_prompt_version() == "v1"
    assert llm_finder.finder_prompt_versions() == {FAST: "v3", THOROUGH: "v1"}


def test_the_refusal_of_a_table_or_misplaced_key_names_nothing_from_the_file():
    for text in ('[zz_secret_table_name]\nzz_key = "zz-value"\n',
                 '[gate]\nfinder_context = "zz-value"\nzz_key = 1\n'):
        with pytest.raises(ValueError) as caught:
            configure_finder_prompt(tomllib.loads(text), None)
        assert "zz" not in str(caught.value)
        assert classify(caught.value).code == "CONFIG_INVALID"


def test_a_top_level_value_that_is_not_a_table_and_a_known_table_are_left_alone():
    """Only tables are claimed: no behaviour change for a file that worked (a plain top-level key was never read and
    is still not refused unless it is a [detection] key)."""
    from themis_shield.integration import CONFIG_TABLES
    config = {name: {} for name in CONFIG_TABLES}
    config.update({"title": "a note", "numbers": [1, 2], "empty": []})
    assert configure_finder_prompt(config, None)["prompt_version"] == "v2"


@pytest.mark.parametrize("name", ["themis.example.toml", "rehearsal.example.toml"])
def test_every_table_the_example_configs_use_or_document_is_one_the_gate_reads(name):
    import re
    from themis_shield.integration import CONFIG_TABLES
    text = (ROOT / "config" / name).read_text(encoding="utf-8")
    assert set(tomllib.loads(text)) <= CONFIG_TABLES  # the shipped files hold tables only
    headers = {match.split(".")[0] for match in re.findall(r"(?m)^(?:# )?\[([a-z_.]+)\]\s*$", text)}
    assert {"gate", "detection"} <= headers <= CONFIG_TABLES


def test_an_absent_or_empty_finder_prompt_is_still_the_default():
    for detection in ({}, {"finder_prompt": ""}):
        llm_finder.configure_finder(prompt_version="v3")
        assert configure_finder_prompt({"detection": detection}, None)["prompt_version"] == "v2"


def test_an_absent_or_empty_finder_context_is_still_the_default_and_a_phrase_is_applied():
    for detection in ({}, {"finder_context": ""}):
        llm_finder.configure_finder(context="a test lab")
        assert configure_finder_prompt({"detection": detection}, None)["context"] == llm_finder.DEFAULT_FINDER_CONTEXT
    assert configure_finder_prompt({"detection": {"finder_context": "a test lab"}}, None)["context"] == "a test lab"


def test_a_refused_finder_context_keeps_the_earlier_context():
    llm_finder.configure_finder(context="a test lab")
    with pytest.raises(ValueError, match="invalid finder context") as caught:
        configure_finder_prompt({"detection": {"finder_context": False}}, None)
    assert classify(caught.value).code == "CONFIG_INVALID"
    assert "a test lab" in _call(FAST)["messages"][0]["content"] + _call(FAST)["messages"][-1]["content"]


@pytest.mark.parametrize("name", ["themis.example.toml", "rehearsal.example.toml"])
def test_every_detection_key_the_example_configs_set_or_document_is_allowed(name):
    from themis_shield.integration import DETECTION_KEYS
    text = (ROOT / "config" / name).read_text(encoding="utf-8")
    config = tomllib.loads(text)
    assert set(config["detection"]) <= DETECTION_KEYS
    configure_finder_prompt(config, None)  # the shipped section is accepted as it stands
    # Keys shown only in comments inside [detection] ("# fixes = ...", "# finder_prompt_by_slot = ...").
    section = text.split("\n[detection]\n", 1)[1].split("\n[", 1)[0]
    commented = {line[2:].split(" = ", 1)[0] for line in section.splitlines()
                 if line.startswith("# ") and " = " in line and line[2:].split(" = ", 1)[0].isidentifier()}
    assert commented and commented <= DETECTION_KEYS


# ----------------------------------------------------------------------------------------------------------------------
# Run records (vetting record, method baseline)
# ----------------------------------------------------------------------------------------------------------------------
ROUTER = SimpleNamespace(runtime_settings=SimpleNamespace(catalogue_file=None))


def test_the_vetting_record_is_unchanged_without_an_override():
    assert vetting._finder_configuration(ROUTER) == {"catalogue": "built-in", "prompt": "v2"}
    llm_finder.configure_finder(prompt_version="v3")
    assert vetting._finder_configuration(ROUTER) == {"catalogue": "built-in", "prompt": "v3"}


def test_the_vetting_record_gives_each_slots_version():
    llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={THOROUGH: "v3"})
    assert vetting._finder_configuration(ROUTER) == {
        "catalogue": "built-in", "prompt": "mixed", "prompt_by_slot": {FAST: "v2", THOROUGH: "v3"}}
    llm_finder.configure_finder(prompt_version="v2", prompt_by_slot={FAST: "v3", THOROUGH: "v3"})
    assert vetting._finder_configuration(ROUTER) == {
        "catalogue": "built-in", "prompt": "v3", "prompt_by_slot": {FAST: "v3", THOROUGH: "v3"}}


def test_the_method_baseline_does_not_claim_a_mixed_arrangement_was_evaluated():
    assert "notes" not in vetting.method_baseline("0.5.1", finder={"catalogue": "built-in", "prompt": "v2"})
    mixed = vetting.method_baseline("0.5.1", finder={
        "catalogue": "built-in", "prompt": "mixed", "prompt_by_slot": {FAST: "v2", THOROUGH: "v3"}})
    assert any("no frozen evaluation covers" in note and "gemma4-26b-a4b v3" in note for note in mixed["notes"])
    # Both slots overridden to the evaluated version is the evaluated prompt.
    same = vetting.method_baseline("0.5.1", finder={
        "catalogue": "built-in", "prompt": "v2", "prompt_by_slot": {FAST: "v2", THOROUGH: "v2"}})
    assert "notes" not in same
    # A record whose "prompt" alone looks evaluated is still caught by its per-slot versions.
    hidden = vetting.method_baseline("0.5.1", finder={
        "catalogue": "built-in", "prompt": "v2", "prompt_by_slot": {FAST: "v2", THOROUGH: "v3"}})
    assert hidden["notes"]
