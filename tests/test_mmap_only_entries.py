"""A catalogue entry whose mode is mmap is served in mmap mode, never in full mode (05/12/2026).

Before this, modes.entries() always built a full-mode base, so "mode": "mmap" in a catalogue was silently ignored and
the server ran with -lm none (for Qwen4: 13.4 GB pinned host memory; start-up then exhausted Windows commit)."""

from dataclasses import replace
from pathlib import Path

import pytest

from themis_shield.inference.llamacpp import LlamaCppTarget
from themis_shield.runtime.catalogue import BUILTINS
from themis_shield.runtime.modes import LoadMode, entries, select

BASE = next(e for e in BUILTINS if e.id == "gemma4-26b-a4b")


class _Fits:
    def _check_capacity(self, candidate, snapshot, warm):
        return None


def test_mmap_entry_offers_only_mmap():
    mmap_only = replace(BASE, mode="mmap", variants=())
    offered = entries(mmap_only)
    assert [e.mode for e in offered] == ["mmap"]
    assert select(_Fits(), mmap_only, snapshot=None).mode == "mmap"
    with pytest.raises(ValueError):
        select(_Fits(), mmap_only, snapshot=None, forced_mode="full")


def test_full_entry_still_offers_full_then_its_mmap_variant():
    offered = entries(BASE)
    assert [e.mode for e in offered] == ["full", "mmap"]
    assert select(_Fits(), BASE, snapshot=None).mode == "full"


def test_mmap_only_entry_takes_no_variants():
    with pytest.raises(ValueError):
        replace(BASE, mode="mmap", variants=(LoadMode("mmap", 8.5, 7.1, 7.1, 29.0, 7.3),))


def test_mmap_entry_launches_without_lm_none(tmp_path: Path):
    chosen = select(_Fits(), replace(BASE, mode="mmap", variants=()), snapshot=None)
    target = LlamaCppTarget(chosen, engine_path=tmp_path / "llama-server.exe", models_dir=tmp_path,
                            logs_dir=tmp_path / "logs")
    target._key_path = tmp_path / "key.txt"
    argv = target.command(tmp_path / chosen.file, 12345)
    assert "-lm" not in argv
    full = LlamaCppTarget(BASE, engine_path=tmp_path / "llama-server.exe", models_dir=tmp_path,
                          logs_dir=tmp_path / "logs")
    full._key_path = tmp_path / "key.txt"
    assert full.command(tmp_path / BASE.file, 12345)[3:5] == ["-fa", "on"] and "-lm" in full.command(
        tmp_path / BASE.file, 12345)
