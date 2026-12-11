"""Detection admission and deadlines without unsafe thread cancellation.

A timed-out worker is quarantined: its result is discarded and it retains
exclusion until it actually exits. This module never runs cloud or substitution
inside the deadline worker.

0.6.1: a small progress record (``DetectionProgress``) says, value-free, whether a detection holds the gate, which
kind, since when, and how many requests wait for it. It is written only where the control already admits, starts and
ends a detection: nothing runs while no detection does, and a failure of the record never reaches a detection.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import wraps
import math
from threading import Event, Lock, Thread
import time

from themis_shield.router import GateFailure

# The closed list of stages this control can see truthfully. It wraps whole calls (one document's scan, a batch of
# documents, the manual detector self-test), so it does not see the stages inside a scan (rules, PII-Tracer, the
# finders): those would need a hook in detectors/engine.py.
#   detecting   a document scan or a batch scan holds the gate, inside its deadline
#   self-test   the detector self-test started from the page (POST /api/canary/run) holds the gate
#   overrun     the deadline passed (the request got DETECTION_TIMEOUT) and the worker has not exited yet: it keeps
#               the gate until it does, so other requests wait or get GATE_BUSY
DETECTION_STAGES = ("detecting", "self-test", "overrun")
_STARTED = ("detecting", "self-test")


def _utc_text(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DetectionProgress:
    """Thread-safe, value-free: a stage name, two clock readings and a count. Nothing about the text is kept."""

    def __init__(self, *, clock=time.monotonic, wall=time.time):
        self._lock = Lock()
        self._clock, self._wall = clock, wall
        self._run = None        # [token, stage, monotonic start, wall start] of the call holding the gate
        self._waiting = 0

    def enter_wait(self):
        with self._lock:
            self._waiting += 1

    def leave_wait(self):
        with self._lock:
            self._waiting = max(0, self._waiting - 1)

    def begin(self, stage):
        if stage not in _STARTED:
            raise ValueError("unknown detection stage")
        token = object()
        started, wall = self._clock(), self._wall()
        with self._lock:
            self._run = [token, stage, started, wall]
        return token

    def overrun(self, token):
        with self._lock:
            if self._run is not None and self._run[0] is token:
                self._run[1] = "overrun"

    def end(self, token):
        with self._lock:
            if self._run is not None and self._run[0] is token:
                self._run = None

    def snapshot(self):
        now = self._clock()
        with self._lock:
            run, waiting = (None if self._run is None else list(self._run)), self._waiting
        if run is None:
            return {"active": False, "stage": None, "started_at": None, "elapsed_seconds": 0, "waiting": waiting}
        return {
            "active": True, "stage": run[1], "started_at": _utc_text(run[3]),
            "elapsed_seconds": round(max(0.0, now - run[2]), 2), "waiting": waiting,
        }


class DetectionControl:
    def __init__(self, maintenance, *, lock_timeout=120, detection_timeout=600, clock=time.monotonic):
        for value in (lock_timeout, detection_timeout):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("invalid detection deadline")
        self.maintenance = maintenance
        self.detection = Lock()
        self.lock_timeout, self.detection_timeout = lock_timeout, detection_timeout
        self.progress = DetectionProgress(clock=clock)

    def maintenance_active(self):
        return self.maintenance.locked()

    def begin_maintenance(self):
        if not self.detection.acquire(False):
            return False
        if not self.maintenance.acquire(False):
            self.detection.release()
            return False
        return True

    def end_maintenance(self):
        self.maintenance.release()
        self.detection.release()

    def _note(self, action, *args):
        # The record must never block or fail a detection: any failure in it is dropped here.
        try:
            return getattr(self.progress, action)(*args)
        except Exception:
            return None

    def status(self):
        """The progress record for GET /api/status (value-free)."""
        value = self.progress.snapshot()
        value["deadline_seconds"] = float(self.detection_timeout)
        value["maintenance"] = self.maintenance_active()
        return value

    def wrap(self, function, stage="detecting"):
        if stage not in _STARTED:
            raise ValueError("unknown detection stage")

        @wraps(function)
        def guarded(*args, **kwargs):
            if self.maintenance_active():
                raise GateFailure("CALIBRATION_MAINTENANCE")
            self._note("enter_wait")
            try:
                admitted = self.detection.acquire(timeout=self.lock_timeout)
            finally:
                self._note("leave_wait")
            if not admitted:
                raise GateFailure("GATE_BUSY")
            if self.maintenance_active():
                self.detection.release()
                raise GateFailure("CALIBRATION_MAINTENANCE")
            done, abandoned, custody = Event(), Event(), {}
            custody_lock = Lock()
            token = self._note("begin", stage)

            def worker():
                try:
                    result = function(*args, **kwargs)
                    with custody_lock:
                        if not abandoned.is_set():
                            custody["result"] = result
                except BaseException as failure:
                    with custody_lock:
                        if not abandoned.is_set():
                            custody["failure"] = failure
                finally:
                    # Ended before the gate is released, so the next holder's record is never cleared by this one.
                    self._note("end", token)
                    self.detection.release()
                    done.set()

            try:
                Thread(target=worker, name="themis-detection", daemon=True).start()
            except BaseException:
                self._note("end", token)
                self.detection.release()
                raise
            if not done.wait(self.detection_timeout):
                with custody_lock:
                    abandoned.set()
                    custody.clear()
                self._note("overrun", token)
                raise GateFailure("DETECTION_TIMEOUT")
            with custody_lock:
                failure = custody.pop("failure", None)
                if failure is not None:
                    raise failure
                return custody.pop("result")
        return guarded
