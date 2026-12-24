"""Desktop tests: the real helper, a fake browser with real windows, real mouse and keyboard input.

They start programs, move the mouse, restart Explorer, change the clock for a few seconds and use the helper's fixed
mutex, so they run only when CLOSE_TO_TRAY_DESKTOP=1 is set and are meant for a throw-away desktop such as a
GitHub-hosted Windows runner.

    CLOSE_TO_TRAY_DESKTOP=1     run them
    CTT_REPO=<folder>           test the scripts of this folder instead of this repository (an older version)
    CTT_GROUP=<name>            run one group of GROUPS only ("smoke" or "repeat" also work)
    CTT_CASES=01 04a            run these cases only
    CTT_EXPECT_FAIL=04 07       cases that are known to fail for the version under test
    CTT_ARTIFACTS=<folder>      where screenshots of failures go
    CTT_REPEAT=<n>              also repeat the click cases n times and count the failures
    CTT_RELEASE_VERSION=0.4.1   the release that the upgrade case starts from
    CTT_CPU_LIMIT_SECONDS=<n>   upper bound for the CPU time of the idle helper in 30 s
"""
from __future__ import annotations

import functools
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
import urllib.request
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = pathlib.Path(os.environ.get("CTT_REPO") or HERE.parent).resolve()
ENABLED = sys.platform == "win32" and os.environ.get("CLOSE_TO_TRAY_DESKTOP") == "1"
EXPECT_FAIL = set(os.environ.get("CTT_EXPECT_FAIL", "").split())
REPEAT = int(os.environ.get("CTT_REPEAT") or 0)
TRIES = 3
RELEASE = os.environ.get("CTT_RELEASE_VERSION") or "0.4.1"
RELEASE_URL = "https://github.com/Technoetic/close-to-tray-helper/releases/download/v{0}/{1}"

# Case numbers per job. Every case is in exactly one group; "smoke" repeats some for other Windows images.
GROUPS = {
    "clicks": ["01", "02", "03", "04a", "04b", "05a", "05b", "06", "08a", "09a", "09b", "21", "22"],
    "recovery": ["07", "08b", "10", "11", "16", "17", "18", "20", "23"],
    "restart": ["13", "14", "15", "19"],
    "restart-off": ["12a", "12b", "12c"],
}
SMOKE = ["01", "02", "04a", "04b", "05a", "05b", "06", "17", "21", "22", "23"]


def menu_exit() -> tuple[str, str]:
    """The last item of the tray menu in English and in Korean. Since v0.5.0 it shows the version."""
    found = re.search(r"^\$HelperVersion = '([\d.]+)'", (REPO / "close-to-tray.ps1").read_text("utf-8"), re.M)
    version = found.group(1) + " " if found else ""
    return (f"Exit tray helper {version}(restore windows)",
            f"\ud2b8\ub808\uc774 \ub3c4\uc6b0\ubbf8 {version}\uc885\ub8cc (\ube0c\ub77c\uc6b0\uc800 \ucc3d \ubcf5\uc6d0)")


if ENABLED:
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.path.insert(0, str(HERE / "desktop"))
    import desktop
    from desktop import FakeBrowser, Helper, Inconclusive, wait_for


def case_number(name: str) -> str:
    match = re.match(r"test_(\d\d[a-z]?)_", name)
    return match.group(1) if match else ""


def desktop_case(method):
    """Collects evidence when a case fails, and turns the known failures of CTT_EXPECT_FAIL around.

    unittest.expectedFailure is not used because it would also accept a test that could not create its situation.
    A case that could not create its situation (another program was in the way) says nothing about the helper, so it
    starts again, up to TRIES times. A case in which the helper did something wrong never gets a
    second try.
    """
    number = case_number(method.__name__)

    @functools.wraps(method)
    def wrapper(self):
        for attempt in range(1, TRIES + 1):
            started = time.monotonic()
            try:
                method(self)
                break
            except Exception as error:
                unclear = isinstance(error, Inconclusive) or isinstance(error, AssertionError) and self.click_got_lost()
                print(f"\nCASE {number} {'inconclusive' if unclear else 'failed'} after "
                      f"{time.monotonic() - started:.1f} s", flush=True)
                traceback.print_exc(file=sys.stdout)
                self.print_evidence(method.__name__)
                if number in EXPECT_FAIL and isinstance(error, AssertionError):
                    self.skipTest(f"known failure of this version: {error}")
                if not unclear or attempt == TRIES:
                    raise
            print(f"CASE {number} starts again", flush=True)
            self.doCleanups()
            self.setUp()
        print(f"\nCASE {number} passed in {time.monotonic() - started:.1f} s", flush=True)
        if number in EXPECT_FAIL:
            self.fail("passed although CTT_EXPECT_FAIL names it as a known failure")

    return wrapper


class DesktopCase(unittest.TestCase):
    """Set-up shared by all cases: a fresh folder, and an end for everything that was started."""

    @classmethod
    def setUpClass(cls):
        others = [f"{name} ({pid})" for pid, name in desktop.processes() if name.lower() == "aside.exe"]
        if desktop.helper_running() or others:
            raise RuntimeError("Refusing to run: a tray helper or a browser named Aside is already running here "
                               f"({', '.join(others) or 'helper'}). These tests need a desktop of their own.")
        cls.compiled = desktop.temp_folder()
        cls.addClassCleanup(shutil.rmtree, cls.compiled, True)
        desktop.prepare_desktop()  # before the first window of this process: it also sets the DPI awareness
        desktop.compile_browser(cls.compiled)
        cls.uia = desktop.UiAutomation()
        cls.addClassCleanup(cls.uia.close)
        cls.tray = desktop.TrayArea()
        cls.passed = desktop.PassedClicks()  # before the first helper
        cls.artifacts = pathlib.Path(os.environ.get("CTT_ARTIFACTS") or tempfile.gettempdir()).resolve()
        cls.artifacts.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        for moved in desktop.prepare_desktop():
            print("moved out of the way:", moved)
        self.work = desktop.temp_folder()
        self.addCleanup(shutil.rmtree, self.work, True)
        self.browser = None
        self.helper = None

    def print_evidence(self, name: str) -> None:
        try:
            print("foreground:", desktop.describe(desktop.foreground()))
            for hwnd in filter(desktop.on_screen, desktop.enum_windows()):
                print("    on the screen:", desktop.describe(hwnd))
            if self.browser is not None:
                for hwnd in self.browser.windows():
                    print("browser window:", desktop.describe(hwnd))
                print("browser log:")
                for event in self.browser.events()[-40:]:
                    print("   ", *event)
            if self.helper is not None:
                print(f"helper: pid {self.helper.pid}, alive {self.helper.alive()}")
            print("taskbar:", self.uia.taskbar_names())
            shot = self.artifacts / f"{name}.png"
            self.uia.ask(f"shot {shot}")
            print("screenshot:", shot, flush=True)
        except Exception as error:  # evidence must never hide the failure itself
            print("evidence is incomplete:", repr(error), flush=True)

    def click_got_lost(self) -> bool:
        """True if another window came up at the place of the last click and took it.

        On the Windows 11 runner its terminal does that once in a few thousand clicks, milliseconds after desktop.click()
        has looked, with a helper and without one. Every other click that does not reach the browser is a failure.
        """
        when, window = desktop.last_click
        if self.browser is None or window in (None, self.tray.hwnd):
            return False
        if any(ms > when * 1000 - 50 and hwnd == str(window) for ms, _, _, hwnd in self.browser.events("press")):
            return False
        others = [f"{hwnd} [{name}]" for at, hwnd, name in self.passed.heard if at >= when and hwnd != window]
        if others:
            print("the click went to another window that had just come up:", *others)
        return bool(others)

    # Actions

    def start_browser(self, windows: int = 1, **settings) -> list[int]:
        self.make_browser(windows=windows, **settings)
        self.browser.start()
        return self.browser.wait_windows(windows)

    def make_browser(self, **settings) -> FakeBrowser:
        self.browser = FakeBrowser(self.compiled, self.work, **settings)
        self.addCleanup(self.browser.end)
        return self.browser

    def make_helper(self, *options: str, prefs: dict | None = None) -> Helper:
        self.helper = Helper(REPO, self.work, self.browser.exe, self.tray, prefs, options)
        self.addCleanup(self.helper.end)
        return self.helper

    def start_helper(self, *options: str, prefs: dict | None = None) -> Helper:
        return self.make_helper(*options, prefs=prefs).start()

    def click_close(self, hwnd: int) -> None:
        x, y = desktop.caption_button(hwnd, desktop.CLOSE)
        desktop.click(x, y, on=hwnd)

    # Checks

    def taskbar_windows(self) -> int:
        return desktop.running_windows(self.uia.taskbar_names(), "FakePage")

    def wait_taskbar(self, count: int, timeout: float = 8) -> None:
        wait_for(lambda: self.taskbar_windows() == count, timeout,
                 lambda: f"{count} browser window(s) in the taskbar; buttons: {self.uia.taskbar_names()}", 0.2)

    def not_closed(self, hwnd: int) -> None:
        self.assertTrue(desktop.exists(hwnd), "the browser window was closed")
        closes = [e for e in self.browser.events("close") if e[3].startswith(f"{hwnd} ")]
        self.assertEqual(closes, [], "the browser was asked to close")

    def wait_in_tray(self, hwnd: int, timeout: float = 5) -> None:
        """Minimized, without a taskbar button, and still the same living window."""
        def hidden():
            self.not_closed(hwnd)
            return desktop.minimized(hwnd)

        wait_for(hidden, timeout, lambda: f"the window is minimized: {desktop.describe(hwnd)}", 0.02)
        self.wait_taskbar(0)
        self.not_closed(hwnd)

    def wait_open(self, hwnd: int, timeout: float = 5) -> None:
        """On the screen, in front, with its taskbar button."""
        wait_for(lambda: desktop.on_screen(hwnd), timeout, lambda: f"the window is on the screen: {desktop.describe(hwnd)}")
        wait_for(lambda: desktop.foreground() == hwnd, timeout,
                 lambda: f"the window is in front; in front is {desktop.describe(desktop.foreground())}")
        self.wait_taskbar(1)

    def close_and_reopen(self, hwnd: int) -> None:
        self.click_close(hwnd)
        self.wait_in_tray(hwnd)
        self.helper.tray_click()
        self.wait_open(hwnd)

    def close_first_then_second(self, first: int, second: int) -> float:
        """Closes `first` with its X, then clicks the X of `second` at once. Returns the time between the two."""
        x, y = desktop.caption_button(second, desktop.CLOSE)
        self.click_close(first)
        wait_for(lambda: not desktop.exists(first), 5, "the first window closes normally", 0.001)
        gone = time.monotonic()
        desktop.click(x, y, on=second)
        gap = time.monotonic() - gone - 0.04  # without the time the button is held
        if gap > 0.15:
            raise Inconclusive(f"the second click came {gap:.3f} s after the first window was gone")
        return gap


@unittest.skipUnless(ENABLED, "set CLOSE_TO_TRAY_DESKTOP=1 on a desktop that nobody uses")
class DesktopTests(DesktopCase):

    # Close button, minimize button, tray icon

    @desktop_case
    def test_01_close_button_hides_the_only_window_and_a_tray_click_brings_it_back(self):
        window, = self.start_browser()
        self.wait_taskbar(1)
        self.start_helper()
        self.close_and_reopen(window)

    @desktop_case
    def test_02_minimize_button_removes_the_taskbar_button(self):
        window, = self.start_browser()
        self.start_helper()
        self.wait_taskbar(1)
        desktop.click(*desktop.caption_button(window, desktop.MINIMIZE), on=window)
        self.wait_in_tray(window)

    @desktop_case
    def test_03_alt_f4_closes_the_browser_normally(self):
        window, = self.start_browser()
        self.start_helper()
        left, top, right, bottom = desktop.window_rect(window)
        desktop.click((left + right) // 2, (top + bottom) // 2, on=window)
        wait_for(lambda: desktop.foreground() == window, 5, "the browser has the keyboard")
        desktop.press_keys(0x12, 0x73)
        wait_for(lambda: not self.browser.pids(), 5, "the browser ends")
        self.assertEqual([e[2] for e in self.browser.events()][-3:], ["close", "destroyed", "exit"])

    @desktop_case
    def test_04a_with_two_windows_the_close_button_closes_one_normally(self):
        first, second = self.start_browser(windows=2)
        self.start_helper()
        self.click_close(first)
        wait_for(lambda: not desktop.exists(first), 5, "the first window closes normally")
        time.sleep(1)
        self.not_closed(second)
        self.assertTrue(desktop.on_screen(second))
        self.click_close(second)
        self.wait_in_tray(second)

    @desktop_case
    def test_04b_close_button_of_the_last_window_hides_it_right_after_the_other_closed(self):
        # Whether an outdated window list is noticed depends on the moment, so this goes through several rounds.
        first, second = self.start_browser(windows=2)
        self.start_helper()
        for number in range(1, 5):
            time.sleep(1)  # the helper has seen both windows
            gap = self.close_first_then_second(first, second)
            print(f"round {number}: second click {gap * 1000:.0f} ms after the first window was gone")
            self.wait_in_tray(second)
            self.helper.tray_click()
            self.wait_open(second)
            self.browser.start()  # opens one more window in the same process
            first = next(h for h in self.browser.wait_windows(2) if h != second)

    # Leaving the helper

    def check_exit(self, *options: str, leave) -> None:
        window, = self.start_browser()
        self.start_helper(*options)
        self.click_close(window)
        wait_for(lambda: not desktop.on_screen(window), 5, "the window is hidden")
        self.wait_taskbar(0)
        leave()
        wait_for(lambda: not self.helper.alive(), 10, "the helper ends")
        self.assertTrue(desktop.visible(window), "the window stays invisible")
        self.wait_taskbar(1)
        self.not_closed(window)

    @desktop_case
    def test_05a_stop_gives_the_window_back_and_ends_the_helper(self):
        self.check_exit(leave=lambda: self.assertTrue(self.helper.run("-Stop")["sent"]))

    @desktop_case
    def test_05b_stop_gives_an_invisible_window_back(self):
        self.check_exit("-Mode", "HideWindow", leave=lambda: self.assertTrue(self.helper.run("-Stop")["sent"]))

    @desktop_case
    def test_06_exit_item_of_the_tray_menu_gives_the_window_back_and_ends_the_helper(self):
        def leave():
            item = self.helper.menu_item(self.uia, *menu_exit())
            self.assertTrue(item["enabled"])
            desktop.click(item["x"], item["y"])

        self.check_exit(leave=leave)

    # Mode HideWindow

    def hide_completely_and_kill_the_helper(self, window: int) -> None:
        self.start_helper("-Mode", "HideWindow")
        self.click_close(window)
        wait_for(lambda: not desktop.visible(window), 5, "the window is invisible")
        self.not_closed(window)
        desktop.terminate(self.helper.pid)
        self.assertFalse(desktop.visible(window))

    def check_only_window(self, window: int) -> None:
        time.sleep(1)
        self.assertEqual(self.browser.windows(), [window], "another browser window was opened instead")

    @desktop_case
    def test_07_a_new_helper_shows_the_window_that_a_killed_helper_left_invisible(self):
        window, = self.start_browser()
        self.hide_completely_and_kill_the_helper(window)
        self.start_helper("-Mode", "HideWindow")
        self.helper.run("-Show")
        self.wait_open(window)
        self.check_only_window(window)

    @desktop_case
    def test_08a_a_maximized_window_comes_back_maximized_from_mode_hidewindow(self):
        window, = self.start_browser()
        desktop.maximize(window)
        wait_for(lambda: desktop.maximized(window), 5, "the window is maximized")
        self.start_helper("-Mode", "HideWindow")
        self.click_close(window)
        wait_for(lambda: not desktop.visible(window), 5, "the window is invisible")
        self.not_closed(window)
        self.helper.tray_click()
        self.wait_open(window)
        self.assertTrue(desktop.maximized(window), desktop.describe(window))

    @desktop_case
    def test_08b_a_maximized_window_comes_back_maximized_after_the_helper_was_killed(self):
        window, = self.start_browser()
        desktop.maximize(window)
        wait_for(lambda: desktop.maximized(window), 5, "the window is maximized")
        self.hide_completely_and_kill_the_helper(window)
        self.start_helper("-Mode", "HideWindow")
        self.helper.tray_click()
        self.wait_open(window)
        self.check_only_window(window)
        self.assertTrue(desktop.maximized(window), desktop.describe(window))

    # A slow or blocked browser

    def slow_hit_tests(self, ms: int = 150) -> None:
        self.browser.configure(hittest_delay_ms=ms)
        wait_for(lambda: self.browser.events("hittest_delay"), 5, "the fake browser is slow")

    @desktop_case
    def test_09a_close_button_hides_a_slow_window_right_after_it_was_moved(self):
        window, = self.start_browser()
        self.start_helper()
        x, y = desktop.caption_button(window, desktop.CLOSE)
        self.slow_hit_tests()
        time.sleep(3)  # the helper knows the button at the old place
        desktop.move_window(window, 60, 50)
        desktop.click(x + 60, y + 50, on=window)
        self.wait_in_tray(window)

    @desktop_case
    def test_09b_close_button_hides_a_slow_window_right_after_it_came_back(self):
        window, = self.start_browser()
        self.start_helper()
        x, y = desktop.caption_button(window, desktop.CLOSE)
        self.click_close(window)
        self.wait_in_tray(window)
        self.slow_hit_tests()
        time.sleep(12)  # long enough that nothing the helper remembers about the button is fresh
        self.helper.tray_click()
        wait_for(lambda: desktop.on_screen(window) and desktop.window_at(x, y) == window, 5, "the window is back", 0.005)
        desktop.click(x, y)
        self.wait_in_tray(window)

    @desktop_case
    def test_10_helper_answers_and_stops_while_the_browser_is_blocked(self):
        window, = self.start_browser()
        self.start_helper()
        self.click_close(window)
        self.wait_in_tray(window)
        self.browser.configure(block="1:10000")
        wait_for(lambda: self.browser.events("block"), 2, "the browser is blocked", 0.01)
        blocked = time.monotonic()
        self.helper.tray_click()
        slowest = 0.0
        while time.monotonic() - blocked < 2:
            asked = time.monotonic()
            answered = self.helper.answers_within(500)
            slowest = max(slowest, time.monotonic() - asked)
            self.assertTrue(answered, "the helper gave no answer within 500 ms while the browser was blocked")
            time.sleep(0.05)
        print(f"slowest answer {slowest * 1000:.0f} ms")
        # A thread that waits for another window still answers sent messages, so the posted stop command is the
        # stronger check: it must work before the browser goes on.
        self.helper.run("-Stop")
        wait_for(lambda: not self.helper.alive(), 3, "the helper ends while the browser is still blocked")
        self.assertEqual(self.browser.events("unblock"), [], "the browser went on before the helper was checked")
        wait_for(lambda: self.browser.events("unblock"), 15, "the browser goes on")
        wait_for(lambda: desktop.on_screen(window), 5, "the tray click has opened the window")
        self.wait_taskbar(1)
        self.not_closed(window)

    # Explorer, mouse hook, several starts

    @desktop_case
    def test_11_hidden_window_and_tray_icon_survive_a_restart_of_explorer(self):
        window, = self.start_browser()
        self.start_helper()
        self.click_close(window)
        self.wait_in_tray(window)
        before = desktop.user32.FindWindowW("Shell_TrayWnd", None)
        subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], check=True, capture_output=True)
        killed = time.monotonic()

        def taskbar():
            found = desktop.user32.FindWindowW("Shell_TrayWnd", None)
            return found if found and found != before else None

        try:
            wait_for(taskbar, 15, "Windows starts Explorer again")
        except desktop.DesktopError:
            print("Windows did not start Explorer again; the test does")
            # Without inherited streams: Explorer would keep the output of this process open after its end.
            subprocess.run(["cmd.exe", "/c", "start", "", "explorer.exe"], check=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            wait_for(taskbar, 30, "the taskbar is back")

        def readable():
            try:
                return len(self.uia.taskbar_names()) > 1
            except Inconclusive:
                return False

        wait_for(readable, 30, "the taskbar has buttons again", 0.1)
        ready = time.monotonic()
        print(f"taskbar back after {ready - killed:.1f} s")
        self.wait_taskbar(0, timeout=5)
        while time.monotonic() - ready < 8:
            if time.monotonic() - ready > 5:
                self.assertEqual(self.taskbar_windows(), 0, "the taskbar button came back")
            time.sleep(0.3)
        self.assertTrue(self.helper.alive())
        self.not_closed(window)
        self.helper.tray_click()
        self.wait_open(window)

    @desktop_case
    def test_16_two_tray_clicks_start_a_slow_browser_only_once(self):
        self.make_browser(start_delay_ms=3000)
        self.start_helper()
        self.helper.tray_click()
        time.sleep(1)
        self.helper.tray_click()
        wait_for(self.browser.windows, 15, "the browser opens a window")
        time.sleep(4)
        self.assertEqual(len(self.browser.events("start")), 1, "the browser was started more than once")
        self.assertEqual(len(self.browser.windows()), 1)

    @desktop_case
    def test_17_close_button_works_again_after_windows_dropped_the_mouse_hook(self):
        # Windows does not drop the hook of a stalled helper for movements made with SendInput: 120 delays in a row
        # changed nothing on Server 2022, Server 2025 and Windows 11. So the test removes the hook itself, which looks
        # the same to the helper: it is not told, its handle stays, and its hook is never called again.
        window, = self.start_browser()
        self.start_helper()
        x, y = desktop.caption_button(window, desktop.CLOSE)

        def delay() -> float:  # a suspended owner of a hook delays every movement until Windows gives up waiting
            asked = time.perf_counter()
            desktop.mouse_move(600, 500)
            return time.perf_counter() - asked

        with desktop.Suspended(self.helper.pid):
            before, started = delay(), time.monotonic()
            removed = desktop.remove_mouse_hooks()
            after = delay()
        print(f"hooks removed: {removed} in {time.monotonic() - started:.1f} s; a movement took {before * 1000:.0f} ms before "
              f"and {after * 1000:.0f} ms after")
        if before < 0.2 or after > 0.05:
            raise Inconclusive("the mouse hook of the helper was not there or was not removed")
        until = time.monotonic() + 10
        while time.monotonic() < until:
            desktop.mouse_move(600 + int(time.monotonic() * 20) % 2 * 20, 500)
            time.sleep(0.05)
        desktop.click(x, y, on=window)
        self.wait_in_tray(window)

    @desktop_case
    def test_23_tray_goes_on_after_the_clock_was_set_back(self):
        window, = self.start_browser()
        self.start_helper()
        self.close_and_reopen(window)  # the helper remembers when it brought the window back
        with desktop.ClockMoved(hours=-2):
            desktop.click(*desktop.caption_button(window, desktop.MINIMIZE), on=window)
            self.wait_in_tray(window)
            self.helper.tray_click()
            self.wait_open(window)
            self.close_and_reopen(window)

    @desktop_case
    def test_18_two_helpers_started_together_leave_one(self):
        self.start_browser()
        first = self.make_helper()
        started = [first.launch(), first.launch()]
        for process in started:
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
        first.attach()
        wait_for(lambda: sum(p.poll() is None for p in started) == 1, 20, "one of the two helpers ends")
        time.sleep(3)
        self.assertEqual(sum(p.poll() is None for p in started), 1)
        self.assertEqual([desktop.window_pid(h) for h in desktop.helper_listeners()],
                         [p.pid for p in started if p.poll() is None])

    # Restarting the browser

    RESTART = {"restartAtGB": 0.5, "restartIdleMinutes": 1, "restartCliQuietMinutes": 1}

    def start_large_browser_in_tray(self, prefs: dict) -> int:
        """600 MB of shared memory, hidden without any input, so that only the settings can prevent a restart."""
        window, = self.start_browser(shared_mb=600)
        pid, = self.browser.pids()
        with desktop.ProcessHandle(pid) as process:
            shared = process.shared_commit() / 2 ** 30
        if shared < 0.5:
            raise Inconclusive(f"the fake browser holds only {shared:.2f} GB of shared memory")
        desktop.mouse_move(500, 500)
        self.start_helper(prefs=prefs)
        self.helper.post("hide")
        self.wait_in_tray(window)
        return window

    def check_no_restart(self, prefs: dict) -> None:
        window = self.start_large_browser_in_tray(prefs)
        until = time.monotonic() + 100
        while time.monotonic() < until:
            self.not_closed(window)
            time.sleep(1)
        if desktop.idle_seconds() < 100:
            raise Inconclusive(f"there was input {desktop.idle_seconds():.0f} s ago")
        self.assertEqual(len(self.browser.events("start")), 1)
        self.assertTrue(self.helper.alive())

    @desktop_case
    def test_12a_no_memory_restart_when_the_settings_turn_it_off(self):
        self.check_no_restart({"autoRestart": False, **self.RESTART})

    @desktop_case
    def test_12b_no_memory_restart_when_the_settings_do_not_mention_it(self):
        self.check_no_restart(self.RESTART)

    @desktop_case
    def test_12c_memory_restart_is_off_without_a_settings_file(self):
        self.make_browser()
        self.assertFalse(self.make_helper().run("-PolicyTest")["prefs"]["auto_restart"])

    @desktop_case
    def test_13_automatic_restart_reopens_the_browser_in_the_tray(self):
        subprocess.run([desktop.POWERSHELL, "-NoProfile", "-Command", "Start-Service Audiosrv"], check=True)
        window = self.start_large_browser_in_tray({"autoRestart": True, **self.RESTART, "restartIdleMinutes": 2})
        hidden = time.monotonic()
        wait_for(lambda: self.browser.events("close"), 300, "the browser is asked to close", 0.5)
        idle = desktop.idle_seconds()
        print(f"asked to close {time.monotonic() - hidden:.0f} s after it was hidden, {idle:.0f} s after the last input")
        self.assertGreaterEqual(idle, 120, "the browser was closed although somebody was there")
        wait_for(lambda: len(self.browser.events("start")) == 2, 30, "the browser is started again")
        self.assertIn("--restore-last-session", self.browser.events("start")[1][3])
        self.assertEqual(self.browser.events("exit")[0][1], self.browser.events("start")[0][1])
        wait_for(lambda: len(self.browser.events("window")) == 2, 20, "the browser opens its window again")
        before, after = self.browser.events("window")
        self.assertNotEqual(before[1], after[1], "the window belongs to the same process as before")
        self.assertEqual((int(before[3]), self.browser.windows()), (window, [int(after[3])]))
        self.wait_in_tray(int(after[3]), timeout=15)
        self.assertEqual(len(self.browser.events("start")), 2)

    @desktop_case
    def test_14_restart_shows_a_page_that_asks_and_goes_on_after_the_answer(self):
        window, = self.start_browser(on_close="ask")
        self.start_helper()
        self.click_close(window)
        self.wait_in_tray(window)
        self.assertTrue(self.helper.run("-RestartBrowser")["sent"])
        wait_for(lambda: self.browser.events("close"), 10, "the browser is asked to close")
        asked = time.monotonic()
        wait_for(lambda: desktop.on_screen(window), 90, "the window that asks is shown", 0.2)
        print(f"shown {time.monotonic() - asked:.0f} s after the browser was asked to close")
        self.wait_taskbar(1)
        time.sleep(5)
        self.assertTrue(desktop.on_screen(window), "the window did not stay open")
        self.assertEqual(len(self.browser.events("start")), 1)
        self.browser.configure(on_close="close", leave=1)
        wait_for(lambda: len(self.browser.events("start")) == 2, 30, "the browser is started again")
        self.assertIn("--restore-last-session", self.browser.events("start")[1][3])
        self.browser.wait_windows(1)

    @desktop_case
    def test_15_restart_closes_nothing_while_the_command_line_tool_runs(self):
        window, = self.start_browser()
        tool = FakeBrowser(self.compiled, self.work, cli=True)
        self.addCleanup(tool.end)
        self.start_helper()
        tool.start("repl")
        wait_for(tool.pids, 10, "the command line tool runs")
        time.sleep(1)
        self.assertTrue(self.helper.run("-RestartBrowser")["sent"])
        time.sleep(8)
        self.not_closed(window)
        # The same request works as soon as the tool has ended.
        tool.end()
        time.sleep(1)
        self.helper.post("restart-browser")
        wait_for(lambda: len(self.browser.events("start")) == 2, 30, "the browser is started again")

    # Upgrade

    def download_release(self) -> pathlib.Path:
        name = f"close-to-tray-helper-{RELEASE}-windows.zip"
        files = {}
        for part in (name, "SHA256SUMS.txt"):
            with urllib.request.urlopen(RELEASE_URL.format(RELEASE, part), timeout=60) as answer:
                files[part] = answer.read()
        self.assertEqual(files["SHA256SUMS.txt"].decode("ascii").split(),
                         [hashlib.sha256(files[name]).hexdigest(), name])
        (self.work / name).write_bytes(files[name])
        with zipfile.ZipFile(self.work / name) as archive:
            archive.extractall(self.work / "release")
        return next((self.work / "release").rglob("install.cmd")).parent

    def run_command_file(self, path: pathlib.Path, *arguments: str, environment: dict) -> None:
        # Output goes to a file: a helper started by the installer could keep a pipe open.
        output = self.work / "command-output.txt"
        with open(output, "wb") as stream:
            code = subprocess.run(["cmd.exe", "/d", "/c", str(path), *arguments], stdin=subprocess.DEVNULL,
                                  stdout=stream, stderr=stream, env=environment, cwd=str(self.work),
                                  creationflags=subprocess.CREATE_NO_WINDOW, timeout=240).returncode
        text = output.read_text("utf-8", "replace")
        print(f"{path.name} {' '.join(arguments)}: exit code {code}\n{text}")
        self.assertEqual(code, 0, text)

    @desktop_case
    def test_19_upgrade_replaces_the_running_release_and_uninstall_gives_the_window_back(self):
        local = self.work / "local"
        app = local / "CloseToTrayHelper" / "app"
        local.mkdir()
        window, = self.start_browser()
        environment = {**os.environ, "LOCALAPPDATA": str(local), "USERPROFILE": str(self.work), "CI": "1",
                       "ASIDE_EXE": str(self.browser.exe)}
        for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            environment.pop(name, None)

        self.run_command_file(self.download_release() / "install.cmd", "-AppOnly", environment=environment)
        released = (app / "close-to-tray.ps1").read_bytes()
        subprocess.run([desktop.WSCRIPT, "//B", "//Nologo", str(app / "close-to-tray-launch.vbs")], env=environment, check=True)
        helper = self.make_helper()
        helper.attach()
        old = helper.pid
        self.click_close(window)
        self.wait_in_tray(window)

        self.run_command_file(REPO / "install.cmd", "-AppOnly", "-Restart", environment=environment)
        self.assertFalse(desktop.alive(old), "the old helper still runs")
        helper.attach()
        self.assertNotEqual(helper.pid, old)
        self.assertEqual((app / "close-to-tray.ps1").read_bytes(), (REPO / "close-to-tray.ps1").read_bytes())
        print("same close-to-tray.ps1 as before" if (app / "close-to-tray.ps1").read_bytes() == released else "new close-to-tray.ps1")
        self.wait_in_tray(window)

        self.run_command_file(app / "uninstall.cmd", "-AppOnly", environment=environment)
        self.assertFalse(helper.alive(), "the helper still runs")
        self.assertFalse(app.exists(), "the application folder is still there")
        self.assertTrue(desktop.visible(window))
        self.wait_taskbar(1)
        self.not_closed(window)

    # What the helper asks Windows for

    @desktop_case
    def test_21_self_test_passes_on_a_visible_desktop(self):
        self.make_browser()
        answer = self.make_helper().run("-SelfTest")
        self.assertTrue(answer["self_test_ok"], answer)

    @desktop_case
    def test_22_full_screen_program_is_recognized(self):
        answers = {}
        # In the first hour of a new account Windows answers "quiet time", whatever is on the screen.
        with desktop.ClockMoved(hours=2):
            program = subprocess.Popen(
                [desktop.POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File", str(HERE / "desktop" / "full-screen.ps1"),
                 "-Script", str(REPO / "close-to-tray.ps1"), "-PrefsPath", str(self.work / "prefs.json")],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.addCleanup(program.wait)
            self.addCleanup(program.kill)
            for line in program.stdout:
                print("full-screen.ps1:", line.rstrip())
                name, _, value = line.strip().partition(" ")
                answers[name] = value
                if name == "window":
                    desktop.click(600, 400, on=int(value))
        answers.pop("window", None)
        self.assertEqual(answers, {"before": "False", "during": "True", "after": "False"})

    # Cost

    @desktop_case
    def test_20_cpu_time_of_the_idle_helper(self):
        self.start_browser()
        self.start_helper()
        time.sleep(5)
        with desktop.ProcessHandle(self.helper.pid) as process:
            before, started = process.cpu_seconds(), time.monotonic()
            time.sleep(30)
            used, passed = process.cpu_seconds() - before, time.monotonic() - started
        print(f"CPU {used:.3f} s in {passed:.1f} s = {100 * used / passed:.2f} % of one processor")
        limit = os.environ.get("CTT_CPU_LIMIT_SECONDS")
        if limit:
            self.assertLessEqual(used, float(limit))


@unittest.skipUnless(ENABLED and REPEAT, "set CLOSE_TO_TRAY_DESKTOP=1 and CTT_REPEAT=<n>")
class RepeatedClicks(DesktopCase):
    """Counts how often the click cases fail when nothing but chance changes."""

    def repeat(self, name: str, case: str, once, prepare) -> None:
        failures, inconclusive, number, rounds = [], 0, 0, 0
        state = prepare()
        while rounds < REPEAT:
            number += 1
            try:
                once(*state)
                rounds += 1
                continue
            except (AssertionError, Inconclusive) as error:
                # Another program was in the way: does not count, but must stay rare.
                unclear = isinstance(error, Inconclusive) or self.click_got_lost()
                print(f"{name} {number}: {'inconclusive: ' if unclear else ''}{error}")
                if unclear:
                    inconclusive += 1
                    self.assertLessEqual(inconclusive, REPEAT // 2, "too many rounds without a result")
                else:
                    rounds += 1
                    failures.append(number)
                    self.print_evidence(f"{name}-{number}")
            self.doCleanups()  # start again with a new browser and a new helper
            self.setUp()
            state = prepare()
        print(f"\nREPEAT {name}: {rounds} rounds, {len(failures)} failed, {inconclusive} inconclusive {failures}", flush=True)
        if failures and case in EXPECT_FAIL:
            self.skipTest(f"known failure of this version: {len(failures)} of {REPEAT} rounds")
        self.assertEqual(failures, [])

    def prepare(self, windows: int):
        found = self.start_browser(windows=windows)
        self.start_helper()
        return found

    def test_close_and_reopen(self):
        self.repeat("close-and-reopen", "01", self.close_and_reopen, lambda: self.prepare(1))

    def test_first_of_two_closes(self):
        def once(second):
            self.browser.start()
            first = next(h for h in self.browser.wait_windows(2) if h != second)
            time.sleep(0.5)
            self.click_close(first)
            wait_for(lambda: not desktop.exists(first), 5, "the first window closes normally")
            time.sleep(0.5)
            self.not_closed(second)
            self.close_and_reopen(second)

        self.repeat("first-of-two-closes", "04a", once, lambda: self.prepare(1))

    def test_last_window_right_after_the_other(self):
        def once(second):
            self.browser.start()
            first = next(h for h in self.browser.wait_windows(2) if h != second)
            time.sleep(0.5 + 0.035 * (once.count % 10))  # a different moment of the helper's timer every time
            once.count += 1
            self.close_first_then_second(first, second)
            self.wait_in_tray(second)
            self.helper.tray_click()
            self.wait_open(second)

        once.count = 0
        self.repeat("last-window-right-after-the-other", "04b", once, lambda: self.prepare(1))


class SelectionTests(unittest.TestCase):
    """Needs no desktop: the groups that the jobs run cover every case."""

    def test_every_case_is_in_exactly_one_group(self):
        cases = sorted(case_number(n) for n in dir(DesktopTests) if n.startswith("test_"))
        self.assertEqual(sorted(sum(GROUPS.values(), [])), cases)
        self.assertLessEqual(set(SMOKE) | EXPECT_FAIL, set(cases))


def load_tests(loader, tests, pattern):
    group, wanted = os.environ.get("CTT_GROUP"), os.environ.get("CTT_CASES", "").split()
    if group and not (ENABLED and (REPEAT or group != "repeat")):
        raise RuntimeError("CTT_GROUP asks for desktop tests, but CLOSE_TO_TRAY_DESKTOP or CTT_REPEAT would skip them")
    if group == "repeat":
        return loader.loadTestsFromTestCase(RepeatedClicks)
    if group:
        wanted = SMOKE if group == "smoke" else GROUPS[group]
    if not wanted:
        return tests
    names = [n for n in loader.getTestCaseNames(DesktopTests) if case_number(n) in wanted]
    return unittest.TestSuite(map(DesktopTests, names))


if __name__ == "__main__":
    unittest.main(verbosity=2)
