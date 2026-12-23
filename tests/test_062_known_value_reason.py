"""A package that still holds a known value is refused with a reason of its own and a next step, and a value too short for
the added readings does not refuse ordinary text. Invented values."""

from dataclasses import replace
import json

import pytest

from themis_shield.cloud.openai_compat import CloudFailure, KnownValueInText, canonical, verify_json
from themis_shield.substitute import KnownOriginals, OriginalLeakError, verify_no_originals
from themis_shield.web.reasons import catalogue, next_steps

from router_fakes import harness, request

NAME = "Zoë Lindahl"


class Finder:
    def chat_json(self, role, messages, schema, max_tokens):
        text = "\n".join(message["content"] for message in messages)
        return {"entities": [{"label": "PERSON", "value": NAME}] if NAME in text else []}


@pytest.fixture
def gate(tmp_path):
    h = harness(tmp_path)
    h.router.targets = replace(h.router.targets, llm_client=Finder())
    yield h
    h.cloud.close()


def send(h, messages):
    response = h.router.handle(request(messages=messages))
    if response.route == "held":
        h.register.approve(response.job_id)
        response = h.router.handle(request(messages=messages))
    return response


def user(text):
    return {"role": "user", "content": text}


def test_a_known_value_in_another_form_is_refused_with_its_own_reason(gate):
    first = user(f"{NAME} asks for her roster.")
    answer = send(gate, [first])
    history = [first, {"role": "assistant", "content": answer.body["choices"][0]["message"]["content"]}]
    export = user("The export says " + json.dumps({"name": NAME, "shift": "Monday"}))
    sent = len(gate.fake.requests)

    refused = send(gate, [*history, export])
    assert (refused.route, refused.reason, refused.status) == ("blocked", "KNOWN_VALUE_IN_TEXT", 200)
    assert "Lindahl" not in json.dumps(refused.body) and "Zo" not in json.dumps(refused.body)
    # As long as that text is in the conversation; without it the work goes on.
    assert send(gate, [*history, export, user("Which days?")]).reason == "KNOWN_VALUE_IN_TEXT"
    assert len(gate.fake.requests) == sent
    assert send(gate, [*history, user("Which days?")]).route == "cloud-tokenised"


def test_the_reason_has_a_text_and_a_next_step():
    assert "earlier" in catalogue()["KNOWN_VALUE_IN_TEXT"]
    assert "new conversation" in next_steps()["KNOWN_VALUE_IN_TEXT"]


def test_the_refusal_is_both_a_leak_and_a_failure_with_a_code():
    with pytest.raises(KnownValueInText) as caught:
        verify_json(canonical({"content": f"for {NAME}"}), (NAME,))
    assert isinstance(caught.value, OriginalLeakError) and isinstance(caught.value, CloudFailure)
    assert str(caught.value) == caught.value.code == "KNOWN_VALUE_IN_TEXT"


@pytest.mark.parametrize("original,text", [
    ("A\\n", "a harmless note"), ("M\\t", "some text"), ("x\u200b", "an extra box"), ("Li\u00adn", "a line of text"),
    ("1\\/2", "about 1/2 cup"), ("❤\ufe0f", "I ❤ this"), ("ed", "C:\\new\\red-ink.txt".replace("ed", "e\u200bd")),
])
def test_a_value_with_fewer_than_four_letters_or_digits_gets_the_present_comparison_only(original, text):
    assert verify_no_originals(text, [original]) is True
    with pytest.raises(OriginalLeakError):
        verify_no_originals(f"{text} {original}", [original])


def test_the_rule_is_about_the_value_not_about_the_others():
    known = KnownOriginals(["A\\n", NAME])
    known.check("a harmless note")
    with pytest.raises(OriginalLeakError):
        known.check("a note for Zoe\u0308 Lin\u200bdahl")
