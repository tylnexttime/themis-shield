"""Candidate 0.6: the shipped default stays the Gemma pair with prompt v2 and the empty-finder hold; the Qwen4 pair and
prompt v3.1 are selectable by configuration only (profiles/catalogue/qwen4-pair.json, [detection] finder_prompt)."""

from __future__ import annotations

import hashlib
from pathlib import Path
import tomllib

import pytest

from themis_shield.detectors import llm_finder
from themis_shield.detectors.settings import DEFAULT_DETECTION_FIXES, OPT_IN_DETECTION_FIXES
from themis_shield.inference.llamacpp import engine_extra_args
from themis_shield.integration import configure_finder_prompt, runtime_settings
from themis_shield.profiles import load_profile_json, profile_path
from themis_shield.runtime.catalogue import Catalogue

ROOT = Path(__file__).resolve().parents[1]
# sha256 of v3_system_prompt() at d0c12ac (feat/finder-prompt-v3, FROZEN 06/12/2026): the text measured on held-out
# split S. Any change to v3 is a new prompt version, not an edit of this one.
V3_1_SHA256 = "4235d31ab69e6c9e5216fbb9d27f06364b48ea331ec9d810459b17dadd1f540a"
# sha256 of v2_system_prompt() as shipped in 0.5.1 (main d37cf69): the default must not drift either.
V2_SHA256 = "e83b540833cbd2c50f55caf071d38bc9068f9dd8c8c4e3858fcf45085744513d"


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.delenv("THEMIS_PROFILES_DIR", raising=False)
    llm_finder.configure_finder(context=llm_finder.DEFAULT_FINDER_CONTEXT, prompt_version=None, do_not_flag=None)
    yield
    llm_finder.configure_finder(context=llm_finder.DEFAULT_FINDER_CONTEXT, prompt_version=None, do_not_flag=None)


def test_prompt_texts_are_pinned():
    assert hashlib.sha256(llm_finder.v3_system_prompt().encode()).hexdigest() == V3_1_SHA256
    assert hashlib.sha256(llm_finder.v2_system_prompt().encode()).hexdigest() == V2_SHA256


def test_default_prompt_is_v2_when_nothing_is_configured():
    assert llm_finder.DEFAULT_PROMPT_VERSION == "v2"
    assert configure_finder_prompt({}, None)["prompt_version"] == "v2"
    assert configure_finder_prompt({"detection": {"finder_prompt": ""}}, None)["prompt_version"] == "v2"
    example = tomllib.loads((ROOT / "config" / "themis.example.toml").read_text(encoding="utf-8"))
    assert example["detection"]["finder_prompt"] == "v2"
    assert example["runtime"]["catalogue"] == ""


def test_v3_is_selectable_by_configuration():
    assert configure_finder_prompt({"detection": {"finder_prompt": "v3"}}, None)["prompt_version"] == "v3"
    (system, _user) = llm_finder.render_messages("Some text.")
    assert system["content"] == llm_finder.v3_system_prompt()


def test_empty_finder_hold_stays_on_by_default():
    assert "empty-finder-substitute" in OPT_IN_DETECTION_FIXES
    assert "empty-finder-substitute" not in DEFAULT_DETECTION_FIXES


def test_builtin_catalogue_is_still_the_gemma_pair():
    catalogue = Catalogue()
    fast, thorough = catalogue.get("gemma4-e4b"), catalogue.get("gemma4-26b-a4b")
    assert "qwen" not in fast.file.lower() and "gemma" in fast.file.lower()
    assert thorough.file == "gemma-4-26B-A4B-it-UD-IQ3_XXS.gguf"
    assert fast.engine_path is None and thorough.engine_path is None


def test_qwen4_pair_profile_loads_and_is_opt_in():
    catalogue = Catalogue.load(profile_path("catalogue", "qwen4-pair"))
    fast, thorough = catalogue.get("gemma4-e4b"), catalogue.get("gemma4-26b-a4b")
    assert fast.file.startswith("qwen4/Qwen4-35B-A3B") and fast.mode == "mmap" and not fast.variants
    assert thorough.mode == "mmap" and not thorough.variants
    assert fast.engine_path == thorough.engine_path == "engine-b12994/llama-server.exe"
    assert not fast.measured and not thorough.measured
    settings = runtime_settings({"runtime": {"catalogue": "qwen4-pair"}})
    assert settings.catalogue_file == profile_path("catalogue", "qwen4-pair")
    assert runtime_settings({}).catalogue_file is None


def test_the_mtp_flags_the_profile_suggests_pass_the_allow_list():
    comment = load_profile_json("catalogue", "qwen4-pair")["models"][1]["comment"]
    assert '"--spec-type", "draft-mtp", "--spec-draft-n-max", "2"' in comment
    assert engine_extra_args(["--spec-type", "draft-mtp", "--spec-draft-n-max", "2"]) == [
        "--spec-type", "draft-mtp", "--spec-draft-n-max", "2"]
