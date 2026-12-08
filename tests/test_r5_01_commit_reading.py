"""Review 5, R5-01: the scheduler's commit headroom must be commit, not physical available RAM a second time.

On psutil 7, virtual_memory() on Windows is physical (total = installed RAM, used = total - available), so the old
reading made "commit limit - commit used" equal "available" exactly and measured no commit at all.
"""

from __future__ import annotations

import os

import pytest

from themis_shield.runtime import resources
from themis_shield.runtime.resources import GIB, ResourceReader

windows = pytest.mark.skipif(os.name != "nt", reason="commit is read only on Windows")


@pytest.fixture
def no_gpu(monkeypatch):
    def unavailable(*args, **kwargs):
        raise resources.RuntimeFailure("GPU resource probe unavailable")
    monkeypatch.setattr(resources, "_nvidia_bounded", unavailable)


@windows
def test_commit_is_read_from_the_os_not_from_physical_memory(no_gpu):
    snapshot = ResourceReader()()
    used, limit = resources.windows_commit()
    # The commit limit is physical RAM plus the pagefile; never the installed RAM figure alone on a machine with one.
    assert snapshot.commit_limit_gb == pytest.approx(limit / GIB, rel=0.02)
    assert snapshot.commit_used_gb == pytest.approx(used / GIB, rel=0.05, abs=0.5)
    headroom = snapshot.commit_limit_gb - snapshot.commit_used_gb
    physical_total = snapshot.ram_total_gb
    # The old reading: limit == physical total and headroom == available, to the byte.
    assert snapshot.commit_limit_gb != pytest.approx(physical_total, abs=1e-6) or headroom != pytest.approx(
        snapshot.ram_available_gb, abs=1e-6)


@windows
def test_a_failed_os_call_fails_the_probe_closed(no_gpu, monkeypatch):
    def broken():
        raise OSError("GetPerformanceInfo failed")
    monkeypatch.setattr(resources, "windows_commit", broken)
    with pytest.raises(resources.RuntimeFailure):
        ResourceReader()()


# ------------------------------------------------------------- both gates hold, each on its own (decided 09/12/2026)
from types import SimpleNamespace

from themis_shield.inference import NotEnoughMemory
from themis_shield.runtime.resources import ResourceSnapshot
from themis_shield.runtime.scheduler import Scheduler

_SCHEDULER = SimpleNamespace(ram_margin_gb=2.0, vram_margin_gb=0.5)
_ENTRY = SimpleNamespace(external=False, est_vram_gb=4.0, est_ram_gb=8.0, min_vram_gb=6.0)


def _snapshot(*, available, commit_used, commit_limit):
    return ResourceSnapshot(vram_total_gb=8.0, vram_free_gb=8.0, ram_available_gb=available, ram_total_gb=32.0,
                            ram_used_gb=32.0 - available, commit_used_gb=commit_used, commit_limit_gb=commit_limit)


def _check(snapshot, *, warm):
    Scheduler._check_capacity(_SCHEDULER, _ENTRY, snapshot, warm=warm)


@pytest.mark.parametrize("warm, available", [(False, 9.9), (True, 1.9)])
def test_the_available_ram_gate_still_refuses_with_ample_commit(warm, available):
    with pytest.raises(NotEnoughMemory, match="available RAM"):
        _check(_snapshot(available=available, commit_used=10.0, commit_limit=60.0), warm=warm)


@pytest.mark.parametrize("warm, headroom", [(False, 9.9), (True, 1.9)])
def test_the_commit_gate_refuses_on_its_own_with_ample_available_ram(warm, headroom):
    with pytest.raises(NotEnoughMemory, match="commit headroom"):
        _check(_snapshot(available=20.0, commit_used=40.0 - headroom, commit_limit=40.0), warm=warm)


@pytest.mark.parametrize("warm", [False, True])
def test_both_gates_pass_when_both_have_room(warm):
    _check(_snapshot(available=20.0, commit_used=10.0, commit_limit=40.0), warm=warm)


@windows
def test_the_os_answer_is_plausible():
    used, limit = resources.windows_commit()
    assert 0 < used <= limit * 2 and limit > 0
