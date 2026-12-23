"""Bounded hook protocol and deliberately narrow built-in-tool profiles.


These profiles require actual-client regression before activation. Accepting a
Python object here is not proof that a particular Claude Code build accepts its
replacement schema.
"""

from __future__ import annotations

import re
import unicodedata

from themis_shield.cloud.openai_compat import canonical


MAX_BYTES = 2 * 1024 * 1024
SESSION = re.compile(r"[A-Za-z0-9_-]{1,64}")
RESERVED = {"con", "prn", "aux", "nul"} | {
    f"{prefix}{number}" for prefix in ("com", "lpt") for number in range(1, 10)
}
LOCAL_MESSAGE = (
    "This stays local: continue in Kilo Code on the local route. "
    "No cloud override is available."
)
# What Claude Code adds to a prompt by itself never passes a hook: these prompts are refused before anything is read.
FILE_MENTION_MESSAGE = (
    "Prompt blocked: it has an @ that may name a file, and Claude Code would add that file without the gate seeing it. "
    "Write the path without the @ and ask Claude to read the file, or ask the maintainer to set "
    "CLAUDE_CODE_DISABLE_FILE_MENTIONS to 1 in the managed settings."
)
RESOURCE_MENTION_MESSAGE = (
    "Prompt blocked: it has an @name: that may name an MCP resource, and Claude Code would add that resource without "
    "the gate seeing it. Remove the @, and put what you need from the resource in the prompt as text."
)
ATTACHMENT_MESSAGE = (
    "Prompt blocked: the gate cannot read an attached picture or document. Remove the attachment and put what you need "
    "from it in the prompt as text."
)
UNKNOWN_FIELD_MESSAGE = (
    "Prompt blocked: this version of Claude Code sends something with the prompt that the gate does not know and cannot "
    "check. Ask the maintainer to install the Claude Code version the gate was tested with, or to update the gate."
)
UNCHECKED_OUTPUT_MESSAGE = (
    "The gate did not check this tool result, so this turn stops. Check that the gate is running (themis serve, "
    "port 8742), then start a new Claude Code session."
)
PARTIAL_READ_MESSAGE = (
    "The gate reads a file from its first line: a value can be personal because of a heading or a sentence before it. "
    "Read the file without an offset. If it is too long for one read, ask the person to split it into smaller files."
)
UNCHECKED_SESSION_MESSAGE = (
    "Prompt blocked: this session holds a tool result the gate did not check. Start a new Claude Code session."
)
# UserPromptSubmit fields that carry no content for the model, or are read here (prompt, attachments).
PROMPT_FIELDS = frozenset({
    "session_id", "prompt_id", "transcript_path", "cwd", "scratchpad_dir", "permission_mode", "effort", "model",
    "context_window", "hook_event_name", "session_title", "prompt", "attachments",
})
_PLAIN_FLAG = re.compile(r"[A-Za-z0-9_.-]{0,64}")
_RESOURCE_MENTION = re.compile(r'"?[A-Za-z0-9_.-]{2,}:\S')  # two characters or more: "C:" is a drive
EVENT_PATHS = {
    "UserPromptSubmit": "prompt",
    "PreToolUse": "tool-input",
    "PostToolUse": "tool-output",
    "MessageDisplay": "display",
    "SessionStart": "session-start",
    "Stop": "stop",
}
# Candidate allow-list and executable output capability are separate.
DEFAULT_TOOLS = frozenset({"Read", "Write", "Edit", "Glob", "Grep"})
# Glob and Grep are not executable: their match counts and file lists carry no personal
# value, so the post-tool re-scan passes them, yet each call is a yes/no oracle over the raw
# contents and names of every file under [hooks] roots.
EXECUTABLE_TOOLS = frozenset({"Read"})
# Defensive post adapters only: a denied tool's output is still re-scanned if it arrives.
OUTPUT_TOOLS = EXECUTABLE_TOOLS | {"Glob", "Grep", "Bash"}


def session_id(value):
    if (
        not isinstance(value, str)
        or not SESSION.fullmatch(value)
        or value.casefold() in RESERVED
    ):
        raise ValueError("INVALID_SESSION")
    return value


def bounded(value):
    if len(canonical(value)) > MAX_BYTES:
        raise ValueError("HOOK_BOUND")


def text(value):
    if not isinstance(value, str):
        raise ValueError("TEXT_REQUIRED")
    value.encode("utf-8")
    bounded(value)
    return value


def _mentions(prompt):
    """The position after each ``@`` that Claude Code may read as a mention: one that is not inside an address."""
    index = prompt.find("@")
    while index >= 0:
        before, after = prompt[max(index - 1, 0):index], prompt[index + 1:index + 2]
        # A cased letter only: scripts written without spaces can put a mention straight after a letter.
        address = before and (before in "._-" or before.isdigit() or unicodedata.category(before) in {"Ll", "Lu"})
        if after.strip() and not address:
            yield index + 1
        index = prompt.find("@", index + 1)


def prompt_refusal(event, *, mentions_off):
    """The message that refuses a prompt with content the gate cannot see, or None.

    ``mentions_off``: Claude Code was told not to insert mentioned files. That setting covers files and directories
    only, so a mention shaped like an MCP resource (``@server:...``) is refused with it too.
    """
    if event.get("attachments") not in (None, []):
        return ATTACHMENT_MESSAGE
    for name, value in event.items():
        if name not in PROMPT_FIELDS and not (
            value is None or value in ([], {}) or isinstance(value, (bool, int, float))
            or isinstance(value, str) and _PLAIN_FLAG.fullmatch(value)
        ):
            return UNKNOWN_FIELD_MESSAGE
    for position in _mentions(event["prompt"]):
        if _RESOURCE_MENTION.match(event["prompt"], position):
            return RESOURCE_MENTION_MESSAGE
        if not mentions_off:
            return FILE_MENTION_MESSAGE
    return None


def _integer(value, *, minimum=0):
    return type(value) is int and value >= minimum


def tool_output(tool, value):
    """Validate the entire supported output envelope, not just its text field."""
    bounded(value)
    if type(value) is not dict:
        raise ValueError("UNSUPPORTED_TOOL_OUTPUT")
    if tool == "Read":
        if set(value) != {"type", "file"} or value["type"] != "text":
            raise ValueError("UNSUPPORTED_READ_OUTPUT")
        file = value["file"]
        if type(file) is not dict or set(file) != {
            "filePath", "content", "numLines", "startLine", "totalLines",
        }:
            raise ValueError("UNSUPPORTED_READ_OUTPUT")
        text(file["filePath"])
        text(file["content"])
        if not all(
            _integer(file[key]) for key in ("numLines", "startLine", "totalLines")
        ):
            raise ValueError("UNSUPPORTED_READ_OUTPUT")
    elif tool == "Glob":
        if (
            set(value) != {"filenames", "numFiles", "durationMs", "truncated"}
            or type(value["filenames"]) is not list
            or not _integer(value["numFiles"])
            or type(value["durationMs"]) not in (int, float)
            or value["durationMs"] < 0
            or type(value["truncated"]) is not bool
            or value["numFiles"] != len(value["filenames"])
        ):
            raise ValueError("UNSUPPORTED_GLOB_OUTPUT")
        for name in value["filenames"]:
            text(name)
    elif tool == "Grep":
        allowed = {
            "mode", "filenames", "numFiles", "content", "numMatches", "numLines",
        }
        if (
            set(value) - allowed
            or not {"mode", "filenames", "numFiles"} <= set(value)
            or value["mode"] not in {"content", "files_with_matches", "count"}
            or type(value["filenames"]) is not list
            or not _integer(value["numFiles"])
            or value["numFiles"] != len(value["filenames"])
        ):
            raise ValueError("UNSUPPORTED_GREP_OUTPUT")
        for name in value["filenames"]:
            text(name)
        if "content" in value:
            text(value["content"])
        for key in ("numMatches", "numLines"):
            if key in value and not _integer(value[key]):
                raise ValueError("UNSUPPORTED_GREP_OUTPUT")
        if value["mode"] == "content" and "content" not in value:
            raise ValueError("UNSUPPORTED_GREP_OUTPUT")
    elif tool == "Bash":
        # Defensive post adapter only. Bash is never permitted at PreToolUse.
        if (
            set(value) != {"stdout", "stderr", "interrupted", "isImage"}
            or value["stderr"] != ""
            or value["interrupted"] is not False
            or value["isImage"] is not False
        ):
            raise ValueError("UNSUPPORTED_BASH_OUTPUT")
        text(value["stdout"])
    else:
        raise ValueError("UNSUPPORTED_TOOL_OUTPUT")
    return value


def tool_input(tool, value):
    bounded(value)
    if type(value) is not dict:
        raise ValueError("TOOL_INPUT_REQUIRED")
    if tool == "Read":
        if (
            set(value) - {"file_path", "offset", "limit"}
            or "file_path" not in value
        ):
            raise ValueError("UNSUPPORTED_READ_INPUT")
        text(value["file_path"])
        for key in ("offset", "limit"):
            if key in value and not _integer(value[key], minimum=1):
                raise ValueError("UNSUPPORTED_READ_INPUT")
    elif tool == "Glob":
        if set(value) - {"pattern", "path"} or "pattern" not in value:
            raise ValueError("UNSUPPORTED_GLOB_INPUT")
        text(value["pattern"])
        if "path" in value:
            text(value["path"])
    elif tool == "Grep":
        allowed = {
            "pattern", "path", "glob", "output_mode",
            "-i", "-n", "-A", "-B", "-C", "head_limit", "offset", "multiline",
        }
        if set(value) - allowed or "pattern" not in value:
            raise ValueError("UNSUPPORTED_GREP_INPUT")
        for key in ("pattern", "path", "glob"):
            if key in value:
                text(value[key])
        if value.get("output_mode", "files_with_matches") not in {
            "content", "files_with_matches", "count",
        }:
            raise ValueError("UNSUPPORTED_GREP_INPUT")
        for key in ("-i", "-n", "multiline"):
            if key in value and type(value[key]) is not bool:
                raise ValueError("UNSUPPORTED_GREP_INPUT")
        for key in ("-A", "-B", "-C", "head_limit", "offset"):
            if key in value and not _integer(value[key]):
                raise ValueError("UNSUPPORTED_GREP_INPUT")
    else:
        raise ValueError("UNSUPPORTED_TOOL_INPUT")
    return value


def prompt_block(reason):
    return {
        "decision": "block", "reason": reason, "suppressOriginalPrompt": True,
    }


def tool_deny(reason):
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }


WITHHELD = "[withheld by themis-shield]"


def withheld_output(tool):
    """Fixed text in the tool's own output shape, or None when the shape is not known (a wrong one is ignored)."""
    if tool == "Read":
        return {"type": "text", "file": {
            "filePath": WITHHELD, "content": WITHHELD, "numLines": 1, "startLine": 1, "totalLines": 1,
        }}
    if tool == "Glob":
        return {"filenames": [], "numFiles": 0, "durationMs": 0, "truncated": False}
    if tool == "Grep":
        return {"mode": "content", "filenames": [], "numFiles": 0, "content": WITHHELD, "numLines": 1}
    if tool == "Bash":
        return {"stdout": WITHHELD, "stderr": "", "interrupted": False, "isImage": False}
    return WITHHELD if isinstance(tool, str) and tool.startswith("mcp__") else None


def tool_withheld(tool, reason):
    """Keep a tool result from the model. ``decision: block`` alone does not: the model still gets the original.

    ``updatedToolOutput`` replaces it, and ``continue: false`` ends the turn before the model is asked again, which is
    all there is for a tool whose output shape is not known.
    """
    replacement = withheld_output(tool)
    return {
        "continue": False, "stopReason": reason, "decision": "block", "reason": reason,
        **({} if replacement is None else {
            "hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": replacement},
        }),
    }


def response_for(event, value, *, tool=None):
    """Reject missing fields, unknown fields and wrong-event success replies."""
    bounded(value)
    if type(value) is not dict:
        raise ValueError("MALFORMED_HOOK_REPLY")
    if event == "UserPromptSubmit":
        if value == {}:
            return value
        if (
            set(value) != {"decision", "reason", "suppressOriginalPrompt"}
            or value["decision"] != "block"
            or value["suppressOriginalPrompt"] is not True
        ):
            raise ValueError("MALFORMED_PROMPT_REPLY")
        text(value["reason"])
    elif event == "PreToolUse":
        if set(value) != {"hookSpecificOutput"}:
            raise ValueError("MALFORMED_PRE_REPLY")
        output = value["hookSpecificOutput"]
        if type(output) is not dict or output.get("hookEventName") != event:
            raise ValueError("MALFORMED_PRE_REPLY")
        if output.get("permissionDecision") == "deny":
            if set(output) != {
                "hookEventName", "permissionDecision", "permissionDecisionReason",
            }:
                raise ValueError("MALFORMED_PRE_REPLY")
            text(output["permissionDecisionReason"])
        elif output.get("permissionDecision") == "allow":
            if set(output) != {
                "hookEventName", "permissionDecision", "updatedInput",
            }:
                raise ValueError("MALFORMED_PRE_REPLY")
            tool_input(tool, output["updatedInput"])
        else:
            raise ValueError("MALFORMED_PRE_REPLY")
    elif event == "PostToolUse":
        if "decision" in value:
            if value != tool_withheld(tool, text(value.get("reason"))) or value["continue"] is not False:
                raise ValueError("MALFORMED_POST_REPLY")
        else:
            if set(value) != {"hookSpecificOutput"}:
                raise ValueError("MALFORMED_POST_REPLY")
            output = value["hookSpecificOutput"]
            if (
                type(output) is not dict
                or set(output) != {"hookEventName", "updatedToolOutput"}
                or output["hookEventName"] != event
            ):
                raise ValueError("MALFORMED_POST_REPLY")
            tool_output(tool, output["updatedToolOutput"])
    elif event == "MessageDisplay":
        if set(value) != {"displayContent"}:
            raise ValueError("MALFORMED_DISPLAY_REPLY")
        text(value["displayContent"])
    elif event in {"SessionStart", "Stop"}:
        if value != {}:
            raise ValueError("MALFORMED_LIFECYCLE_REPLY")
    else:
        raise ValueError("UNKNOWN_EVENT")
    return value
