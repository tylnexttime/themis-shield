"""Bounded, value-free Claude Code command-hook boundary.

Allow means no stdout. Every failure returns non-zero, including lifecycle and
display failures; Claude's documented event semantics determine their effect.
PostToolUse is the exception: a failure there leaves the tool result with the
model, so whatever goes wrong is answered with a replacement and the end of the
turn. For that reason only the standard library is imported before the input is
read; everything else is loaded inside the guarded part of ``main``.
"""

from __future__ import annotations

import json
import re
import sys
from typing import TYPE_CHECKING, TextIO

from .withheld import UNCHECKED_OUTPUT_MESSAGE, tool_withheld

if TYPE_CHECKING:
    from .client import HookClient


MAXIMUM_INPUT_CHARACTERS = 1024 * 1024
EVENT_FUNCTIONS = {
    "UserPromptSubmit": "user_prompt_submit",
    "PreToolUse": "pre_tool_use",
    "PostToolUse": "post_tool_use",
    "MessageDisplay": "message_display",
    "SessionStart": "session_start",
    "Stop": "stop",
}
_TOOL_NAME = re.compile(r'(?<!\\)"tool_name"\s*:\s*"([A-Za-z0-9_.-]{1,256})"')


USAGE = (
    "usage: themis hooks <event>   (reads the Claude Code hook payload on stdin)\n"
    "events: " + ", ".join(EVENT_FUNCTIONS) + "\n"
    "Needs a running `themis serve` and a provisioned gate token; see "
    "examples/claude-code-managed-settings.example.json.\n"
)


def _unchecked_reply(raw, payload, more):
    """The answer to a PostToolUse input that was not checked, whatever arrived and whatever went wrong.

    An input that was refused is read again without the limits, only to give the replacement the shape of the result.
    If it cannot be read at all, the tool's name is the first ``tool_name`` that is a key (inside a string its quotation
    marks would be escaped), and with no name it is taken for Read, the only tool the gate lets run.
    """
    if type(payload) is not dict:
        try:
            payload = json.loads(raw + more())
        except Exception:
            payload = None
    if type(payload) is dict:
        tool, result = payload.get("tool_name"), payload.get("tool_response")
    else:
        found = _TOOL_NAME.search(raw)
        tool, result = found.group(1) if found else None, None
    if not isinstance(tool, str):
        tool = "Read"
    try:
        return json.dumps(tool_withheld(tool, UNCHECKED_OUTPUT_MESSAGE, result))
    except Exception:  # a result nested too deep to copy
        return json.dumps(tool_withheld(tool, UNCHECKED_OUTPUT_MESSAGE))


def main(
    argv: list[str] | None = None, *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    base_url: str | None = None,
    client: HookClient | None = None,
) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    incoming = sys.stdin if stdin is None else stdin
    outgoing = sys.stdout if stdout is None else stdout
    diagnostic = sys.stderr if stderr is None else stderr
    if not arguments or arguments[0] in ("-h", "--help"):
        # A person at a terminal, not Claude Code (which always names the event).
        stream = outgoing if arguments else diagnostic
        stream.write(USAGE)
        stream.flush()
        return 0 if arguments else 2
    if len(arguments) != 1 or arguments[0] not in EVENT_FUNCTIONS:
        # Fail closed, but say which event names exist (never echo the argument).
        diagnostic.write("themis: unknown hook event\n" + USAGE)
        diagnostic.flush()
        return 1
    event, raw, payload = arguments[0], "", None

    def more():
        return incoming.read() if stdin is not None else incoming.buffer.read().decode("utf-8", errors="replace")

    def write(encoded):
        if stdout is None:
            # UTF-8 bytes, not the locale code page of the text stream.
            outgoing.buffer.write((encoded + "\n").encode("utf-8"))
        else:
            outgoing.write(encoded + "\n")
        outgoing.flush()

    try:
        if stdin is None:
            # Claude Code sends UTF-8; the text stream would use the locale code page
            # (cp1252 on Windows) and the rules would scan mojibake. Strict decode: a
            # decode error is refused like any other malformed input. A character is at
            # most 4 bytes, so this many bytes always holds one character over the limit.
            received = incoming.buffer.read(MAXIMUM_INPUT_CHARACTERS * 4 + 4)
            raw = received.decode("utf-8", errors="replace")  # for _unchecked_reply, if the next line fails
            raw = received.decode("utf-8")
        else:
            raw = incoming.read(MAXIMUM_INPUT_CHARACTERS + 1)
        if len(raw) > MAXIMUM_INPUT_CHARACTERS:
            raise ValueError("HOOK_INPUT_BOUND")
        from themis_shield.cloud.openai_compat import canonical, strict_json
        from . import claude_code_hooks
        from .client import HookClient
        payload = strict_json(raw)
        if type(payload) is not dict:
            raise ValueError("HOOK_OBJECT_REQUIRED")
        if payload.get("hook_event_name", event) != event:
            raise ValueError("EVENT_MISMATCH")
        transport = client or (
            HookClient(base_url) if base_url is not None else HookClient()
        )
        handler = getattr(claude_code_hooks, EVENT_FUNCTIONS[event])
        response = handler(payload, client=transport)
        if type(response) is not dict:
            raise ValueError("INVALID_HANDLER_REPLY")
        # Validate serialization before writing any part of a response.
        encoded = canonical(response).decode("utf-8")
        if response:
            write(encoded)
        return 0
    except BaseException as failure:
        if event == "PostToolUse":
            # Also for an interrupt or an exit: a failure code would leave the result with the model.
            write(_unchecked_reply(raw, payload, more))
            return 0
        if not isinstance(failure, Exception):
            raise
        try:
            diagnostic.write("themis: hook failed; no payload diagnostics emitted\n")
            diagnostic.flush()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
