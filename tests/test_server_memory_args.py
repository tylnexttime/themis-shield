"""Every owned llama-server is started with fixed memory bounds that no catalogue can lift (05/12/2026)."""

from dataclasses import replace
from pathlib import Path

import pytest

from themis_shield.inference.llamacpp import (
    SERVER_MEMORY_ARGS, LlamaCppTarget, engine_extra_args, tuning_args,
)
from themis_shield.runtime.catalogue import BUILTINS


def _argv(tmp_path: Path, entry) -> list[str]:
    target = LlamaCppTarget(entry, engine_path=tmp_path / "llama-server.exe", models_dir=tmp_path,
                            logs_dir=tmp_path / "logs")
    target._key_path = tmp_path / "key.txt"
    return target.command(tmp_path / entry.file, 12345)


@pytest.mark.parametrize("mode", ["full", "mmap"])
def test_every_server_disables_the_host_prompt_cache_and_caps_checkpoints(tmp_path, mode):
    for entry in BUILTINS:
        if entry.runtime != "llamacpp":
            continue
        argv = _argv(tmp_path, replace(entry, mode=mode, variants=()))
        i = argv.index("--cache-ram")
        assert argv[i + 1] == "0"
        j = argv.index("--ctx-checkpoints")
        assert argv[j + 1] == SERVER_MEMORY_ARGS[3]
        assert argv.count("--cache-ram") == 1 and argv.count("--ctx-checkpoints") == 1


def test_catalogue_cannot_lift_the_memory_bounds():
    for flag, value in (("--cache-ram", "8192"), ("-cram", "-1"), ("--ctx-checkpoints", "32"), ("-ctxcp", "32"),
                        ("--swa-checkpoints", "32"), ("--cache-reuse", "256")):
        with pytest.raises(ValueError):
            tuning_args([flag, value], 16384)
        with pytest.raises(ValueError):
            engine_extra_args([flag, value])
