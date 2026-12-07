"""Run each pytest test of one file in its own process, inside a Windows Job Object with a hard commit cap.

    python tools/jobcap.py [--cap-mb 2048] [--timeout 120] [--cwd DIR] tests/test_file.py [more pytest args]

The wrapper puts ITSELF in a job (job memory limit = cap, kill-on-close), so every child it starts inherits the cap:
a test that exceeds it gets an allocation failure (MemoryError) or is killed, never the machine. Each test id gets a
wall-clock timeout. One file at a time; tests run one after another, never in parallel.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import time

JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                  "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class BASIC(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class EXTENDED(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def cap_self(cap_bytes: int):
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.GetCurrentProcess.restype = wt.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObject")
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    info.JobMemoryLimit = cap_bytes
    if not k32.SetInformationJobObject(wt.HANDLE(job), JobObjectExtendedLimitInformation, ctypes.byref(info),
                                       ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
    if not k32.AssignProcessToJobObject(wt.HANDLE(job), wt.HANDLE(k32.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
    return k32, job


def peak_mb(k32, job) -> float:
    info = EXTENDED()
    k32.QueryInformationJobObject(wt.HANDLE(job), JobObjectExtendedLimitInformation, ctypes.byref(info),
                                  ctypes.sizeof(info), None)
    return info.PeakJobMemoryUsed / 2**20


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cap-mb", type=int, default=2048)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--cwd", default=".")
    parser.add_argument("--cmd", action="store_true", help="run the remaining arguments as one command, not pytest")
    parser.add_argument("file")
    args, extra = parser.parse_known_args()
    k32, job = cap_self(args.cap_mb * 2**20)
    py = sys.executable
    if args.cmd:
        try:
            code = subprocess.run([args.file, *extra], cwd=args.cwd, timeout=args.timeout).returncode
        except subprocess.TimeoutExpired:
            print("TIMEOUT")
            code = 1
        print(f"exit {code}; peak job commit {peak_mb(k32, job):.0f} MB")
        return code
    listing = subprocess.run([py, "-m", "pytest", "-q", "--collect-only", "-p", "no:cacheprovider", args.file],
                             cwd=args.cwd, capture_output=True, text=True, timeout=args.timeout)
    ids = [line.strip() for line in listing.stdout.splitlines() if "::" in line]
    print(f"cap {args.cap_mb} MB (job commit), timeout {args.timeout} s, {len(ids)} tests in {args.file}")
    worst = 0
    for test in ids:
        started = time.perf_counter()
        try:
            run = subprocess.run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", test, *extra],
                                 cwd=args.cwd, capture_output=True, text=True, timeout=args.timeout)
            tail = [l for l in run.stdout.splitlines() if l.strip()][-1:] or ["(no output)"]
            verdict = "ok" if run.returncode == 0 else f"exit {run.returncode}"
            summary = tail[0]
        except subprocess.TimeoutExpired:
            verdict, summary = "TIMEOUT", ""
        print(f"{verdict:8} {time.perf_counter() - started:6.1f}s  {test}  | {summary}")
        if verdict != "ok":
            worst = 1
    print(f"peak job commit {peak_mb(k32, job):.0f} MB (wrapper + every test; the cap applies to the sum)")
    return worst


if __name__ == "__main__":
    sys.exit(main())
