"""The answers that keep a tool result from the model.

This module imports nothing, so that the hook command can still answer when a library cannot be loaded: after a
PostToolUse hook that only fails, the model gets the result as the tool wrote it, whatever ``onFailure`` says.
"""

WITHHELD = "[withheld by themis-shield]"
UNCHECKED_OUTPUT_MESSAGE = (
    "The gate did not check this tool result, so the result is replaced and this turn stops. Either the gate could not "
    "be reached or could not finish (themis serve, port 8742), or the result is too large or in a form it does not "
    "check. Start a new Claude Code session, and leave that file out if it happens again."
)


def blanked(value, key=""):
    """The shape of a tool result with nothing of its content: what replaces a result whose shape is not listed below.

    The fields stay, because a replacement of another shape is ignored; texts, numbers and lists do not. A lower-case
    word under one of four names is the variant of the shape, not content. A key that is no plain name is dropped.
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return 0
    if isinstance(value, str):
        variant = value.replace("_", "")
        named = key in ("type", "mode", "status", "kind") and len(value) <= 32
        return value if named and variant.isascii() and variant.isalpha() and variant.islower() else WITHHELD
    if isinstance(value, list):
        return []
    if isinstance(value, dict):
        return {
            name: blanked(item, name) for name, item in value.items()
            if isinstance(name, str) and name.isascii() and name.isidentifier() and len(name) <= 64
        }
    return None


def withheld_output(tool):
    """Fixed text in the output shape of a tool listed here, or None (a replacement of a wrong shape is ignored)."""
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


def tool_withheld(tool, reason, result=None):
    """Keep a tool result from the model. ``decision: block`` alone does not: the model still gets the original.

    ``updatedToolOutput`` replaces it, now and in every later prompt of the conversation; ``continue: false`` ends the
    turn before the model is asked again, but leaves the original in the conversation. So both. The replacement has the
    tool's own shape, or for a tool not listed that of ``result``, without its content.
    """
    replacement = withheld_output(tool)
    if replacement is None and result is not None:
        replacement = blanked(result)
    return {
        "continue": False, "stopReason": reason, "decision": "block", "reason": reason,
        **({} if replacement is None else {
            "hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": replacement},
        }),
    }
