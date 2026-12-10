"""Start Windows verifier commands inside a kill-on-close Job Object."""

import ctypes
import subprocess
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoCounters", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _BasicAccounting(ctypes.Structure):
    """JOBOBJECT_BASIC_ACCOUNTING_INFORMATION (48 bytes). Fixed-width types: DWORD is 32 bits on Windows."""
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", ctypes.c_uint32),
        ("TotalProcesses", ctypes.c_uint32),
        ("ActiveProcesses", ctypes.c_uint32),
        ("TotalTerminatedProcesses", ctypes.c_uint32),
    ]


_JOB_BASIC_ACCOUNTING = 1   # JobObjectBasicAccountingInformation
_TREE_GRACE_SEC = 5.0       # how long kill_tree waits for the job to empty
_REAP_SEC = 10.0            # how long the launcher is given to exit once the job is closed


def _kernel_api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, ctypes.c_uint]
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel


def _active_processes(kernel, job):
    """Processes still alive in the job, or None when the job cannot be queried."""
    info = _BasicAccounting()
    if not kernel.QueryInformationJobObject(job, _JOB_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    return info.ActiveProcesses


@contextmanager
def launch(args, *, cwd, env, out):
    kernel = _kernel_api()
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    launcher = None
    enrolled = False
    closed = False
    try:
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        # The launcher cannot start the command until the parent enrolls it.
        launcher = subprocess.Popen(
            [sys.executable, "-I", "-S", str(Path(__file__).resolve()), *args],
            cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
        )
        with launcher.stdin as gate:
            process = kernel.OpenProcess(0x0101, False, launcher.pid)  # SET_QUOTA | TERMINATE
            if not process:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not kernel.AssignProcessToJobObject(job, process):
                    raise ctypes.WinError(ctypes.get_last_error())
                enrolled = True
            finally:
                kernel.CloseHandle(process)
            gate.write(b"1")

        def kill_tree(grace=_TREE_GRACE_SEC):
            """End every process of the job now, whatever it is doing, and wait for the job to empty.

            Returns True once no process is left, False when that could not be confirmed in `grace` seconds.
            Safe to call again, and after the job is closed (then there is nothing left to kill).
            """
            if closed:
                return True
            kernel.TerminateJobObject(job, 1)
            deadline = time.monotonic() + grace
            while True:
                active = _active_processes(kernel, job)
                if active == 0:
                    return True
                if active is None or time.monotonic() >= deadline:
                    return False
                time.sleep(0.01)

        launcher.kill_tree = kill_tree
        yield launcher
    finally:
        closed = True
        kernel.CloseHandle(job)  # kill-on-close: whatever is still in the job dies here
        if launcher is not None:
            if not enrolled and launcher.poll() is None:
                launcher.kill()
            try:
                launcher.wait(timeout=_REAP_SEC)
            except subprocess.TimeoutExpired:  # unkillable launcher: do not hang the caller forever
                launcher.kill()
                try:
                    launcher.wait(timeout=_REAP_SEC)
                except subprocess.TimeoutExpired:
                    pass


if __name__ == "__main__":
    if sys.stdin.buffer.read(1) != b"1":
        sys.exit(127)
    try:
        sys.exit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL))
    except OSError:
        sys.exit(127)
