"""Numbers in tool definitions: harmless lists and bounds are let through, an identifier among them is not.

Every number is read by detection. Each was a piece of its own, and the rules for digits read across the blank lines
between pieces, so "1, 3, 50, 10000" was a tax file number; and each bound used up one of the 512 pieces a request may
have. Invented values.
"""

import json
import random

import pytest

from themis_shield.chat_boundary import ChatBoundary
from themis_shield.detectors.rules import RulesDetector

from router_fakes import harness, request

TOOLS = frozenset({"write_local"})
POOL = [0, 1, 2, 3, 5, 10, 12, 15, 20, 24, 25, 30, 48, 50, 60, 64, 90, 100, 120, 128, 180, 200, 250, 256, 300, 365, 400,
        500, 512, 600, 1000, 1024, 2000, 2048, 3600, 4096, 5000, 8192, 10000, 65535, 86400, 100000, 600000, 1000000]
TFN, PHONE = 123456782, 61491570156  # invented; the first passes the checksum


def tool(parameters, name="write_local"):
    return {"type": "function", "function": {"name": name, "description": "Synthetic.", "parameters": parameters}}


def setting(**definition):
    return {"type": "object", "properties": {"value": definition}}


def scanned(parameters):
    return "\n\n".join(item.text for item in ChatBoundary(request("Pick one.", tools=[tool(parameters)]), TOOLS).surfaces)


def found(text):
    return [item.primary_label.value for item in RulesDetector(packs=("core", "au", "intl")).detect(text).findings]


@pytest.mark.parametrize("size", [2, 4, 6, 8, 12])
def test_random_harmless_lists_hold_no_identifier(size):
    rng = random.Random(size)
    for _ in range(400):
        numbers = sorted(rng.sample(POOL, size)) if rng.random() < 0.5 else rng.sample(POOL, size)
        assert found(scanned(setting(type="integer", enum=numbers))) == [], numbers


def test_lists_in_a_list_are_one_piece_too():
    rng = random.Random(3)
    for _ in range(400):
        rows = [rng.sample(POOL, rng.randint(1, 2)) for _ in range(5)]
        assert found(scanned(setting(type="array", items={"type": "array", "items": {"type": "integer"}}, const=rows))) == []
    assert "TFN" in found(scanned(setting(type="array", items={"type": "integer"}, const=[[1], [[TFN]], [3]])))


def test_random_harmless_bounds_hold_no_identifier():
    rng = random.Random(6)
    for _ in range(400):
        properties = {
            f"option_{i}": {"type": "integer", "minimum": rng.choice(POOL[:8]), "maximum": rng.choice(POOL[8:])}
            for i in range(6)
        }
        assert found(scanned({"type": "object", "properties": properties})) == [], properties


@pytest.mark.parametrize("number", [TFN, float(TFN), -TFN, PHONE])
def test_an_identifier_in_a_list_or_a_bound_is_refused(tmp_path, number):
    rng = random.Random(1)
    h = harness(tmp_path)
    try:
        for place in range(4):
            numbers = rng.sample(POOL, 3)
            numbers.insert(place, number)
            for definition in ({"enum": numbers}, {"const": numbers[place]}, {"minimum": 0, "maximum": number},
                               {"minimum": number, "maximum": 10 ** 12}):
                definition["title"] = f"Place {place}"  # the same request again would only find its closed job
                response = h.router.handle(request("Pick one.", tools=[tool(setting(type="number", **definition))]))
                assert (response.route, response.reason) == ("blocked", "PII_IN_PROTOCOL_FIELD"), definition
        assert h.fake.requests == []
    finally:
        h.cloud.close()


def test_the_numbers_of_one_list_and_the_bounds_of_one_setting_are_one_piece_each():
    boundary = ChatBoundary(request("Pick one.", tools=[tool(setting(
        type="array", minItems=1, maxItems=9, items={"type": "integer", "enum": [1, 2.0, 3.5, -4]},
        const=[5, "north", 6, [7, 8], {"size": 9}],
    ))]), TOOLS)
    numbers = [item.text for item in boundary.surfaces if any(c.isdigit() for c in item.text)]
    assert numbers == ["1, 9", "1, 2, 3.5, -4", "5, 6, 7, 8", "9"]
    assert boundary.number_pieces == 4 and not any(item.mutable for item in boundary.surfaces if item.text in numbers)


def test_numbers_in_tool_arguments_are_grouped_the_same_way():
    message = {"role": "assistant", "content": None, "tool_calls": [{"id": "c", "type": "function", "function": {
        "name": "write_local", "arguments": json.dumps({"list": [1, 3, 50, 10000], "one": 7})}}]}
    body = request(tools=[tool(setting(type="string"))])
    body["messages"] += [message, {"role": "tool", "tool_call_id": "c", "content": "done"}]
    texts = [item.text for item in ChatBoundary(body, TOOLS).surfaces if "arguments" in item.path]
    assert texts == ["list", "1, 3, 50, 10000", "one", "7"]


@pytest.mark.parametrize("bounded", [False, True])
def test_bounds_do_not_use_up_the_pieces_of_a_request(bounded):
    names = [f"tool_{number}" for number in range(28)]
    bounds = {"minLength": 1, "maxLength": 200} if bounded else {}
    tools = [tool({"type": "object", "properties": {
        f"p{i}": {"type": "string", "description": "Text.", **bounds} for i in range(8)}}, name) for name in names]
    boundary = ChatBoundary(request("Hi", tools=tools), frozenset(names))
    assert len(boundary.surfaces) - boundary.number_pieces == 1 + 28 * (2 + 8 * 2)
    assert boundary.number_pieces == (28 * 8 if bounded else 0)


def test_the_pieces_of_numbers_have_a_limit_of_their_own():
    lists = {"type": "array", "items": {"type": "object"}, "const": [{"a": 1}] * 5000}
    with pytest.raises(ValueError, match="CONTENT_BOUND"):
        ChatBoundary(request("Pick one.", tools=[tool(setting(**lists))]), TOOLS)
