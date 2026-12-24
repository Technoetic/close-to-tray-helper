"""Runs the helper as a whole, the way a shortcut or a command does. Started by test_close_to_tray.py.

    python program.py launch <folder> <suffix>     start the copy in <folder> with its launcher, look at it, end it
    python program.py options <folder> <suffix>    note what the script asks of a helper that runs already

Works only on a desktop of its own, and only with copies whose window, mutex and message end with <suffix>. So it never
finds a helper that runs on this PC. The answer is one line of JSON.
"""
from __future__ import annotations

import concurrent.futures
import ctypes
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from ctypes import wintypes

SYSTEM = pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
POWERSHELL = str(SYSTEM / "WindowsPowerShell" / "v1.0" / "powershell.exe")
LISTENER, MUTEX, MESSAGE = "CloseToTrayHelperIpcListener", r"Local\Close-To-Tray-Helper", "CloseToTrayHelper_Command_v1"

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("proc", WNDPROC), ("classExtra", ctypes.c_int), ("windowExtra", ctypes.c_int),
                ("instance", wintypes.HINSTANCE), ("icon", wintypes.HICON), ("cursor", wintypes.HANDLE), ("background", wintypes.HANDLE),
                ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR)]


user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.GetThreadDesktop.restype = wintypes.HANDLE
user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID]
user32.GetWindowDpiAwarenessContext.restype = wintypes.HANDLE
user32.GetWindowDpiAwarenessContext.argtypes = [wintypes.HWND]
user32.GetAwarenessFromDpiAwarenessContext.argtypes = [wintypes.HANDLE]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HANDLE, wintypes.HINSTANCE, wintypes.LPVOID]
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenMutexW.restype = wintypes.HANDLE
kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def desktop_name() -> str:
    name = ctypes.create_unicode_buffer(256)
    user32.GetUserObjectInformationW(user32.GetThreadDesktop(kernel32.GetCurrentThreadId()), 2, name, 512, None)
    return name.value


def waited_for(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


def script(folder: pathlib.Path, *options: str) -> dict:
    """Runs the script the way a command line does and returns its answer."""
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File", str(folder / "close-to-tray.ps1"),
                           "-Json", *options], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=100)
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        answer = {"output": done.stdout + done.stderr}
    return {**answer, "exit": done.returncode}


def launch(folder: pathlib.Path, suffix: str) -> dict:
    """Without options: a click on the shortcut of a new installation, on a PC where Windows refuses to run scripts."""
    settings = folder / "CloseToTrayHelper" / "prefs.json"
    os.environ.update(LOCALAPPDATA=str(folder), ASIDE_EXE="", PSExecutionPolicyPreference="Restricted")
    started = subprocess.run([str(SYSTEM / "wscript.exe"), "//B", "//Nologo", str(folder / "close-to-tray-launch.vbs")], timeout=60)
    found = {"launcher": started.returncode}
    found["runs"] = waited_for(lambda: user32.FindWindowW(None, LISTENER + suffix), 60)
    if not found["runs"]:
        return found
    window = user32.FindWindowW(None, LISTENER + suffix)
    # 2: the helper gets real pixels on every screen. Otherwise Windows gives it other places than it gives the mouse hook.
    found["dpi"] = user32.GetAwarenessFromDpiAwarenessContext(user32.GetWindowDpiAwarenessContext(window))
    found["settings"] = waited_for(settings.is_file, 10) and json.loads(settings.read_text(encoding="utf-8"))
    found["stop"] = script(folder, "-Stop")

    def ended() -> bool:
        mutex = kernel32.OpenMutexW(0x00100000, False, MUTEX + suffix)
        if mutex:
            kernel32.CloseHandle(mutex)
        return not mutex and not user32.FindWindowW(None, LISTENER + suffix)

    found["ended"] = waited_for(ended, 30)
    return found


def options(folder: pathlib.Path, suffix: str) -> dict:
    """Stands in for a helper that runs: owns the mutex, has the window and notes the numbers that come in."""
    copies = json.loads((folder / "options.json").read_text(encoding="utf-8"))   # name of the copy -> options
    heard: dict[str, list[int]] = {name: [] for name in copies}
    numbers = {user32.RegisterWindowMessageW(MESSAGE + suffix + name): name for name in copies}

    def answer(window: int, message: int, first: int, second: int) -> int:
        if message in numbers:
            heard[numbers[message]].append(first)
            return 0
        return user32.DefWindowProcW(window, message, first, second)

    kind = WNDCLASS()
    kind.proc = WNDPROC(answer)
    kind.instance = kernel32.GetModuleHandleW(None)
    kind.name = "ctth-test-listener"
    if not user32.RegisterClassW(ctypes.byref(kind)):
        raise ctypes.WinError(ctypes.get_last_error())
    for name in copies:
        if not kernel32.CreateMutexW(None, False, MUTEX + suffix + name):
            raise ctypes.WinError(ctypes.get_last_error())
        if not user32.CreateWindowExW(0, kind.name, LISTENER + suffix + name, 0, 0, 0, 0, 0, None, None, kind.instance, None):
            raise ctypes.WinError(ctypes.get_last_error())

    os.environ.update(LOCALAPPDATA=str(folder), ASIDE_EXE="")
    answers: dict[str, dict] = {}
    done = threading.Event()

    def run_all() -> None:
        try:
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                answers.update(zip(copies, pool.map(lambda name: script(folder / name, *copies[name]), copies)))
        finally:
            done.set()

    threading.Thread(target=run_all, daemon=True).start()
    message = wintypes.MSG()
    last_look = False
    while not last_look:
        last_look = done.wait(0.02)
        while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user32.DispatchMessageW(ctypes.byref(message))
    return {name: {"heard": heard[name], "answer": answers.get(name)} for name in copies}


if __name__ == "__main__":
    if not desktop_name().startswith("ctth-test-"):
        sys.exit("This runs only on a desktop of its own. Use tests/test_close_to_tray.py.")
    print(json.dumps({"launch": launch, "options": options}[sys.argv[1]](pathlib.Path(sys.argv[2]), sys.argv[3])))
