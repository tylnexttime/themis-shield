"""Plain text family (txt, md, log, ini, cfg, env, yaml, toml, html, Power BI project text files): read as text."""

from __future__ import annotations

from pathlib import Path

from .base import Extraction, Limits, read_text


def extract(path: Path, limits: Limits) -> Extraction:
    result = Extraction("text")
    result.add("text", read_text(path, limits, result))
    return result
