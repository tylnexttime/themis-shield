"""JSON, JSON Lines and XML: every value (and every key, and every XML attribute) with its path.

Keys are surfaces too: a JSON object keyed by e-mail address or staff number is common. Numbers are kept (an ID or
a phone number may be a number); booleans and nulls are not text. A string that itself holds JSON is walked too
(Power BI and many logs nest JSON inside strings), to a fixed depth.
"""

from __future__ import annotations

import json
from pathlib import Path

from .base import Extraction, FormatError, Limits, check_deadline, parse_xml, read_bytes_parsed, read_text

MAX_DEPTH = 64
MAX_NESTED_JSON = 4


def walk_json(result: Extraction, value, path: str, kind: str = "body", depth: int = 0, nested: int = 0) -> None:
    check_deadline()
    if depth > MAX_DEPTH:
        result.hold(path, "too-deep")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{path}.{key}" if _plain(key) else f"{path}[{json.dumps(key)}]"
            # A key whose value says nothing (true, null, "") is the only carrier of what it names: an access map
            # keyed by user name (R2-25).
            if not _plain(key) or _looks_personal_key(key) or item in (True, False, None, "", [], {}):
                result.add(f"{path} key", key, "schema")
            walk_json(result, item, child, kind, depth + 1, nested)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            walk_json(result, item, f"{path}[{index}]", kind, depth + 1, nested)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, (int, float)):
        result.add(path, str(value), kind)
    elif isinstance(value, str):
        stripped = value.strip()
        if nested < MAX_NESTED_JSON and stripped[:1] in "{[" and stripped[-1:] in "}]":
            try:
                inner = json.loads(stripped)
            except ValueError:
                inner = None
            if isinstance(inner, (dict, list)):
                walk_json(result, inner, path + " (nested JSON)", kind, depth + 1, nested + 1)
                return
        result.add(path, value, kind)


def _keep_duplicates(pairs) -> dict:
    """json.loads keeps only the last of two equal keys; the earlier value is kept under a marked key (R2-25)."""
    out: dict = {}
    for key, value in pairs:
        name, n = key, 1
        while name in out:
            n += 1
            name = f"{key} (duplicate {n})"
        out[name] = value
    return out


def _plain(key: str) -> bool:
    return isinstance(key, str) and key.replace("_", "").replace("-", "").isalnum() and len(key) <= 64


def _looks_personal_key(key: str) -> bool:
    return any(ch in key for ch in "@ ") or any(ch.isdigit() for ch in key)


def extract_json(path: Path, limits: Limits) -> Extraction:
    result = Extraction("json")
    try:
        data = json.loads(read_text(path, limits, result), object_pairs_hook=_keep_duplicates)
    except ValueError:
        raise FormatError("bad-json") from None
    except RecursionError:              # nested deeper than the parser's stack: refused, not a crash
        raise FormatError("too-deep") from None
    walk_json(result, data, "$")
    return result


def extract_jsonl(path: Path, limits: Limits) -> Extraction:
    result = Extraction("jsonl")
    for number, line in enumerate(read_text(path, limits, result).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            walk_json(result, json.loads(line, object_pairs_hook=_keep_duplicates), f"line {number}")
        except ValueError:
            result.add(f"line {number} (not JSON)", line)
        except RecursionError:
            result.hold(f"line {number}", "too-deep")
    return result


def extract_xml(path: Path, limits: Limits) -> Extraction:
    result = Extraction("xml")
    root = parse_xml(read_bytes_parsed(path, limits))
    walk_xml(result, root, "/" + _local(root.tag))
    return result


def walk_xml(result: Extraction, element, path: str, kind: str = "body", depth: int = 0) -> None:
    check_deadline()
    if depth > MAX_DEPTH:
        result.hold(path, "too-deep")
        return
    for name, value in element.attrib.items():
        result.add(f"{path}/@{_local(name)}", value, kind)
    if element.text and element.text.strip():
        result.add(path, element.text.strip(), kind)
    counts: dict[str, int] = {}
    for child in element:
        tag = _local(child.tag) if isinstance(child.tag, str) else "node"
        counts[tag] = counts.get(tag, 0) + 1
        walk_xml(result, child, f"{path}/{tag}[{counts[tag]}]", kind, depth + 1)
        if child.tail and child.tail.strip():
            result.add(f"{path}/{tag}[{counts[tag]}] tail", child.tail.strip(), kind)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else "node"
