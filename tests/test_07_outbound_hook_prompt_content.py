"""Content that reaches the model beside the prompt text, or although a tool result was refused, on the hooks path.

Claude Code adds a file named with ``@`` and an attached picture to a prompt itself: no hook sees what they hold, so the
gate refuses such a prompt. And ``decision: block`` after a tool ran leaves the original result with the model, so a
refused or unchecked result is answered with a replacement of the tool's own shape. Invented values.
"""

import io
import json
from pathlib import Path

import pytest

from themis_shield.hooks import claude_code_hooks, protocol
from themis_shield.hooks.__main__ import main
from themis_shield.hooks.client import HookClient
from themis_shield.hooks.protocol import (
    ATTACHMENT_MESSAGE, FILE_MENTION_MESSAGE, RESOURCE_MENTION_MESSAGE, UNCHECKED_OUTPUT_MESSAGE,
    UNCHECKED_SESSION_MESSAGE, UNKNOWN_FIELD_MESSAGE, response_for, tool_output, tool_withheld, withheld_output,
)

from test_hooks_live import SESSION, active, cli, live, read_response  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("au_pspf_markings")

VARIABLE = "CLAUDE_CODE_DISABLE_FILE_MENTIONS"
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "claude-code-managed-settings.example.json"


@pytest.fixture(autouse=True)
def no_variable(monkeypatch):
    monkeypatch.delenv(VARIABLE, raising=False)


class Gate:
    """Stands in for the running gate: counts the prompts that reach it and lets each through."""

    def __init__(self):
        self.calls = []

    def call(self, event, body):
        self.calls.append(body)
        return {}


def submit(prompt, **fields):
    gate = Gate()
    response = claude_code_hooks.user_prompt_submit(
        {"session_id": SESSION, "hook_event_name": "UserPromptSubmit", "prompt": prompt, **fields}, client=gate,
    )
    if response:
        assert gate.calls == []  # refused before the gate, its token or the network is used
        assert response["decision"] == "block" and response["suppressOriginalPrompt"] is True
        assert response_for("UserPromptSubmit", response) == response
        return response["reason"]
    assert gate.calls == [{"session_id": SESSION, "prompt": prompt}]
    return None


MENTIONS = [
    "@note.txt", "Summarise @note.txt please", "Read @src/app.py and @docs/a.md", 'Read @"path with spaces/a b.txt"',
    "Read (@note.txt)", "line\n@note.txt", "a, @./notes/", "@C:\\work\\note.txt", "@/home/x/note.txt", "@~/note.txt",
    "ask @alice", "\"@note.txt\"", "mail x@example.org about @note.txt", "見て@note.txt", "a\u200b@note.txt", "+@note.txt",
]


@pytest.mark.parametrize("prompt", MENTIONS)
def test_a_possible_file_mention_is_refused_with_a_next_step(prompt):
    assert submit(prompt) == FILE_MENTION_MESSAGE


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " 1 "])
@pytest.mark.parametrize("prompt", ["Summarise @note.txt please", "@C:\\work\\note.txt"])
def test_with_mentions_turned_off_the_prompt_goes_to_the_gate(monkeypatch, value, prompt):
    monkeypatch.setenv(VARIABLE, value)
    assert submit(prompt) is None


@pytest.mark.parametrize("value", ["", " ", "0", "false", "False", "no", "off", "2", "disabled"])
def test_any_other_value_of_the_variable_counts_as_not_set(monkeypatch, value):
    monkeypatch.setenv(VARIABLE, value)
    assert submit("Summarise @note.txt please") == FILE_MENTION_MESSAGE


@pytest.mark.parametrize("prompt", [
    "Write to mara.lindahl@example.org", "x_@example.org, a-@example.org, a.@example.org, a9@example.org",
    "josé@example.org", "git clone git@host.example:team/repo", "meet @ 5 pm", "price @", "no sign at all",
    "MARA@EXAMPLE.ORG",
])
def test_an_address_or_a_lone_sign_is_not_a_mention(prompt):
    assert submit(prompt) is None


@pytest.mark.parametrize("prompt", [
    "Compare @github:issue://123 with it", "see @docs:file://api/x", '@"docs:file://api/x y"', "@db.main:schema://users",
])
@pytest.mark.parametrize("value", [None, "1"])
def test_an_mcp_resource_is_refused_with_or_without_the_variable(monkeypatch, prompt, value):
    # The variable is documented for files and directories only.
    if value:
        monkeypatch.setenv(VARIABLE, value)
    assert submit(prompt) == RESOURCE_MENTION_MESSAGE


@pytest.mark.parametrize("attachments", [
    [{"type": "image", "media_type": "image/png", "file_path": "C:/x/Mara Lindahl.png"}], [{"type": "document"}], [{}],
    {"type": "image"}, "image", True,
])
def test_an_attachment_is_refused_with_or_without_the_variable(monkeypatch, attachments):
    assert submit("What is this?", attachments=attachments) == ATTACHMENT_MESSAGE
    monkeypatch.setenv(VARIABLE, "1")
    assert submit("What is this?", attachments=attachments) == ATTACHMENT_MESSAGE


@pytest.mark.parametrize("attachments", [[], None])
def test_no_attachment_is_no_reason_to_refuse(attachments):
    assert submit("What is this?", attachments=attachments) is None


@pytest.mark.parametrize("value", [
    "Mara Lindahl has epilepsy", "C:\\work\\note.txt", "x" * 65, ["Mara"], {"text": "Mara"}, [0],
])
def test_an_unknown_field_that_can_hold_content_is_refused(value):
    assert submit("Hello", something_new=value) == UNKNOWN_FIELD_MESSAGE


@pytest.mark.parametrize("value", [None, True, 3, 0.5, "", "default", "v2.1.348", [], {}])
def test_an_unknown_field_that_is_a_plain_flag_is_not(value):
    assert submit("Hello", something_new=value) is None


def test_the_documented_fields_are_known():
    assert submit(
        "Hello", prompt_id="1d569d70-8de1-4167-87de-db917036f7df", transcript_path="C:\\x\\a b.jsonl", cwd="C:\\a b",
        scratchpad_dir="C:\\a b", permission_mode="default", effort={"level": "high"}, model="example[1m]",
        context_window={"context_window_size": 200000}, session_title="A title of several words",
    ) is None


def test_the_messages_are_fixed_and_hold_nothing_of_the_prompt():
    for prompt, fields in (("Read @Lindahl.txt", {}), ("Lindahl", {"attachments": [{"file_path": "Lindahl"}]}),
                           ("Lindahl", {"new": "of Lindahl"}), ("@Lindahl:x", {})):
        assert "Lindahl" not in submit(prompt, **fields)


def test_many_signs_are_read_in_linear_time():
    assert submit("a@" * 200000 + "b") is None
    assert submit("x " + "@" * 200000) == FILE_MENTION_MESSAGE


def test_the_command_refuses_a_mention_with_exit_zero_and_no_gate(monkeypatch):
    output, error = io.StringIO(), io.StringIO()
    code = main(
        ["UserPromptSubmit"], stdin=io.StringIO(json.dumps({"session_id": SESSION, "prompt": "Read @note.txt"})),
        stdout=output, stderr=error, client=Gate(),
    )
    assert code == 0 and error.getvalue() == ""
    assert json.loads(output.getvalue())["reason"] == FILE_MENTION_MESSAGE


def test_the_example_settings_turn_mentions_off_and_require_a_version_that_lists_attachments(monkeypatch):
    settings = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert tuple(map(int, settings["requiredMinimumVersion"].split("."))) >= (2, 1, 348)
    monkeypatch.setenv(VARIABLE, settings["env"][VARIABLE])
    assert submit("Summarise @note.txt please") is None
    for event in ("UserPromptSubmit", "PreToolUse", "PostToolUse", "MessageDisplay"):
        assert all(hook["onFailure"] == "block" for group in settings["hooks"][event] for hook in group["hooks"])


# ---------------------------------------------------------------------------------------------------------------------
# A tool result that is refused, or that the gate could not check


def replaced(response, tool):
    """The replacement in a PostToolUse reply that withholds the result; checks everything else in the reply."""
    assert response["continue"] is False and response["decision"] == "block"
    assert response["stopReason"] == response["reason"]
    output = response["hookSpecificOutput"]
    assert output["hookEventName"] == "PostToolUse"
    if tool in protocol.OUTPUT_TOOLS:
        assert tool_output(tool, output["updatedToolOutput"])  # the tool's own shape: another one would be ignored
    return json.dumps(output["updatedToolOutput"])


@pytest.mark.parametrize("tool", sorted(protocol.OUTPUT_TOOLS) + ["mcp__server__lookup"])
def test_the_replacement_has_the_shape_of_the_tool(tool):
    assert protocol.WITHHELD in replaced(tool_withheld(tool, "why"), tool) or tool == "Glob"
    assert response_for("PostToolUse", tool_withheld(tool, "why"), tool=tool)


def test_a_tool_result_with_a_local_only_marking_is_replaced(live):
    active(live)
    code, response, _ = cli(
        live, "PostToolUse", tool_name="Read",
        tool_response=read_response(live.workspace / "Mara Lindahl.txt", "PROTECTED\nSynthetic timetable."),
    )
    assert code == 0 and "local route" in response["reason"]
    assert "timetable" not in replaced(response, "Read") and "Lindahl" not in json.dumps(response)


def test_a_tool_result_the_gate_cannot_release_is_replaced(live):
    # The rescan refuses a secret: the gate answers with an error, and the hook must not leave the result in place.
    active(live)
    code, response, _ = cli(
        live, "PostToolUse", tool_name="Read",
        tool_response=read_response(live.workspace / "a.txt", "password=Tr0ub4dor&3x!synthetic"),
    )
    assert code == 0 and response["reason"] == UNCHECKED_OUTPUT_MESSAGE
    assert "Tr0ub4dor" not in json.dumps(response) and replaced(response, "Read")


def test_a_tool_result_without_an_approved_job_is_replaced(live):
    assert cli(live, "SessionStart")[0] == 0
    code, response, _ = cli(
        live, "PostToolUse", tool_name="Read", tool_response=read_response(live.workspace / "a.txt", "Mara Lindahl"),
    )
    assert code == 0 and "Lindahl" not in json.dumps(response) and replaced(response, "Read")


def failing(*args):
    raise OSError("SYNTHETIC_PRIVATE_ERROR")


@pytest.mark.parametrize("exchange", [failing, lambda *args: b"not json", lambda *args: b"{}",
                                      lambda *args: b'{"decision":"block","reason":"x"}'])
@pytest.mark.parametrize("tool,value", [
    ("Read", {"type": "text", "file": {
        "filePath": "a.txt", "content": "Mara Lindahl", "numLines": 1, "startLine": 1, "totalLines": 1}}),
    ("mcp__server__lookup", [{"type": "text", "text": "Mara Lindahl"}]),
])
def test_a_tool_result_is_replaced_when_the_gate_does_not_answer(live, exchange, tool, value):
    output, error = io.StringIO(), io.StringIO()
    code = main(
        ["PostToolUse"],
        stdin=io.StringIO(json.dumps({"session_id": SESSION, "tool_name": tool, "tool_response": value})),
        stdout=output, stderr=error, client=HookClient(live.url, exchange=exchange),
    )
    assert code == 0 and error.getvalue() == ""
    response = json.loads(output.getvalue())
    assert "Lindahl" not in output.getvalue() and replaced(response, tool)
    assert response["reason"] == UNCHECKED_OUTPUT_MESSAGE


def test_a_result_of_a_tool_with_no_known_shape_stops_the_turn_and_closes_the_session(live):
    active(live)
    code, response, _ = cli(live, "PostToolUse", tool_name="WebFetch", tool_response={"t": "Mara Lindahl"})
    assert code == 0 and response["continue"] is False and response["decision"] == "block"
    assert withheld_output("WebFetch") is None
    assert response["hookSpecificOutput"]["updatedToolOutput"] == {"t": protocol.WITHHELD}
    # The tool should not have run at all, and whether the client took the replacement is not known here.
    code, response, _ = cli(live, "UserPromptSubmit", prompt="What is a retention schedule?")
    assert code == 0 and response["reason"] == UNCHECKED_SESSION_MESSAGE
    path = live.workspace / "clean.txt"
    path.write_text("Harmless synthetic text.", encoding="utf-8")
    code, response, _ = cli(live, "PreToolUse", tool_name="Read", tool_input={"file_path": str(path)})
    assert code == 0 and response["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_a_known_tool_with_a_result_of_another_shape_closes_the_session(live):
    active(live)
    code, response, _ = cli(live, "PostToolUse", tool_name="Read", tool_response={"content": "Mara Lindahl"})
    assert code == 0 and response["continue"] is False and "Lindahl" not in json.dumps(response)
    code, response, _ = cli(live, "UserPromptSubmit", prompt="What is a retention schedule?")
    assert code == 0 and response["reason"] == UNCHECKED_SESSION_MESSAGE


@pytest.mark.parametrize("reply", [
    {"decision": "block", "reason": "x"},
    {**tool_withheld("Read", "x"), "continue": True},
    {**tool_withheld("Read", "x"), "continue": 0},
    {**tool_withheld("Read", "x"), "stopReason": "y"},
    {key: value for key, value in tool_withheld("Read", "x").items() if key != "hookSpecificOutput"},
    tool_withheld("Bash", "x"),
    {**tool_withheld("Read", "x"), "extra": 1},
])
def test_a_refusal_that_would_leave_the_result_in_place_is_not_a_valid_reply(reply):
    with pytest.raises(ValueError):
        response_for("PostToolUse", reply, tool="Read")
