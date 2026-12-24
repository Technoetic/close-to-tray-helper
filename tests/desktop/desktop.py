"""Helpers for the desktop tests: real windows, real mouse and keyboard input, taskbar and tray (Windows only).

Only the Python standard library. Nothing here runs on import; see tests/test_desktop.py for when the tests run.
"""
from __future__ import annotations

import ctypes
import json
import os
import pathlib
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from ctypes import wintypes

HERE = pathlib.Path(__file__).resolve().parent
WINDIR = pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows"))
POWERSHELL = str(WINDIR / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
WSCRIPT = str(WINDIR / "System32" / "wscript.exe")

LISTENER_TITLE = "CloseToTrayHelperIpcListener"
COMMAND_MESSAGE = "CloseToTrayHelper_Command_v1"
MUTEX_NAME = "Local\\Close-To-Tray-Helper"
BROWSER_CLASS = "Chrome_WidgetWin_1"
COMMANDS = {"stop": 1, "show": 2, "hide": 3, "toggle": 4, "restart-browser": 5}

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
dwmapi = ctypes.WinDLL("dwmapi")

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

WM_NULL = 0x0000
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0201, 0x0202, 0x0204, 0x0205
WM_TRAY_CALLBACK = 0x0400 + 1024  # the callback message a WinForms NotifyIcon registers with Explorer
MINIMIZE, CLOSE = 0, 2  # position among the three caption buttons
SW_HIDE, SW_MAXIMIZE, SW_SHOWMINNOACTIVE = 0, 3, 7


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


class GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HANDLE), ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", wintypes.HANDLE)]


class MEMORY_COUNTERS_EX2(ctypes.Structure):
    _fields_ = ([("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)]
                + [(f"f{n}", ctypes.c_size_t) for n in range(10)]
                + [("SharedCommitUsage", ctypes.c_ulonglong)])


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


def _declare(dll, name, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = restype, argtypes


_H, _U, _I, _B, _D = wintypes.HWND, wintypes.UINT, ctypes.c_int, wintypes.BOOL, wintypes.DWORD
_W, _L, _S, _P = wintypes.WPARAM, wintypes.LPARAM, wintypes.LPCWSTR, ctypes.c_void_p
for _name, _res, *_args in (
    ("EnumWindows", _B, ENUMPROC, _L), ("GetWindowThreadProcessId", _D, _H, ctypes.POINTER(_D)),
    ("GetClassNameW", _I, _H, wintypes.LPWSTR, _I), ("GetWindowTextW", _I, _H, wintypes.LPWSTR, _I),
    ("IsWindow", _B, _H), ("IsWindowVisible", _B, _H), ("IsIconic", _B, _H), ("IsZoomed", _B, _H),
    ("GetWindowRect", _B, _H, ctypes.POINTER(wintypes.RECT)), ("GetForegroundWindow", _H),
    ("FindWindowW", _H, _S, _S), ("ShowWindow", _B, _H, _I), ("ShowWindowAsync", _B, _H, _I),
    ("SetWindowPos", _B, _H, _H, _I, _I, _I, _I, _U), ("GetAncestor", _H, _H, _U),
    ("WindowFromPoint", _H, wintypes.POINT),
    ("GetSystemMetrics", _I, _I), ("SendInput", _U, _U, ctypes.POINTER(INPUT), _I),
    ("PostMessageW", _B, _H, _U, _W, _L), ("RegisterWindowMessageW", _U, _S),
    ("SendMessageTimeoutW", LRESULT, _H, _U, _W, _L, _U, _U, ctypes.POINTER(ctypes.c_size_t)),
    ("GetLastInputInfo", _B, ctypes.POINTER(LASTINPUTINFO)), ("AllowSetForegroundWindow", _B, _D),
    ("SetProcessDpiAwarenessContext", _B, _P), ("RegisterClassW", wintypes.ATOM, ctypes.POINTER(WNDCLASSW)),
    ("CreateWindowExW", _H, _D, _S, _S, _D, _I, _I, _I, _I, _H, wintypes.HMENU, wintypes.HINSTANCE, _P),
    ("DefWindowProcW", LRESULT, _H, _U, _W, _L), ("GetMessageW", _I, ctypes.POINTER(wintypes.MSG), _H, _U, _U),
    ("DispatchMessageW", LRESULT, ctypes.POINTER(wintypes.MSG)), ("UnhookWindowsHookEx", _B, wintypes.HHOOK),
    ("SetWindowsHookExW", wintypes.HHOOK, _I, HOOKPROC, wintypes.HINSTANCE, _D),
    ("CallNextHookEx", LRESULT, wintypes.HHOOK, _I, _W, _L),
):
    _declare(user32, _name, _res, *_args)
for _name, _res, *_args in (
    ("OpenProcess", wintypes.HANDLE, _D, _B, _D), ("CloseHandle", _B, wintypes.HANDLE),
    ("TerminateProcess", _B, wintypes.HANDLE, _U), ("WaitForSingleObject", _D, wintypes.HANDLE, _D),
    ("QueryFullProcessImageNameW", _B, wintypes.HANDLE, _D, wintypes.LPWSTR, ctypes.POINTER(_D)),
    ("CreateToolhelp32Snapshot", wintypes.HANDLE, _D, _D),
    ("Process32FirstW", _B, wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)),
    ("Process32NextW", _B, wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)),
    ("K32GetProcessMemoryInfo", _B, wintypes.HANDLE, ctypes.POINTER(MEMORY_COUNTERS_EX2), _D),
    ("GetProcessTimes", _B, wintypes.HANDLE, *[ctypes.POINTER(ctypes.c_ulonglong)] * 4),
    ("OpenMutexW", wintypes.HANDLE, _D, _B, _S), ("GetTickCount", _D),
    ("GetLongPathNameW", _D, _S, wintypes.LPWSTR, _D), ("GetModuleHandleW", wintypes.HMODULE, _S),
):
    _declare(kernel32, _name, _res, *_args)
_declare(shell32, "Shell_NotifyIconW", _B, _D, ctypes.POINTER(NOTIFYICONDATAW))
_declare(dwmapi, "DwmGetWindowAttribute", ctypes.c_long, _H, _D, _P, _D)
_declare(ntdll, "NtSuspendProcess", ctypes.c_long, wintypes.HANDLE)
_declare(ntdll, "NtResumeProcess", ctypes.c_long, wintypes.HANDLE)


class DesktopError(AssertionError):
    """A condition on the desktop did not come true."""


class Inconclusive(RuntimeError):
    """The test could not create the situation it wants to check: says nothing about the helper."""


def wait_for(condition, timeout: float, what, interval: float = 0.05):
    """Returns the first true value of condition(); raises DesktopError naming `what` after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() >= deadline:
            text = what() if callable(what) else what
            raise DesktopError(f"not within {timeout:g} s: {text} (last value: {value!r})")
        time.sleep(interval)


# Windows ------------------------------------------------------------------------------------------------------------

def enum_windows() -> list[int]:
    found: list[int] = []

    def add(hwnd, _):
        found.append(hwnd)
        return True

    user32.EnumWindows(ENUMPROC(add), 0)
    return found


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def window_title(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buffer, 256)
    return buffer.value


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def exists(hwnd: int) -> bool:
    return bool(user32.IsWindow(hwnd))


def visible(hwnd: int) -> bool:
    return bool(user32.IsWindowVisible(hwnd))


def minimized(hwnd: int) -> bool:
    return bool(user32.IsIconic(hwnd))


def maximized(hwnd: int) -> bool:
    return bool(user32.IsZoomed(hwnd))


def on_screen(hwnd: int) -> bool:
    return visible(hwnd) and not minimized(hwnd)


def foreground() -> int:
    return user32.GetForegroundWindow() or 0


def maximize(hwnd: int) -> None:
    user32.ShowWindow(hwnd, SW_MAXIMIZE)


def move_window(hwnd: int, dx: int, dy: int) -> None:
    left, top, _, _ = window_rect(hwnd)
    user32.SetWindowPos(hwnd, None, left + dx, top + dy, 0, 0, 0x0001 | 0x0004 | 0x0010)  # NOSIZE NOZORDER NOACTIVATE


def window_at(x: int, y: int) -> int:
    hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
    return (user32.GetAncestor(hwnd, 2) or 0) if hwnd else 0


def describe(hwnd: int) -> str:
    if not hwnd or not exists(hwnd):
        return f"{hwnd} (no window)"
    state = "minimized" if minimized(hwnd) else "maximized" if maximized(hwnd) else "normal"
    return (f"{hwnd} [{window_class(hwnd)}] '{window_title(hwnd)}' pid={window_pid(hwnd)} "
            f"visible={visible(hwnd)} {state} {window_rect(hwnd)}")


def send_message(hwnd: int, message: int, wparam: int = 0, lparam: int = 0, timeout_ms: int = 2000):
    """The answer to a message, or None when the window did not answer in time."""
    result = ctypes.c_size_t()
    ok = user32.SendMessageTimeoutW(hwnd, message, wparam, lparam, 0, timeout_ms, ctypes.byref(result))
    return result.value if ok else None


def caption_button(hwnd: int, position: int) -> tuple[int, int]:
    """Center of a caption button of a window with the standard frame, whose three buttons have the same width.

    The place comes from the window manager. The answers to WM_NCHITTEST do not fit here: DefWindowProc still answers
    a sent message with the narrower buttons of older Windows versions.
    """
    r = wintypes.RECT()
    code = dwmapi.DwmGetWindowAttribute(hwnd, 5, ctypes.byref(r), ctypes.sizeof(r))  # DWMWA_CAPTION_BUTTON_BOUNDS
    if code or r.right <= r.left:
        raise Inconclusive(f"no caption buttons on {describe(hwnd)}")
    left, top, _, _ = window_rect(hwnd)
    return left + r.left + (r.right - r.left) * (2 * position + 1) // 6, top + (r.top + r.bottom) // 2


# Input --------------------------------------------------------------------------------------------------------------

def _mouse(flags: int, x: int = 0, y: int = 0) -> INPUT:
    item = INPUT(type=0)
    if flags & 0x8000:  # absolute coordinates cover the whole virtual screen as 0..65535
        vx, vy, vw, vh = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))
        x, y = (((x - vx) * 65536 + vw - 1) // vw), (((y - vy) * 65536 + vh - 1) // vh)
    item.u.mi = MOUSEINPUT(x, y, 0, flags, 0, 0)
    return item


def _send(*items: INPUT) -> None:
    array = (INPUT * len(items))(*items)
    if user32.SendInput(len(items), array, ctypes.sizeof(INPUT)) != len(items):
        raise Inconclusive(f"SendInput failed: error {ctypes.get_last_error()}")


def mouse_move(x: int, y: int) -> None:
    _send(_mouse(0x0001 | 0x8000 | 0x4000, x, y))


last_click: tuple[float, int | None] = (0.0, None)  # when the last left click was made, and on which window


def click(x: int, y: int, on: int | None = None, right: bool = False, hold: float = 0.04) -> None:
    """A real click. With `on`, first makes sure that this top-level window is the one under the pointer."""
    global last_click
    if on is not None and window_at(x, y) != on:
        prepare_desktop()  # the terminal of the hosted runner can come up at any time
        found = window_at(x, y)
        if found != on:
            raise Inconclusive(f"({x},{y}) belongs to {describe(found)}, not to {describe(on)}")
    down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
    if not right:
        last_click = time.time(), on
    _send(_mouse(0x0001 | 0x8000 | 0x4000, x, y), _mouse(down))
    time.sleep(hold)
    _send(_mouse(up))


def press_keys(*codes: int) -> None:
    def key(code, flags):
        item = INPUT(type=1)
        item.u.ki = KEYBDINPUT(code, 0, flags, 0, 0)
        return item

    for code in codes:
        _send(key(code, 0))
        time.sleep(0.03)
    for code in reversed(codes):
        _send(key(code, 2))
        time.sleep(0.03)


def idle_seconds() -> float:
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    user32.GetLastInputInfo(ctypes.byref(info))
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


# Processes ----------------------------------------------------------------------------------------------------------

def processes() -> list[tuple[int, str]]:
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    found = []
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        found.append((entry.th32ProcessID, entry.szExeFile))
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return found


class ProcessHandle:
    """Keeps a process open, so its id cannot be reused while a test talks about it."""

    def __init__(self, pid: int, access: int = 0x1000 | 0x00100000):  # query limited information, synchronize
        self.pid = pid
        self._handle = kernel32.OpenProcess(access, False, pid)
        if not self._handle:
            raise DesktopError(f"process {pid} cannot be opened: error {ctypes.get_last_error()}")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        kernel32.CloseHandle(self._handle)

    def alive(self) -> bool:
        return kernel32.WaitForSingleObject(self._handle, 0) != 0

    def image(self) -> str:
        buffer, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        kernel32.QueryFullProcessImageNameW(self._handle, 0, buffer, ctypes.byref(size))
        return buffer.value

    def shared_commit(self) -> int:
        counters = MEMORY_COUNTERS_EX2()
        counters.cb = ctypes.sizeof(counters)
        if not kernel32.K32GetProcessMemoryInfo(self._handle, ctypes.byref(counters), counters.cb):
            return -1
        return counters.SharedCommitUsage

    def cpu_seconds(self) -> float:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        kernel32.GetProcessTimes(self._handle, *[ctypes.byref(t) for t in times])
        return (times[2].value + times[3].value) / 1e7


def alive(pid: int) -> bool:
    try:
        with ProcessHandle(pid) as process:
            return process.alive()
    except DesktopError:
        return False


def terminate(pid: int) -> None:
    handle = kernel32.OpenProcess(0x0001 | 0x00100000, False, pid)
    if handle:
        kernel32.TerminateProcess(handle, 1)
        kernel32.WaitForSingleObject(handle, 5000)
        kernel32.CloseHandle(handle)


class Suspended:
    """Suspends all threads of a process for the length of a with block."""

    def __init__(self, pid: int):
        self._handle = kernel32.OpenProcess(0x0800, False, pid)

    def __enter__(self):
        if not self._handle or ntdll.NtSuspendProcess(self._handle) != 0:
            raise Inconclusive("the helper process cannot be suspended")

    def __exit__(self, *_):
        ntdll.NtResumeProcess(self._handle)
        kernel32.CloseHandle(self._handle)


class ClockMoved:
    """Sets the clock of Windows forward or back for the length of a with block.

    The services that would correct it within seconds stand still meanwhile.
    """

    def __init__(self, hours: int):
        self._hours = hours
        self._services: list[str] = []

    @staticmethod
    def _powershell(command: str) -> str:
        return subprocess.run([POWERSHELL, "-NoProfile", "-Command", command], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout

    def _moved(self) -> bool:
        shift = (time.time() - self._clock) - (time.monotonic() - self._passed)
        return abs(shift - self._hours * 3600) < 60

    def __enter__(self):
        self._services = self._powershell(
            "Get-Service w32time, vmictimesync -ErrorAction SilentlyContinue | Where-Object Status -eq Running | "
            "ForEach-Object { Stop-Service $_ -Force -WarningAction SilentlyContinue; $_.Name }").split()
        self._clock, self._passed = time.time(), time.monotonic()
        self._powershell(f"$null = Set-Date (Get-Date).AddHours({self._hours})")
        if not self._moved():
            self._start_services()
            raise Inconclusive("the clock could not be set")

    def __exit__(self, kind, *_):
        moved = self._moved()
        if moved:
            self._powershell(f"$null = Set-Date (Get-Date).AddHours({-self._hours})")
        self._start_services()
        if not moved and kind is None:
            raise Inconclusive("the clock did not stay where the test put it")

    def _start_services(self) -> None:
        for name in self._services:
            self._powershell(f"Start-Service {name}")


def remove_mouse_hooks(handles: int = 8192, uses: int = 1024) -> int:
    """Removes the mouse hooks of other processes the way Windows does it: their owners are not told.

    A hook handle is a small slot number with a use counter in its upper half, so trying the low values of both finds
    it. This takes other hooks on the desktop with it, so it is only for a throw-away desktop.
    """
    unhook, removed = user32.UnhookWindowsHookEx, 0
    for use in range(1, uses):
        for handle in range((use << 16) + 1, (use << 16) + handles):
            removed += unhook(handle)
    return removed


# Taskbar, menus, screenshots ----------------------------------------------------------------------------------------

class UiAutomation:
    """One uia.ps1 process; see that file for the commands."""

    def __init__(self):
        self._process = subprocess.Popen(
            [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File", str(HERE / "uia.ps1")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self._lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self._answer(60)

    def _read(self):
        for line in self._process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _answer(self, timeout: float) -> dict:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            line = None
        if line is None:
            raise Inconclusive("UI Automation helper gave no answer")
        answer = json.loads(line.decode("utf-8"))
        if "error" in answer:
            raise Inconclusive(f"UI Automation: {answer['error']}")
        return answer

    def ask(self, command: str, timeout: float = 30) -> dict:
        self._process.stdin.write((command + "\n").encode("utf-8"))
        self._process.stdin.flush()
        return self._answer(timeout)

    def taskbar_names(self) -> list[str]:
        names = self.ask("buttons")["names"]
        if not names:  # there is always a Start button or a pinned program
            raise Inconclusive("the taskbar cannot be read")
        return names

    def close(self):
        self._process.stdin.close()
        try:
            self._process.wait(5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._process.stdout.close()


class TrayArea:
    """Stands in for Explorer's tray icon button.

    Windows puts new icons into the overflow area, which has no stable place on the screen. This small top-most
    window takes the real click instead and does what Explorer does then: it lets the owner of the icon take the
    foreground and posts the icon's callback message.
    """

    X, Y, SIZE = 8, 600, 40

    def __init__(self):
        self.hwnd = 0
        self._target = None
        self._handled = threading.Event()
        self._ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        if not self._ready.wait(10) or not self.hwnd:
            raise Inconclusive("the stand-in for the tray area could not be created")

    def _run(self):
        self._proc = WNDPROC(self._message)
        instance = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW(lpfnWndProc=self._proc, hInstance=instance, hbrBackground=14, lpszClassName="DesktopTestTray")
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0x00000088, "DesktopTestTray", "", 0x90800000,  # topmost tool window, popup
                                           self.X, self.Y, self.SIZE, self.SIZE, None, None, instance, None) or 0
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))

    def _message(self, hwnd, message, wparam, lparam):
        if message in (WM_LBUTTONUP, WM_RBUTTONUP) and self._target:
            pid, icon_window, icon_id = self._target
            self.allowed = bool(user32.AllowSetForegroundWindow(pid))
            down = WM_LBUTTONDOWN if message == WM_LBUTTONUP else WM_RBUTTONDOWN
            user32.PostMessageW(icon_window, WM_TRAY_CALLBACK, icon_id, down)
            user32.PostMessageW(icon_window, WM_TRAY_CALLBACK, icon_id, message)
            self._handled.set()
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def click(self, pid: int, icon: tuple[int, int], right: bool = False) -> None:
        self._target = (pid, *icon)
        self._handled.clear()
        middle = self.SIZE // 2
        user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x0013)  # top-most again, no move, no size, no activation
        click(self.X + middle, self.Y + middle, on=self.hwnd, right=right)
        if not self._handled.wait(5):
            raise Inconclusive("the click on the stand-in for the tray icon did not arrive")


class PassedClicks:
    """Hears the left clicks that the helper lets through: Windows asks the newest mouse hook first, and this one is older."""

    def __init__(self):
        self.heard = []  # for every press and release: the time, the window under the pointer, and its class
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        ready.wait(10)

    def _run(self, ready):
        self._proc = HOOKPROC(self._heard)
        user32.SetWindowsHookExW(14, self._proc, kernel32.GetModuleHandleW(None), 0)
        ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))

    def _heard(self, code, wparam, lparam):
        if code >= 0 and wparam in (WM_LBUTTONDOWN, WM_LBUTTONUP):
            x, y = ctypes.cast(lparam, ctypes.POINTER(ctypes.c_long))[0:2]
            top = window_at(x, y)
            self.heard.append((time.time(), top, window_class(top)))
        return user32.CallNextHookEx(None, code, wparam, lparam)


# Browser ------------------------------------------------------------------------------------------------------------

def long_path(path) -> pathlib.Path:
    buffer = ctypes.create_unicode_buffer(1024)
    return pathlib.Path(buffer.value if kernel32.GetLongPathNameW(str(path), buffer, 1024) else str(path))


def compile_browser(folder: pathlib.Path) -> None:
    """Compiles FakeBrowser.cs to <folder>/browser.exe and <folder>/cli.exe with the compiler of .NET Framework 4."""
    base = WINDIR / "Microsoft.NET"
    found = [p for name in ("FrameworkArm64", "Framework64", "Framework")
             for p in [base / name / "v4.0.30319" / "csc.exe"] if p.is_file()]
    if not found:
        raise Inconclusive("the C# compiler of .NET Framework 4 is missing")
    for name, extra in (("browser.exe", []), ("cli.exe", ["/define:CLI"])):
        done = subprocess.run([str(found[0]), "/nologo", "/warn:0", "/target:winexe", "/platform:anycpu",
                               f"/out:{folder / name}", *extra, str(HERE / "FakeBrowser.cs")],
                              capture_output=True, text=True, errors="replace", timeout=120)
        if done.returncode:
            raise Inconclusive(f"FakeBrowser.cs does not compile: {done.stdout}{done.stderr}")


class FakeBrowser:
    """A copy of the compiled fake browser in its own folder, with its settings and its event log."""

    def __init__(self, compiled: pathlib.Path, root: pathlib.Path, cli: bool = False, **settings):
        self.exe = root / "cli" / "aside.exe" if cli else root / "Aside" / "Application" / "Aside.exe"
        self.exe.parent.mkdir(parents=True)
        shutil.copyfile(compiled / ("cli.exe" if cli else "browser.exe"), self.exe)
        self._settings: dict = {}
        self._children: list[subprocess.Popen] = []
        self.configure(**settings)

    def configure(self, **settings) -> None:
        self._settings.update(settings)
        temp = self.exe.with_name("settings.tmp")
        temp.write_text("".join(f"{k}={v}\n" for k, v in self._settings.items()), encoding="utf-8")
        for _ in range(50):
            try:
                os.replace(temp, self.exe.with_name("settings.ini"))
                return
            except PermissionError:  # the browser is reading the file
                time.sleep(0.01)
        raise Inconclusive("the settings of the fake browser could not be written")

    def start(self, *args: str) -> None:
        self._children.append(subprocess.Popen([str(self.exe), *args], stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def events(self, name: str | None = None) -> list[tuple[int, int, str, str]]:
        """(unix ms, process id, event, details) in order; only events called `name` when given."""
        try:
            text = self.exe.with_name("events.log").read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        rows = []
        for line in text.splitlines():
            ms, pid, what, *details = line.split(" ", 3)
            if name is None or what == name:
                rows.append((int(ms), int(pid), what, details[0] if details else ""))
        return rows

    def pids(self) -> list[int]:
        found = []
        for pid, name in processes():
            if name.lower() == "aside.exe":
                try:
                    with ProcessHandle(pid) as process:
                        if process.alive() and process.image().lower() == str(self.exe).lower():
                            found.append(pid)
                except DesktopError:
                    pass
        return found

    def windows(self) -> list[int]:
        pids = self.pids()
        return [h for h in enum_windows() if window_pid(h) in pids and window_class(h) == BROWSER_CLASS]

    def wait_windows(self, count: int = 1, timeout: float = 20) -> list[int]:
        """The windows in the order they were opened, once there are `count` of them and all are on the screen."""
        def ready():
            found = self.windows()
            opened = [int(e[3]) for e in self.events("window")]
            if len(found) == count and all(on_screen(h) and h in opened for h in found):
                return sorted(found, key=opened.index)
            return None

        return wait_for(ready, timeout, f"{count} browser window(s) on the screen")

    def end(self) -> None:
        for pid in self.pids():
            terminate(pid)
        for child in self._children:
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


# Helper -------------------------------------------------------------------------------------------------------------

def helper_listeners() -> list[int]:
    return [h for h in enum_windows() if window_title(h) == LISTENER_TITLE]


def helper_running() -> bool:
    handle = kernel32.OpenMutexW(0x00100000, False, MUTEX_NAME)
    if handle:
        kernel32.CloseHandle(handle)
    return bool(handle or helper_listeners())


def find_tray_icon(pid: int) -> tuple[int, int] | None:
    """(window, id) of the tray icon that the shell knows for this process.

    A change request without any change (NIM_MODIFY, no flags) succeeds only for an icon that exists. Unlike
    Shell_NotifyIconGetRect this also works for the overflow area of Windows Server 2022.
    """
    for hwnd in enum_windows():
        if window_pid(hwnd) != pid:
            continue
        for icon_id in range(0, 6):
            who = NOTIFYICONDATAW(hWnd=hwnd, uID=icon_id)
            who.cbSize = ctypes.sizeof(who)
            if shell32.Shell_NotifyIconW(1, ctypes.byref(who)):
                return hwnd, icon_id
    return None


class Helper:
    """close-to-tray.ps1 of the repository under test, started like its launcher starts it."""

    def __init__(self, repo: pathlib.Path, work: pathlib.Path, browser_exe: pathlib.Path, tray: TrayArea,
                 prefs: dict | None = None, options: tuple[str, ...] = ()):
        self.script = repo / "close-to-tray.ps1"
        self.prefs = work / "prefs.json"
        self.output = work / "helper-output.txt"
        self._tray = tray
        self._common = ["-PrefsPath", str(self.prefs), "-StartupDir", str(work / "startup")]
        self._command = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-WindowStyle", "Hidden",
                         "-File", str(self.script), *self._common, "-AsideExe", str(browser_exe), *options]
        self.pid = 0
        self._last_tray_click = 0.0
        self.process: subprocess.Popen | None = None
        if prefs is not None:
            self.prefs.write_text(json.dumps(prefs), encoding="utf-8")

    def launch(self) -> subprocess.Popen:
        with open(self.output, "ab") as output:
            return subprocess.Popen(self._command, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                    creationflags=subprocess.CREATE_NO_WINDOW)

    def start(self) -> "Helper":
        self.process = self.launch()
        self.attach()
        return self

    def attach(self, timeout: float = 60) -> None:
        """Waits until a helper answers messages and has its tray icon."""
        def ready():
            if self.process is not None and self.process.poll() is not None:
                raise DesktopError(f"the helper ended at start: {self.output.read_text('utf-8', 'replace')}")
            listeners = helper_listeners()
            return listeners and send_message(listeners[0], WM_NULL, timeout_ms=1000) is not None and listeners[0]

        self.listener = wait_for(ready, timeout, "the helper answers on its listener window", 0.1)
        self.pid = window_pid(self.listener)
        self.icon()

    def icon(self, timeout: float = 20) -> tuple[int, int]:
        return wait_for(lambda: find_tray_icon(self.pid), timeout, "the helper has a tray icon", 0.1)

    def tray_click(self) -> None:
        """A left click. Never sooner than 600 ms after the last one came: the helper takes a double click as one click."""
        icon = self.icon()  # Explorer now and then takes 0.4 s for the answer, so ask before the pause, not after it
        time.sleep(max(0.0, self._last_tray_click + 0.6 - time.monotonic()))
        self._tray.click(self.pid, icon)
        self._last_tray_click = time.monotonic()

    def menu_item(self, uia: UiAutomation, *names: str) -> dict:
        """Opens the tray menu with a right click and returns the item with one of these names."""
        self._tray.click(self.pid, self.icon(), right=True)
        seen: list[str] = []

        def find():
            for hwnd in enum_windows():
                if window_pid(hwnd) == self.pid and visible(hwnd):
                    seen.append(describe(hwnd))
                    for item in uia.ask(f"menu {hwnd}")["items"]:
                        seen.append(item["name"])
                        if item["name"] in names:
                            return item
            return None

        return wait_for(find, 10, lambda: f"menu item {names} among {sorted(set(seen))}", 0.2)

    def answers_within(self, ms: int) -> bool:
        return send_message(self.listener, WM_NULL, timeout_ms=ms) is not None

    def post(self, command: str) -> None:
        """What the one-shot options do, without starting PowerShell."""
        user32.PostMessageW(self.listener, user32.RegisterWindowMessageW(COMMAND_MESSAGE), COMMANDS[command], 0)

    def run(self, option: str) -> dict:
        """Runs the script with a one-shot option such as -Stop and returns its JSON answer."""
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File",
                               str(self.script), *self._common, option, "-Json"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        if done.returncode:
            raise DesktopError(f"{option} ended with {done.returncode}: {done.stdout}{done.stderr}")
        return json.loads(done.stdout)

    def alive(self) -> bool:
        return alive(self.pid)

    def end(self) -> None:
        """Ends every helper on this desktop; the tests refuse to start when there is one that is not theirs."""
        for listener in helper_listeners():
            self.listener, pid = listener, window_pid(listener)
            self.post("stop")
            deadline = time.monotonic() + 5
            while alive(pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            terminate(pid)
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()


# Desktop ------------------------------------------------------------------------------------------------------------

def prepare_desktop() -> list[str]:
    """Moves windows out of the way that cover the desktop of a hosted runner; returns what was done."""
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    done = []
    for hwnd in enum_windows():
        if not on_screen(hwnd):
            continue
        name = window_class(hwnd)
        if name == "Shell_OOBEProxy":
            user32.ShowWindowAsync(hwnd, SW_HIDE)
        elif name in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
            user32.ShowWindowAsync(hwnd, SW_SHOWMINNOACTIVE)
        else:
            continue
        done.append(describe(hwnd))
        deadline = time.monotonic() + 5
        while on_screen(hwnd) and time.monotonic() < deadline:  # if it stays, click() says what is in the way
            time.sleep(0.05)
    return done


def running_windows(names: list[str], title: str) -> int:
    """How many windows the taskbar shows for the fake browser, from the names of its buttons.

    Windows calls a button "<title> - 1 running window" or, for a group, "<program> - 2 running windows".
    """
    total = 0
    for name in names:
        if title in name or "Fake browser for desktop tests" in name:
            match = re.search(r"(\d+) running window", name)
            total += int(match.group(1)) if match else 1
    return total


def temp_folder() -> pathlib.Path:
    return long_path(tempfile.mkdtemp(prefix="ctt-desktop-"))
