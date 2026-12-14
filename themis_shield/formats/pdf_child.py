"""PDF extraction in a capped child process (release review 2, R2-05).

PDFium decodes a page's content streams whole and offers no per-stream limit: a 1.2 MB PDF whose content stream
inflates to 1.2 GB makes it allocate gigabytes. Nothing in-process can bound that, so the whole PDF extraction (text
layer, annotations, metadata, rendering and OCR of pages) runs in a child process that cannot exceed
``Limits.max_pdf_child_bytes`` of memory or ``Limits.max_pdf_seconds`` of wall-clock time:

- Windows: the child is created suspended, assigned to a Job Object with a job memory limit and kill-on-close, and only
  then resumed, so not one instruction of it runs outside the cap. Nested jobs are fine (Windows 8+).
- POSIX: ``resource.setrlimit(RLIMIT_AS)`` in the child before it runs Python; if it cannot be set, no child runs and
  the PDF is refused, FormatError("pdf-cap-unavailable"). Checked on Linux by tools/linux_pdf_cap_check.py (DD-53).

The child imports themis_shield from the same folder as the parent (passed explicitly, not taken from the current
directory or PYTHONPATH: the interpreter runs isolated, -I), reads the request as JSON on stdin and writes surfaces and
held parts as JSON on stdout. A memory breach, a timeout or a crash is a refusal: FormatError("pdf-too-costly"). A
FormatError raised inside the child keeps its reason code. No file content ever reaches a reason.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .base import Extraction, FormatError, Limits, Surface, Unreadable, clean_text

_PACKAGE_ROOT = str(Path(__file__).resolve().parents[2])      # the folder that holds themis_shield/
_BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); "
         "from themis_shield.formats.pdf_child import child_main; child_main()")
TOO_COSTLY = "pdf-too-costly"
CAP_UNAVAILABLE = "pdf-cap-unavailable"      # POSIX: the memory limit could not be set, so no child ran
last_peak_bytes = 0                  # peak job commit of the last child (Windows), for diagnostics
# OCR in the capped child runs on the CPU unless THEMIS_OCR_DEVICE forces the GPU (dml or gpu). Measured 10/12/2026 on Windows:
# DirectML commits about 170 to 190 MB for each new input shape it runs and keeps it, and one scanned page runs
# several shapes (detection, angle, recognition batches), so the child's job commit reached the 1,536 MB cap and every
# scanned PDF was refused; on the CPU the same page peaked at 625 MB. The cap stays as it is (DD-53).
CHILD_OCR_DEVICE = "cpu"
CHILD_OCR_DEVICE_FORCED = "dml"      # what the child is handed when THEMIS_OCR_DEVICE forces the GPU (dml or gpu)
# DD-65 (measured on Linux by ubuntu-claude, 14/12/2026): under RLIMIT_AS the POSIX child read a scanned page at the
# 1,536 MB cap with 1 or 2 visible cores and failed with 4 or 8 (page-not-rendered); on 8 cores it needed between 1,728
# and 1,792 MB. Something in OCR reserves address space per core. The POSIX child therefore runs every thread pool OCR
# uses (onnxruntime intra-op, OpenCV, OpenMP, OpenBLAS, MKL) at this size, whatever the core count. The cap is
# unchanged. Windows caps commit, not reservations (DD-70: 625 MB peak on the CPU), and keeps its threads.
POSIX_CHILD_THREADS = 2
_THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")


def child_env(environ=None) -> dict:
    """The child's environment: the parent's, without PYTHONPATH (the child runs isolated), and with THEMIS_OCR_DEVICE
    set to one of two fixed words: "dml" when the user forced the GPU (dml or gpu; a breach of the cap is then the
    same refusal, pdf-too-costly), "cpu" for everything else (unset, blank, auto, cpu, and any value outside the
    closed list, which ocr.ocr_device warns about once). The text the user wrote is never passed on (pre-release
    review of 0.6, finding 2: before, any non-blank value reached the child unchanged and every value but "cpu"
    selected the GPU there)."""
    from .ocr import OCR_DEVICE_ENV, ocr_device
    env = dict(os.environ if environ is None else environ)  # the thread caps pass through
    env.pop("PYTHONPATH", None)
    env[OCR_DEVICE_ENV] = CHILD_OCR_DEVICE_FORCED if ocr_device(env) == "gpu" else CHILD_OCR_DEVICE
    return env


# ------------------------------------------------------------------------------------------------------------ parent
def run(path: Path, limits: Limits) -> Extraction:
    """Extract a PDF in a capped child. Same contract as an adapter: an Extraction, or FormatError(reason)."""
    from .base import ACTIVE_DEADLINE
    deadline = ACTIVE_DEADLINE.get()            # the file's time budget (DD-49) carries into the child (check_deadline)
    seconds = limits.max_seconds if deadline is None else max(deadline - time.monotonic(), 0.0)
    threads = None if os.name == "nt" else int(POSIX_CHILD_THREADS)
    request = json.dumps({"path": str(Path(path).resolve()), "limits": dataclasses.asdict(limits),
                          "seconds": seconds, "threads": threads}).encode("utf-8")
    command = [sys.executable, "-I", "-c", _BOOT, _PACKAGE_ROOT]
    env = child_env()
    if os.name == "nt":
        stdout, code, breached = _run_windows(command, env, request, limits)
    else:
        stdout, code, breached = _run_posix(command, env, request, limits)
    return _parse(stdout, code, breached)


def _parse(stdout: bytes, code: int, breached: bool) -> Extraction:
    try:
        answer = json.loads(stdout.decode("utf-8")) if stdout else None
    except (UnicodeDecodeError, ValueError):
        answer = None
    if not isinstance(answer, dict):
        raise FormatError(TOO_COSTLY)                      # killed, crashed or cut short: never a pass
    if "error" in answer:
        reason = str(answer["error"])
        if breached or reason in ("memory", TOO_COSTLY):
            raise FormatError(TOO_COSTLY)
        raise FormatError(reason)
    if code != 0 or breached:
        raise FormatError(TOO_COSTLY)
    result = Extraction(str(answer.get("format", "pdf")))
    for address, text, kind, *picture in answer["surfaces"]:
        text = clean_text(str(text))               # R5-02: the child cleans in add(); cleaned again here, defensively
        result.surfaces.append(Surface(clean_text(str(address)), text, kind, _sha(picture)))
        result.chars += len(text)
    for address, reason, *picture in answer["unreadable"]:
        result.unreadable.append(Unreadable(address, reason, _sha(picture)))
    for sha, size, address in answer.get("pictures", ()):
        if _sha([sha]) is None or not isinstance(size, int):
            raise FormatError(TOO_COSTLY)
        result.add_picture(sha, size, str(address))
    return result


def _sha(value: list):
    """A picture's sha256 from the child's answer (64 lowercase hex), or None; a list of them (a surface of several
    pictures, DD-64) as a tuple."""
    if not value or value[0] is None:
        return None
    if isinstance(value[0], list) and value[0]:
        return tuple(_sha([item]) if isinstance(item, str) else _malformed() for item in value[0])
    if not (isinstance(value[0], str) and len(value[0]) == 64 and all(c in "0123456789abcdef" for c in value[0])):
        raise FormatError(TOO_COSTLY)                      # a malformed answer is never a pass
    return value[0]


def _malformed():
    raise FormatError(TOO_COSTLY)


def _run_posix(command, env, request: bytes, limits: Limits):
    """The child gets RLIMIT_AS = the cap in preexec_fn: after fork, before exec, so before Python starts. If the limit
    cannot be set (no resource module, no RLIMIT_AS, setrlimit refused, or it did not take), the child never runs:
    FormatError("pdf-cap-unavailable"). Never uncapped (DD-53)."""
    cap = int(limits.max_pdf_child_bytes)
    try:
        import resource
        limit_as, infinity = resource.RLIMIT_AS, resource.RLIM_INFINITY
    except (ImportError, AttributeError):
        raise FormatError(CAP_UNAVAILABLE) from None

    def _limit():                                # runs in the child, before Python starts
        _, hard = resource.getrlimit(limit_as)
        target = cap if hard == infinity or hard >= cap else hard   # a lower hard limit is kept: tighter still
        resource.setrlimit(limit_as, (target, target))
        soft, _ = resource.getrlimit(limit_as)
        if soft == infinity or soft > cap:
            raise OSError("RLIMIT_AS did not take")

    # R5-14: RLIMIT_AS counts reserved address space, not resident memory, and glibc gives each thread its own malloc
    # arena (up to 64 MB reserved each): OCR's intra-op threads could reach the cap far below 1.5 GB resident. Two
    # arenas keep the reservation close to what is used.
    env = {**env, "MALLOC_ARENA_MAX": "2"}
    # DD-65: thread pools sized before the child imports anything (OpenMP and OpenBLAS read these once, at load); the
    # request carries the same number for onnxruntime and OpenCV (child_main).
    env.update({name: str(int(POSIX_CHILD_THREADS)) for name in _THREAD_VARS})
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, preexec_fn=_limit, cwd=_PACKAGE_ROOT)
    except subprocess.SubprocessError:
        # CPython reports an exception in preexec_fn as SubprocessError; the child exited before exec.
        raise FormatError(CAP_UNAVAILABLE) from None
    try:
        stdout, _ = proc.communicate(request, timeout=limits.max_pdf_seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise FormatError(TOO_COSTLY) from None
    return stdout, proc.returncode, False


# Windows Job Object wiring (the same mechanism as tools/jobcap.py).
_JobObjectExtendedLimitInformation = 9
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x100
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x200
_JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x400
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JobObjectAssociateCompletionPortInformation = 7
_JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT = 9
_JOB_OBJECT_MSG_JOB_MEMORY_LIMIT = 10
_CREATE_SUSPENDED = 0x4
_CREATE_NO_WINDOW = 0x08000000


def _job_structs():
    import ctypes
    import ctypes.wintypes as wt

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount",
                                                      "OtherOperationCount", "ReadTransferCount",
                                                      "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
    return EXTENDED


def _run_windows(command, env, request: bytes, limits: Limits):
    import ctypes
    import ctypes.wintypes as wt
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    ntdll.NtResumeProcess.argtypes = [wt.HANDLE]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    k32.CreateIoCompletionPort.restype = wt.HANDLE
    k32.CreateIoCompletionPort.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.c_size_t, wt.DWORD]
    k32.GetQueuedCompletionStatus.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_size_t),
                                              ctypes.POINTER(ctypes.c_void_p), wt.DWORD]
    EXTENDED = _job_structs()

    class PORT(ctypes.Structure):
        _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", wt.HANDLE)]
    cap = int(limits.max_pdf_child_bytes)

    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise FormatError(TOO_COSTLY)                      # no cap, no child: fail closed
    port = k32.CreateIoCompletionPort(wt.HANDLE(-1), None, 0, 1)
    try:
        # The job posts a message here when the child is refused memory at the cap: a refused allocation can surface
        # inside PDFium as an ordinary error, and this tells the two apart.
        association = PORT(None, port)
        if not port or not k32.SetInformationJobObject(job, _JobObjectAssociateCompletionPortInformation,
                                                       ctypes.byref(association), ctypes.sizeof(association)):
            raise FormatError(TOO_COSTLY)
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = (_JOB_OBJECT_LIMIT_JOB_MEMORY | _JOB_OBJECT_LIMIT_PROCESS_MEMORY
                                                 | _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                                                 | _JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION)
        info.JobMemoryLimit = cap
        info.ProcessMemoryLimit = cap
        if not k32.SetInformationJobObject(job, _JobObjectExtendedLimitInformation, ctypes.byref(info),
                                           ctypes.sizeof(info)):
            raise FormatError(TOO_COSTLY)
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, cwd=_PACKAGE_ROOT,
                                creationflags=_CREATE_SUSPENDED | _CREATE_NO_WINDOW)
        handle = wt.HANDLE(int(proc._handle))
        try:
            if not k32.AssignProcessToJobObject(job, handle):
                raise FormatError(TOO_COSTLY)              # never resumed outside the cap
            if ntdll.NtResumeProcess(handle) != 0:
                raise FormatError(TOO_COSTLY)
            try:
                stdout, _ = proc.communicate(request, timeout=limits.max_pdf_seconds)
            except subprocess.TimeoutExpired:
                raise FormatError(TOO_COSTLY) from None
        except BaseException:
            k32.TerminateJobObject(job, 1)
            proc.kill()
            try:
                proc.communicate(timeout=10)
            except Exception:
                pass
            raise
        peak = EXTENDED()
        k32.QueryInformationJobObject(job, _JobObjectExtendedLimitInformation, ctypes.byref(peak),
                                      ctypes.sizeof(peak), None)
        # An allocation refused at the cap may surface inside PDFium as an ordinary error; the peak tells them apart.
        global last_peak_bytes
        last_peak_bytes = int(peak.PeakJobMemoryUsed)
        breached = peak.PeakJobMemoryUsed >= cap - 16 * 1024 * 1024
        message, key, overlapped = wt.DWORD(), ctypes.c_size_t(), ctypes.c_void_p()
        while k32.GetQueuedCompletionStatus(port, ctypes.byref(message), ctypes.byref(key), ctypes.byref(overlapped),
                                            0):
            if message.value in (_JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT, _JOB_OBJECT_MSG_JOB_MEMORY_LIMIT):
                breached = True
        return stdout, proc.returncode, breached
    finally:
        k32.CloseHandle(job)                               # kill-on-close: nothing of the child outlives this
        if port:
            k32.CloseHandle(port)


# ------------------------------------------------------------------------------------------------------------- child
def child_main() -> None:
    """Entry point of the child process: one request on stdin, one JSON answer on stdout."""
    out = sys.stdout.buffer
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        limits = Limits(**request["limits"])
        from .base import ACTIVE_DEADLINE, ACTIVE_LIMITS
        from . import ocr
        from .ocr import extract_pdf_here
        threads = request.get("threads")
        if threads is not None:
            ocr.child_threads = max(1, int(threads))          # DD-65: the POSIX child's thread pools
        ACTIVE_LIMITS.set(limits)
        ACTIVE_DEADLINE.set(time.monotonic() + float(request.get("seconds", limits.max_seconds)))
        result = extract_pdf_here(Path(request["path"]), limits)
        answer = {"format": result.format,
                  "surfaces": [[s.address, s.text, s.kind, s.picture] for s in result.surfaces],
                  "unreadable": [[u.address, u.reason, u.picture] for u in result.unreadable],
                  "pictures": [[p.sha256, p.size, p.address] for p in result.pictures]}
    except FormatError as error:
        answer = {"error": str(error)}
    except MemoryError:
        answer = {"error": "memory"}
    except Exception:                                      # the parent's extract() reports this as adapter-error
        answer = {"error": "adapter-error"}
    try:
        data = json.dumps(answer, ensure_ascii=True).encode("ascii")
    except MemoryError:
        data = b'{"error": "memory"}'
    out.write(data)
    out.flush()
