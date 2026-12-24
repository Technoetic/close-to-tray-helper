"""Runs a program on a Windows desktop of its own (standard library only).

Windows and mouse hooks of that program stay on its desktop: they never appear on the user's screen, never see the
user's mouse, and FindWindow does not find a helper that the user is running. Everything the program started ends with it.
"""
from __future__ import annotations

import contextlib
import ctypes
import itertools
import os
import pathlib
import shutil
import subprocess
import tempfile
import typing
from ctypes import wintypes

POWERSHELL = str(pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows"))
                 / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")

GENERIC_ALL_DESKTOP = 0x01FF
CREATE_SUSPENDED = 0x00000004
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x00000100
JOB_KILL_ON_CLOSE = 0x00002000
WAIT_TIMEOUT = 0x102


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", wintypes.LPVOID), ("bInheritHandle", wintypes.BOOL)]


class STARTUPINFO(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD), ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
        ("lpReserved2", wintypes.LPVOID), ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


class JOB_LIMITS(ctypes.Structure):   # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class Result(typing.NamedTuple):
    returncode: int
    output: str
    timed_out: bool


_numbers = itertools.count(1)


@contextlib.contextmanager
def scratch_folder() -> typing.Iterator[pathlib.Path]:
    """A temporary folder. A file that another program still holds open at the end is left behind without an error."""
    folder = pathlib.Path(tempfile.mkdtemp())
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _libraries():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES),
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID, wintypes.LPVOID, wintypes.BOOL, wintypes.DWORD,
                                        wintypes.LPVOID, wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFO), ctypes.POINTER(PROCESS_INFORMATION)]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return user32, kernel32


def _check(value):
    if not value or value == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def run(command: typing.Sequence[str], timeout: float) -> Result:
    """Runs one program on a new desktop and returns its exit code and output. Ends it after the time limit."""
    user32, kernel32 = _libraries()
    name = f"ctth-test-{os.getpid()}-{next(_numbers)}"
    desktop = _check(user32.CreateDesktopW(name, None, None, 0, GENERIC_ALL_DESKTOP, None))
    job = output = None
    process = PROCESS_INFORMATION()
    with scratch_folder() as folder:
        path = folder / "output.txt"
        try:
            job = _check(kernel32.CreateJobObjectW(None, None))
            limits = JOB_LIMITS()
            limits.LimitFlags = JOB_KILL_ON_CLOSE
            _check(kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
            inherit = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
            output = _check(kernel32.CreateFileW(str(path), 0x40000000, 7, ctypes.byref(inherit), 2, 0x80, None))
            start = STARTUPINFO()
            start.cb = ctypes.sizeof(STARTUPINFO)
            start.lpDesktop = "winsta0\\" + name
            start.dwFlags = STARTF_USESTDHANDLES
            start.hStdOutput = start.hStdError = output
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            _check(kernel32.CreateProcessW(None, line, None, None, True, CREATE_SUSPENDED | CREATE_NO_WINDOW,
                                           None, None, ctypes.byref(start), ctypes.byref(process)))
            _check(kernel32.AssignProcessToJobObject(job, process.hProcess))
            kernel32.ResumeThread(process.hThread)
            timed_out = kernel32.WaitForSingleObject(process.hProcess, int(timeout * 1000)) == WAIT_TIMEOUT
            if timed_out:
                kernel32.TerminateProcess(process.hProcess, 124)
                kernel32.WaitForSingleObject(process.hProcess, 5000)
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(process.hProcess, ctypes.byref(code))
        finally:
            for handle in (output, job, process.hThread, process.hProcess):
                if handle:
                    kernel32.CloseHandle(handle)
            user32.CloseDesktop(desktop)
        return Result(ctypes.c_int32(code.value).value, path.read_text(encoding="utf-8", errors="replace"), timed_out)
