"""Wording found wrong by the functional specification of 0.6.1 (15/12/2026, disagreements D-03, D-07 and D-10).

D-03: the requester-only note wrote its command between Markdown backticks; the page writes text, so the backticks
showed. D-07: setting meanings still said "tab", and 0.6.1 has screens. D-10: the switch for the Operator console was
labelled "in this browser", but it is gate-wide, set in the configuration file, the same in every browser."""

from __future__ import annotations

import json
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "themis_shield" / "web" / "static"


def _app_js() -> str:
    return (STATIC / "app.js").read_text(encoding="utf-8")


def _string_constant(source: str, name: str) -> str:
    match = re.search(rf"const {name} = ((?:\"[^\"]*\"\s*\+?\s*)+);", source)
    assert match, name
    return "".join(re.findall(r"\"([^\"]*)\"", match.group(1)))


def test_the_requester_only_note_has_no_markdown_backticks():
    note = _string_constant(_app_js(), "REQUESTER_ONLY")
    assert "`" not in note and "themis serve --open-operator" in note


def test_the_operator_console_switch_is_not_called_per_browser():
    source = _app_js()
    label = re.search(r'operator_console_enabled: "([^"]*)"', source).group(1)
    assert "this browser" not in label and "whole gate" in label


def test_no_setting_meaning_speaks_of_tabs():
    source = (STATIC / "settings-meta.js").read_text(encoding="utf-8")
    body = source[source.index("Object.freeze(") + len("Object.freeze("):source.rindex(")")]
    meta = json.loads(body)
    tabs = [f"{table}.{key}" for table, entries in meta.items() for key, entry in entries.items()
            if re.search(r"\btabs?\b", entry["meaning"], re.IGNORECASE)]
    assert tabs == []
