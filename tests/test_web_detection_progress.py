"""The detection control's progress record (0.6.1): value-free, thread-safe, never fails a detection."""

from __future__ import annotations

from threading import Event, Lock
import time

import pytest

from themis_shield.router import GateFailure
from themis_shield.web.detection import DETECTION_STAGES, DetectionControl


def _wait_for(condition, seconds=2.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(.002)
    return condition()


def test_progress_shows_an_overrun_until_the_worker_exits():
    control = DetectionControl(Lock(), lock_timeout=.05, detection_timeout=.05)
    entered, release = Event(), Event()

    def stalled():
        entered.set()
        release.wait(5)

    try:
        with pytest.raises(GateFailure, match="DETECTION_TIMEOUT"):
            control.wrap(stalled)()
        overrun = control.status()
        assert overrun["active"] is True and overrun["stage"] == "overrun"
        assert overrun["elapsed_seconds"] >= overrun["deadline_seconds"] == .05
    finally:
        release.set()
    assert _wait_for(lambda: control.status()["active"] is False)
    assert control.status()["stage"] is None and set(DETECTION_STAGES) == {"detecting", "self-test", "overrun"}


def test_progress_costs_nothing_idle_and_never_fails_a_detection():
    import threading
    before = threading.active_count()
    control = DetectionControl(Lock())
    # No thread, no timer: the record changes only when the control admits, starts or ends a detection.
    assert threading.active_count() == before and control.status()["active"] is False

    class Broken:
        def __getattr__(self, name):
            def fail(*args, **kwargs):
                raise RuntimeError("progress record failed")
            return fail

    control.progress = Broken()
    assert control.wrap(lambda: "SYNTHETIC_RESULT")() == "SYNTHETIC_RESULT"
    with pytest.raises(ValueError, match="raised inside"):
        control.wrap(lambda: (_ for _ in ()).throw(ValueError("raised inside")))()
    control.lock_timeout = .01
    control.detection.acquire()
    try:
        with pytest.raises(GateFailure, match="GATE_BUSY"):
            control.wrap(lambda: None)()
    finally:
        control.detection.release()
    assert not control.detection.locked()


def test_calibration_shows_as_maintenance_not_detection():
    control = DetectionControl(Lock())
    assert control.begin_maintenance()
    try:
        value = control.status()
        assert value["maintenance"] is True and value["active"] is False
    finally:
        control.end_maintenance()
