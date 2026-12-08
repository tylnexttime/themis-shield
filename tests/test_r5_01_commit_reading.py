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


@windows
def test_the_os_answer_is_plausible():
    used, limit = resources.windows_commit()
    assert 0 < used <= limit * 2 and limit > 0
