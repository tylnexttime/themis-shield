"""Claude Code hook clients.

Importing this package does not construct a router, load models or open a vault.
Only the running server imports hooks.service. The handlers are loaded when they
are first used: the hook command must be able to start when a library they need
cannot be loaded.
"""

__all__ = [
    "user_prompt_submit", "pre_tool_use", "post_tool_use",
    "message_display", "session_start", "stop",
]


def __getattr__(name):
    if name in __all__:
        from . import claude_code_hooks
        return getattr(claude_code_hooks, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
