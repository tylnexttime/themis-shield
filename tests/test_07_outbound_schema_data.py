"""Every piece of data in a tool schema or in tool-call arguments is read by detection and shown to the Operator.

A schema's ``enum`` and ``const`` were read only when an item was a string, and numbers nowhere. Now each key, string
and number is a surface of its own that cannot be replaced, so a finding in it refuses the request. Invented values.
"""

import json

import pytest

from themis_shield.chat_boundary import ChatBoundary
from themis_shield.detectors.markings import detect_markings, MarkingClass
from themis_shield.inference.json_output import KEYS

from router_fakes import approved_response, harness, request

pytestmark = pytest.mark.usefixtures("au_pspf_markings")

TOOLS = frozenset({"write_local"})
TFN = 123456782  # an invented number that passes the checksum
PHONE = 61491570156


def tools(parameters):
    return [{"type": "function", "function": {"name": "write_local", "parameters": parameters}}]


def prop(**definition):
    return {"type": "object", "properties": {"who": definition}}


def call(arguments):
    return [
        {"role": "user", "content": "Please carry on with the synthetic record."},
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_1", "type": "function", "function": {"name": "write_local", "arguments": arguments},
        }]},
        {"role": "tool", "tool_call_id": "call_1", "content": "done"},
        {"role": "user", "content": "Summarise what was saved."},
    ]


NESTED = {
    "name in an enum object": prop(type="object", enum=[{"full": "Mara Lindahl", "team": "north"}]),
    "name as a key in an enum object": prop(type="object", enum=[{"Mara Lindahl": True}]),
    "name in a list in an enum object": prop(type="object", enum=[{"team": [["Mara Lindahl"]]}]),
    "name in a const list": prop(type="array", items={"type": "string"}, const=["Mara Lindahl"]),
    "name in a const object": prop(type="object", const={"a": {"b": "Mara Lindahl"}}),
    "phone as an integer enum": prop(type="integer", enum=[1, PHONE]),
    "tax file number as an integer const": prop(type="integer", const=TFN),
    "tax file number as a number with a fraction part": prop(type="number", const=float(TFN)),
    "tax file number as a minimum": prop(type="integer", minimum=TFN),
    "tax file number as a maximum": prop(type="integer", maximum=TFN),
    "tax file number as a length": prop(type="string", maxLength=TFN),
    "phone inside an array's items": prop(type="array", items={"type": "integer", "enum": [PHONE]}),
}


@pytest.mark.parametrize("case", sorted(NESTED))
def test_data_nested_in_a_schema_is_refused_and_nothing_is_sent(tmp_path, case):
    h = harness(tmp_path)
    try:
        response = h.router.handle(request("Pick one.", tools=tools(NESTED[case])))
        assert (response.route, response.reason) == ("blocked", "PII_IN_PROTOCOL_FIELD")
        assert h.fake.requests == []
    finally:
        h.cloud.close()


def test_a_marking_nested_in_a_schema_is_read():
    boundary = ChatBoundary(
        request("Pick one.", tools=tools(prop(type="object", enum=[{"note": "PROTECTED"}]))), TOOLS,
    )
    assert max(detect_markings(item.text).classification for item in boundary.surfaces) == MarkingClass.RESTRICTED


def test_every_nested_key_string_and_number_is_a_fixed_surface():
    parameters = prop(
        type="object", enum=[{"a": ["b", 7, 2.5, None, True, {"c": -3}]}], minProperties=None,
    )
    del parameters["properties"]["who"]["minProperties"]
    surfaces = ChatBoundary(request("Pick one.", tools=tools(parameters)), TOOLS).surfaces
    nested = [item for item in surfaces if "enum" in item.path]
    # The numbers of one list are one piece: in pieces of their own, the rules for digits read across them.
    assert [item.text for item in nested] == ["a", "7, 2.5", "b", "c", "-3"]
    assert not any(item.mutable for item in nested)


def test_a_clean_schema_with_data_is_still_sent_unchanged_and_shown_for_review(tmp_path):
    h = harness(tmp_path)
    parameters = prop(type="object", enum=[{"team": "north", "size": 12}, {"team": "south", "size": 9}])
    parameters["properties"]["count"] = {"type": "integer", "minimum": 1, "maximum": 50}
    parameters["required"] = ["who"]
    try:
        body = request("Pick one.", tools=tools(parameters))
        held = h.router.handle(body)
        shown = h.router._reviews[held.job_id].text
        assert all(word in shown for word in ("team", "north", "south", "size", "12", "50"))
        assert approved_response(h, body).route == "cloud-tokenised"
        assert h.fake.requests[-1]["tools"][0]["function"]["parameters"] == parameters
    finally:
        h.cloud.close()


@pytest.mark.parametrize("key", ["default", "examples", "pattern", "$comment", "format", "anyOf", "x-note"])
def test_a_schema_key_the_gate_does_not_know_is_refused(key):
    assert key not in KEYS
    for parameters in (prop(type="string", **{key: "Mara Lindahl"}), {**prop(type="string"), key: ["Mara Lindahl"]}):
        with pytest.raises(ValueError):
            ChatBoundary(request("Pick one.", tools=tools(parameters)), TOOLS)


def test_a_schema_key_accepted_later_would_be_read_not_passed():
    # The refusal above is made in inference/json_output.py. If a key is ever accepted there, its data is still read.
    boundary = ChatBoundary(request("Pick one."), TOOLS)
    before = len(boundary.surfaces)
    boundary.schema(("tools",), {"type": "string", "default": {"full": "Mara Lindahl"}, "examples": [TFN]})
    assert [item.text for item in boundary.surfaces[before:]] == ["full", "Mara Lindahl", str(TFN)]


def test_numbers_in_tool_call_arguments_are_surfaces():
    arguments = json.dumps({"phone": PHONE, "list": [1.5, {"n": TFN}], "whole": float(TFN), "ok": True, "no": None})
    boundary = ChatBoundary(request(messages=call(arguments), tools=tools(prop(type="string"))), TOOLS)
    found = [(item.text, item.mutable) for item in boundary.surfaces if "arguments" in item.path]
    assert found == [
        ("phone", False), (str(PHONE), False), ("list", False), ("1.5", False), ("n", False), (str(TFN), False),
        ("whole", False), (str(TFN), False), ("ok", False), ("no", False),
    ]


@pytest.mark.parametrize("arguments", [{"phone": PHONE}, {"tfn": TFN}, {"tfn": float(TFN)}, {"a": [{"b": TFN}]}])
def test_an_identifier_written_as_a_number_in_arguments_blocks_the_package(tmp_path, arguments):
    from themis_shield.router import GateFailure
    h = harness(tmp_path)
    try:
        boundary = ChatBoundary(
            request(messages=call(json.dumps(arguments)), tools=tools(prop(type="string"))), TOOLS,
        )
        with pytest.raises(GateFailure) as caught:
            h.router._protect(boundary, "synthetic", set())
        assert caught.value.code == "PII_IN_PROTOCOL_FIELD"
    finally:
        h.cloud.close()


def test_data_nested_too_deep_is_refused():
    deep = "x"
    for _ in range(26):
        deep = [deep]
    with pytest.raises(ValueError, match="CONTENT_DEPTH"):
        ChatBoundary(request("Pick one.", tools=tools(prop(type="array", items={"type": "string"}, const=deep))), TOOLS)
