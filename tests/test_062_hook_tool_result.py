"""PostToolUse always has an answer that replaces the tool result and ends the turn, whatever arrived or went wrong.

After a hook that only fails, the model gets the result as the tool wrote it. Ending the turn without a replacement keeps
it from the model for that turn only: it stays in the conversation and goes out with the next prompt (both seen with the
real client). Invented values.
"""

import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from themis_shield.hooks import __main__ as command
from themis_shield.hooks.client import HookClient
from themis_shield.hooks.protocol import response_for, tool_output
from themis_shield.hooks.withheld import UNCHECKED_OUTPUT_MESSAGE, WITHHELD, blanked, tool_withheld

from test_hooks_live import SESSION, active, cli, live  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("au_pspf_markings")

ROOT = Path(__file__).resolve().parents[1]
NAME = "Mara Lindahl"


def read_result(content=NAME, **extra):
    return {"type": "text", "file": {
        "filePath": "a.txt", "content": content, "numLines": 1, "startLine": 1, "totalLines": 1, **extra,
    }}


def unreachable(*args):
    raise OSError("SYNTHETIC_PRIVATE_ERROR")


def answer(raw, *, exchange=unreachable):
    """The hook command's answer to this input, checked for the parts every such answer has."""
    output, error = io.StringIO(), io.StringIO()
    code = command.main(
        ["PostToolUse"], stdin=io.StringIO(raw), stdout=output, stderr=error, client=HookClient(exchange=exchange),
    )
    return checked(code, output.getvalue(), error.getvalue())


def checked(code, output, error=""):
    assert code == 0 and "Lindahl" not in output + error and "SYNTHETIC_PRIVATE_ERROR" not in output + error
    assert output.count("\n") == 1
    reply = json.loads(output)
    assert reply["continue"] is False and reply["decision"] == "block"
    assert reply["reason"] == reply["stopReason"] == UNCHECKED_OUTPUT_MESSAGE
    assert reply["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    return reply["hookSpecificOutput"]["updatedToolOutput"]


def payload(tool="Read", result=None, **fields):
    return json.dumps({
        "session_id": SESSION, "hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": {},
        "tool_response": read_result() if result is None else result, **fields,
    })


ARRIVED = {
    "the gate is down": payload(),
    "another shape": payload(result={"content": NAME}),
    "a text instead of a shape": payload(result=NAME),
    "a documented field that says the text is not the file's": payload(result=read_result(notText="not_utf8")),
    "an undocumented field": payload(result=read_result(somethingNew=NAME)),
    "over the size limit": payload(result=read_result(NAME * 200_000)),
    "another event's name": payload(hook_event_name="PostToolUseFailure"),
    "no session": json.dumps({"tool_name": "Read", "tool_response": read_result()}),
    "a session name that is refused": payload(session_id="con"),
    "a duplicate key": payload()[:-1] + ', "tool_name": "Read"}',
    "a number JSON does not have": payload()[:-1] + ', "x": NaN}',
    "not an object": json.dumps([NAME]),
    "not JSON": payload()[:-20],
    "nothing": "",
    "no tool name": json.dumps({"session_id": SESSION, "tool_response": read_result()}),
    "a tool name that is no text": json.dumps({"tool_name": [NAME], "tool_response": read_result()}),
    "nested too deep": payload(result="@").replace('"@"', "[" * 5000 + json.dumps(NAME) + "]" * 5000),
}


@pytest.mark.parametrize("case", sorted(ARRIVED))
def test_every_input_is_answered_with_a_replacement_in_the_shape_of_read(case):
    assert tool_output("Read", answer(ARRIVED[case]))["file"]["content"] == WITHHELD


@pytest.mark.parametrize("failure", [RuntimeError, ImportError, MemoryError, RecursionError, KeyboardInterrupt, SystemExit])
def test_every_failure_on_the_way_is_answered(monkeypatch, failure):
    from themis_shield.hooks import claude_code_hooks

    def broken(*args, **kwargs):
        raise failure(NAME)

    monkeypatch.setattr(claude_code_hooks, "post_tool_use", broken)
    assert tool_output("Read", answer(payload()))


@pytest.mark.parametrize("failure", [KeyboardInterrupt, SystemExit])
def test_on_the_other_events_an_interrupt_is_still_an_interrupt(monkeypatch, failure):
    from themis_shield.hooks import claude_code_hooks

    def broken(*args, **kwargs):
        raise failure

    monkeypatch.setattr(claude_code_hooks, "pre_tool_use", broken)
    with pytest.raises(failure):
        command.main(["PreToolUse"], stdin=io.StringIO("{}"), stdout=io.StringIO(), stderr=io.StringIO())


def process(raw, blocked=(), event="PostToolUse"):
    """The command as Claude Code starts it, with modules that cannot be loaded."""
    script = (
        f"import sys\nfor name in {tuple(blocked)!r}: sys.modules[name] = None\n"
        f"sys.argv = ['hooks', {event!r}]\nimport runpy\nrunpy.run_module('themis_shield.hooks', run_name='__main__')\n"
    )
    return subprocess.run(
        [sys.executable, "-c", script], input=raw, capture_output=True, cwd=ROOT, timeout=60,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )


@pytest.mark.parametrize("module", [
    "httpx", "_ssl", "_socket", "_ctypes", "_hashlib", "unicodedata", "themis_shield.config",
    "themis_shield.cloud.openai_compat", "themis_shield.hooks.protocol", "themis_shield.hooks.client",
])
def test_a_library_that_cannot_be_loaded_is_answered_too(module):
    result = process(payload().encode(), [module])
    assert tool_output("Read", checked(result.returncode, result.stdout.decode("utf-8"), result.stderr.decode("utf-8")))


@pytest.mark.parametrize("event", ["UserPromptSubmit", "PreToolUse"])
def test_on_the_events_that_can_block_it_is_a_failure_exit(event):
    result = process(b'{"session_id":"synthetic","prompt":"x","tool_name":"Read","tool_input":{}}', ["httpx"], event)
    assert result.returncode == 1 and result.stdout == b""


def test_input_that_is_not_utf8_is_answered():
    result = process(payload().encode()[:-2] + b"\xff\xfe}")
    assert tool_output("Read", checked(result.returncode, result.stdout.decode("utf-8")))


@pytest.mark.parametrize("tool,result,blank", [
    ("mcp__server__lookup", [{"type": "text", "text": NAME}], WITHHELD),
    ("Bash", {"stdout": NAME, "stderr": "", "interrupted": False, "isImage": False, "noOutputExpected": True}, None),
    ("Glob", {"filenames": [NAME], "numFiles": 1, "durationMs": 3, "truncated": False, "totalMatches": 1}, None),
    ("Edit", {"filePath": NAME, "oldString": NAME, "structuredPatch": [{"lines": [NAME]}], "userModified": True},
     {"filePath": WITHHELD, "oldString": WITHHELD, "structuredPatch": [], "userModified": False}),
    ("Write", {"type": "create", "content": NAME, "originalFile": None, "size": 12},
     {"type": "create", "content": WITHHELD, "originalFile": None, "size": 0}),
    ("Unlisted", {NAME: 1, "type": NAME, "status": "Lindahl", "kind": "x" * 40},
     {"type": WITHHELD, "status": WITHHELD, "kind": WITHHELD}),
    ("Unlisted", NAME, WITHHELD),
])
def test_another_tool_gets_its_own_shape_without_the_content(tool, result, blank):
    replacement = answer(payload(tool, result))
    assert replacement == blank if blank is not None else tool_output(tool, replacement)
    assert blanked(replacement) == replacement or tool in ("Bash", "Glob")
    assert response_for("PostToolUse", tool_withheld(tool, "why", result), tool=tool)


def test_a_reply_that_leaves_content_in_the_replacement_is_refused():
    reply = tool_withheld("Edit", "why", {"filePath": "a"})
    reply["hookSpecificOutput"]["updatedToolOutput"]["filePath"] = NAME
    for broken in (reply, tool_withheld("Edit", "why")):
        with pytest.raises(ValueError):
            response_for("PostToolUse", broken, tool="Edit")


@pytest.mark.parametrize("cut", [True, False])
def test_a_long_file_that_claude_code_cut_is_checked_like_any_other(live, cut):
    active(live)
    result = read_result(f"Notes about {NAME}.", truncatedByTokenCap=cut)
    code, reply, _ = cli(live, "PostToolUse", tool_name="Read", tool_response=result)
    output = reply["hookSpecificOutput"]["updatedToolOutput"]
    assert code == 0 and "continue" not in reply and output["file"]["truncatedByTokenCap"] is cut
    assert "Lindahl" not in output["file"]["content"] and "⟦P:" in output["file"]["content"]
    # and the session goes on
    assert cli(live, "UserPromptSubmit", prompt="What is a retention schedule?")[1] == {}


@pytest.mark.parametrize("value", [1, "true", None, NAME])
def test_the_cut_mark_has_to_be_true_or_false(value):
    with pytest.raises(ValueError):
        tool_output("Read", read_result(truncatedByTokenCap=value))
