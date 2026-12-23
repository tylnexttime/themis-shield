"""The assistant does not choose what detection reads: a file is read from its first line, or not at all.

A column of licence numbers is found by its heading, a name by the sentence before it. ``offset`` lets the model ask for
the rows without the heading, and the result was then released as it stood. Invented values.
"""

import json

import pytest

from themis_shield.hooks.protocol import WITHHELD

from test_hooks_live import active, cli, live  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("au_pspf_markings")

HEADING = "worker,start,licence\n"
ROW = "W-1,2026-01-05,47227820\n"
PARTIAL = "The gate reads a file from its first line"


def part(path, content, start, total):
    return {"type": "text", "file": {
        "filePath": str(path), "content": content, "numLines": content.count("\n"), "startLine": start,
        "totalLines": total,
    }}


@pytest.fixture
def table(live):
    active(live)
    path = live.workspace / "table.csv"
    path.write_text(HEADING + ROW, encoding="utf-8")
    return path


def post(live, path, content, start):
    code, response, _ = cli(live, "PostToolUse", tool_name="Read", tool_response=part(path, content, start, 2))
    assert code == 0
    return response


def test_a_value_known_by_its_heading_is_replaced_in_the_whole_file(live, table):
    content = post(live, table, HEADING + ROW, 1)["hookSpecificOutput"]["updatedToolOutput"]["file"]["content"]
    assert "47227820" not in content and "licence" in content


def test_the_rows_without_the_heading_are_withheld(live, table):
    response = post(live, table, ROW, 2)
    assert "47227820" not in json.dumps(response)
    assert response["decision"] == "block" and response["continue"] is False and PARTIAL in response["reason"]
    assert response["hookSpecificOutput"]["updatedToolOutput"]["file"]["content"] == WITHHELD


@pytest.mark.parametrize("fields,allowed", [
    ({}, True), ({"offset": 1}, True), ({"limit": 1}, True), ({"offset": 1, "limit": 5}, True),
    ({"offset": 2}, False), ({"offset": 2, "limit": 1}, False),
])
def test_a_read_that_skips_the_start_is_denied_before_it_runs(live, table, fields, allowed):
    code, response, _ = cli(live, "PreToolUse", tool_name="Read", tool_input={"file_path": str(table), **fields})
    assert code == 0
    output = response["hookSpecificOutput"]
    assert output["permissionDecision"] == ("allow" if allowed else "deny")
    assert allowed or PARTIAL in output["permissionDecisionReason"]
