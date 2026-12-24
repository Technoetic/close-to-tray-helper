"""Checks that the tests notice when the helper is broken.

Every entry changes one place in a copy of the repository and names the tests that have to fail. A test suite that lets
such a copy pass would also let the same mistake into a release. The entries under SAME_BEHAVIOUR rewrite code without
changing what it does: there everything has to pass, which shows that the tests look at behaviour, not at wording.

    python tests/broken_copies.py              all entries
    python tests/broken_copies.py x- restart-  only entries whose name starts with one of these
    python tests/broken_copies.py --part 2/3   every third entry, for running in several jobs
    python tests/broken_copies.py --screen     the entries of ON_SCREEN, with a real mouse and a real taskbar

--screen needs CLOSE_TO_TRAY_DESKTOP=1 and a desktop that nobody uses; see test_desktop.py.
"""
from __future__ import annotations

import concurrent.futures
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import separate_desktop

REPO = pathlib.Path(__file__).resolve().parents[1]
TRAY = "close-to-tray.ps1"
INSTALL = "install.ps1"
UNINSTALL = "uninstall.ps1"
RUNNER = ".agents/skills/aside-repl/scripts/run_repl.py"
LAUNCHER = "close-to-tray-launch.vbs"
AT_ONCE = int(os.environ.get("BROKEN_COPIES_AT_ONCE", "3"))
NO_RESULT = "no result for this case"

TABLE = ["test_close_to_tray.TestCloseToTray.test_restart_policy_table_passes"]
PREFS = ["test_close_to_tray.TestCloseToTray.test_restart_prefs_are_validated"]
SETTINGS = ["test_close_to_tray.TestCloseToTray.test_every_setting_is_handed_over"]
OPTIONS = ["test_close_to_tray.TestCloseToTray.test_unknown_options_and_stray_words_are_errors"]
KEPT = ["test_close_to_tray.TestCloseToTray.test_self_test_and_options_that_are_kept"]
RELEASE = "tools/build_release_zip.py"


def script(*names: str) -> list[str]:
    return ["test_close_to_tray.TestCloseToTray.test_" + name for name in names]


def cases(*names: str) -> list[str]:
    return ["test_controller.TestController.test_" + name for name in names]


def install(*names: str) -> list[str]:
    return ["test_install.TestBundleInstall.test_" + name for name in names]


def runner(*names: str) -> list[str]:
    return ["test_run_repl.TestRunRepl.test_" + name for name in names]


def screen(*names: str) -> list[str]:
    return ["test_desktop.DesktopTests.test_" + name for name in names]


def documents(*names: str) -> list[str]:
    return ["test_documents.TestDocuments.test_" + name for name in names]


def release(*names: str) -> list[str]:
    return ["test_release_bundle.TestReleaseBundle.test_" + name for name in names]


X = "X_of_the_only_window_hides_it_and_the_icon_brings_it_back"
RESTART = "Restart_closes_opens_again_and_goes_back_to_the_tray"
AUTOMATIC = "Automatic_restart_needs_every_condition"
SEVERAL = "Two_windows_are_hidden_opened_and_given_back_together"
OTHERS = "Menus_dialogs_and_other_windows_do_not_count"
NO_EXIT = "Browser_that_did_not_end_is_not_restarted_automatically_again"
RENAMED = "Browser_is_known_although_its_file_was_renamed"
UNREADABLE = "Settings_that_cannot_be_read_are_told_and_kept"
TITLE = "Taskbar_button_is_removed_again_for_a_new_title_and_now_and_then"
LEFT_ALONE = "Window_minimized_right_after_it_was_opened_keeps_its_button_for_a_moment"
MENU = "Menu_offers_only_what_is_possible"

# (name, file, text to replace, replacement, tests that must fail, what the user would notice)
BROKEN = [
    # The close button and the icon
    ("x-not-swallowed", TRAY, "                        return new IntPtr(1);\n", "", cases(X),
     "the X closes the browser although the helper hides it"),
    ("x-swallowed-but-not-hidden", TRAY, "            ApplyHide(hwnd, _mode);\n            UpdateTooltip(true);\n", "            UpdateTooltip(true);\n",
     cases(X), "the X does nothing at all"),
    ("x-half-a-click", TRAY, "AddMilliseconds(2000)", "AddMilliseconds(-1)", cases(X), "the browser gets half of the click"),
    ("x-corner-too-small", TRAY, "pt.X >= (winRect.Right - Scaled(160, dpi))", "pt.X >= (winRect.Right - 16)", cases(X), "the X closes the browser"),
    ("x-any-click-counts", TRAY, "return answer.Value == NativeMethods.HTCLOSE;", "return true;",
     TABLE + cases("Click_beside_the_X_is_let_through"), "clicks near the X hide the window"),
    ("x-waits-for-a-busy-browser", TRAY, "HIT_TEST_MS = 40;", "HIT_TEST_MS = 4000;",
     cases("Click_on_a_window_that_does_not_answer_is_let_through_quickly"), "the mouse stands still while the browser is busy"),
    ("x-old-window-list", TRAY, "            if (_liveWindows != null)\n", "            if (_liveWindows != null && _trackedWindows == null)\n",
     cases("With_two_windows_X_closes_one_and_hides_the_last", "Window_opened_a_moment_ago_counts"), "the last window closes the browser"),
    ("x-next-release-lost", TRAY, "                    _swallowNextLeftUp = false;\n                    return withinWindow;\n",
     "                    return withinWindow;\n", cases(X), "the end of the next drag or click is lost"),
    ("x-menu-counts-as-a-window", TRAY, "            if ((style & NativeMethods.WS_MINIMIZEBOX) == 0) return false;\n", "",
     cases(OTHERS), "the X closes the browser while one of its menus is open"),
    ("x-dialog-counts-as-a-window", TRAY, "            if (NativeMethods.GetWindow(hwnd, NativeMethods.GW_OWNER) != IntPtr.Zero) return false;\n", "",
     cases(OTHERS), "the X closes the browser while one of its dialogs is open"),
    ("x-every-class-counts", TRAY, '            if (cn != "Chrome_WidgetWin_1" && cn != "WinUIDesktopWin32WindowClass") return false;\n', "",
     cases(OTHERS), "the X closes the browser because of a window that is none of its pages"),
    ("icon-second-click-undoes-the-first", TRAY, "            if ((now - _lastLeftClick).TotalMilliseconds < 400) return;\n", "",
     cases("Second_click_right_after_the_first_does_not_undo_it"), "two quick clicks seem to do nothing"),
    ("icon-right-click-hides", TRAY, "            if (e.Button != MouseButtons.Left) return;\n", "",
     cases("Right_click_on_the_icon_only_opens_the_menu"), "opening the menu hides the browser"),
    ("icon-hides-instead-of-showing", TRAY,
     "            if (_hidden.Count > 0)\n            {\n                ShowAllAsideWindows();\n",
     "            if (_hidden.Count > 0)\n            {\n                HideAllAsideWindows();\n", cases(X), "a click on the icon never brings the window back"),
    ("icon-never-appears", TRAY, "            _tray.Visible = true;\n", "", cases("Icon_and_its_messages_reach_the_taskbar"),
     "a hidden window has no icon that brings it back"),
    ("icon-says-nothing", TRAY, "=> tray.ShowBalloonTip(10000, title, message, icon);", "=> { };",
     cases("Icon_and_its_messages_reach_the_taskbar"), "no message of the helper is ever seen"),
    ("menu-shows-a-browser-that-does-not-run", TRAY, "            _miShow.Enabled = running;\n", "", cases(MENU), "Show can be chosen and does nothing"),
    ("menu-starts-a-second-browser", TRAY, "            _miStart.Enabled = !running && !_launchingAside && !LaunchSettling(false);\n", "",
     cases(MENU), "Start can be chosen while the browser runs"),
    ("x-ignores-display-scaling", TRAY, "            return dpi <= 96 ? pixels : (int)(pixels * (long)dpi / 96);\n", "            return pixels;\n",
     TABLE, "the X closes the browser on a screen with 250 % scaling"),
    ("x-of-a-scaled-screen-not-heard", TRAY, "                uint dpi = Outside.WindowDpi(topWnd);\n", "                uint dpi = 96;\n",
     cases("X_far_from_the_corner_counts_on_a_scaled_screen"), "the X closes the browser on a screen with 250 % scaling"),
    ("x-of-a-scaled-screen-not-found", TRAY, "                uint dpi = Outside.WindowDpi(hwnd);\n                int topBandBottom",
     "                uint dpi = 96;\n                int topBandBottom", cases("X_far_from_the_corner_counts_on_a_scaled_screen"),
     "a busy browser on a screen with 250 % scaling loses its window"),
    ("x-of-another-frame", TRAY, "return Frame == FrameOf(hwnd) && Dpi == Outside.WindowDpi(hwnd);", "return Dpi == Outside.WindowDpi(hwnd);",
     cases("Place_of_the_X_counts_only_for_the_same_frame_and_scaling"), "in full screen a click on the page hides the browser"),
    ("x-of-another-scaling", TRAY, "return Frame == FrameOf(hwnd) && Dpi == Outside.WindowDpi(hwnd);", "return Frame == FrameOf(hwnd);",
     cases("Place_of_the_X_counts_only_for_the_same_frame_and_scaling"), "after a move to another screen a click beside the X hides the browser"),
    ("x-blurred-coordinates", TRAY, "    [CloseToTrayHelper.NativeMethods]::TryEnablePerMonitorDpi()\n", "",
     script("program_starts_from_its_launcher_and_ends"), "the X closes the browser on a second screen with another scaling"),
    ("hook-loss-not-shown", TRAY, "if (failed && !_hookUnavailable) ShowBalloon(HOOK_WARNING);", "",
     cases("Lost_mouse_hook_is_shown_and_tried_again"), "the X closes the browser without a warning"),
    # Hiding, showing, ending
    ("exit-does-nothing", TRAY, "_miExit.Click += (s, e) => RequestExit();", "_miExit.Click += (s, e) => { };",
     cases("Exit_in_the_menu_gives_the_window_back_and_ends"), "the menu item Exit has no effect"),
    ("exit-leaves-windows-hidden", TRAY, "                try { ApplyRestore(kv.Key, kv.Value, false); } catch { }\n", "",
     cases("Exit_in_the_menu_gives_the_window_back_and_ends", "Stop_command_gives_the_window_back_and_ends"), "windows stay lost after the helper ended"),
    ("exit-gives-only-one-window-back", TRAY, "                try { ApplyRestore(kv.Key, kv.Value, false); } catch { }\n",
     "                try { ApplyRestore(kv.Key, kv.Value, false); } catch { }\n                break;\n", cases(SEVERAL), "all windows but one stay lost"),
    ("show-opens-only-one-window", TRAY, "                ApplyRestore(h, entry, true);\n                _hidden.Remove(h);\n",
     "                ApplyRestore(h, entry, true);\n                _hidden.Remove(h);\n                break;\n", cases(SEVERAL), "only one window comes back"),
    ("hide-hides-only-one-window", TRAY, "                ApplyHide(h, _mode);\n            }\n            UpdateTooltip(pids.Count > 0);\n",
     "                ApplyHide(h, _mode);\n                break;\n            }\n            UpdateTooltip(pids.Count > 0);\n", cases(SEVERAL), "only one window is hidden"),
    ("sign-out-not-noticed", TRAY, "            SystemEvents.SessionEnded += OnSessionEnded;\n", "",
     cases("Windows_sign_out_gives_the_window_back"), "windows stay hidden when Windows ends"),
    ("sign-out-leaves-windows-hidden", TRAY, "            _sessionEnded = true;\n            RestoreAllOnExit();\n", "            _sessionEnded = true;\n",
     cases("Windows_sign_out_gives_the_window_back"), "windows stay hidden when Windows ends"),
    ("show-command-hides", TRAY,
     "                case TrayIpcCommand.Show:\n                    ShowAllAsideWindows();\n",
     "                case TrayIpcCommand.Show:\n                    HideAllAsideWindows();\n", cases("Commands_show_hide_and_toggle"), "-Show hides"),
    ("restore-takes-the-wrong-way", TRAY,
     "                || (entry != null && entry.AppliedMode == HideMode.HideWindow);\n",
     "                || (entry != null && entry.AppliedMode != HideMode.HideWindow);\n",
     cases(X), "the taskbar button does not return"),
    ("maximized-window-shrinks", TRAY, "                    : NativeMethods.SW_SHOW);\n", "                    : NativeMethods.SW_RESTORE);\n",
     cases("Hide_window_mode_keeps_a_maximized_window_maximized"), "a maximized window comes back small"),
    ("no-mark-on-hidden-windows", TRAY, "                NativeMethods.SetProp(hwnd, HIDDEN_PROP, new IntPtr(1));\n", "",
     cases("Window_hidden_by_a_helper_that_was_killed_is_found_again"), "after a crash of the helper the window is lost"),
    ("mark-off-too-early", TRAY, "            if (!NativeMethods.IsWindow(hwnd)) return;\n            bool invisible =",
     "            if (!NativeMethods.IsWindow(hwnd)) return;\n            NativeMethods.RemoveProp(hwnd, HIDDEN_PROP);\n            bool invisible =",
     cases("Icon_clicked_again_while_the_browser_is_busy_starts_nothing"), "the second click on a busy browser starts another one"),
    ("mark-never-off", TRAY, "                if (visible && !full) NativeMethods.RemoveProp(h, HIDDEN_PROP);\n", "",
     cases("Window_that_the_browser_hides_itself_is_left_alone"), "shows a window that the browser itself has put away"),
    ("button-back-with-a-new-title", TRAY, "if (!entry.Settled || shellChanged || curTitle != entry.LastTitle\n", "if (!entry.Settled || shellChanged\n",
     cases(TITLE), "the taskbar button returns when the page changes its title"),
    ("button-back-after-a-while", TRAY, "\n                                || (now - entry.LastEnforced).TotalMilliseconds >= 1500)", ")", cases(TITLE),
     "a taskbar button that Windows brings back stays"),
    ("window-opened-not-left-alone", TRAY, "            _suppressHideUntil = NativeMethods.AwakeTime().AddMilliseconds(1500);\n", "",
     cases(LEFT_ALONE), "a window that was opened loses its taskbar button at the first click on minimize"),
    ("window-opened-left-alone-in-vain", TRAY, "                    if (now >= _suppressHideUntil && iconic)\n", "                    if (iconic)\n",
     cases(LEFT_ALONE), "a window that was opened loses its taskbar button at the first click on minimize"),
    ("window-brought-back-hides-again", TRAY, "                        entry.Settled = true;\n", "", cases("Window_the_user_brings_back_stays_open"),
     "a window that the user opens from the taskbar disappears again"),
    ("processes-opened-on-every-pass", TRAY,
     "                _recheckProcessesAt = tick + (long)RECHECK_PROCESSES_SECONDS * Stopwatch.Frequency;\n", "",
     cases("Processes_are_opened_once_and_not_on_every_pass"), "the helper uses ten times as much processor time"),
    ("browser-lost-after-its-update", TRAY,
     "                    if (NativeMethods.ProcessStartUtc(known.Key) == known.Value.Started) _pidCache[known.Key] = KIND_BROWSER;\n", "",
     cases(RENAMED), "after an update of the browser the icon starts a second one"),
    ("browser-mistaken-by-its-number", TRAY, "if (NativeMethods.ProcessStartUtc(known.Key) == known.Value.Started) ", "", cases(RENAMED),
     "takes another program for the browser"),
    ("browser-remembered-on-a-share", TRAY, "if (string.IsNullOrEmpty(path) || IsUncPath(path) || !File.Exists(path)) continue;",
     "if (string.IsNullOrEmpty(path) || !File.Exists(path)) continue;", cases("Browser_on_a_network_share_is_not_remembered"),
     "the helper starts a program that somebody else can replace"),
    ("browser-list-only-grows", TRAY, "            KeepOnly(seen, _browsers);\n", "", cases("Browser_processes_that_ended_are_forgotten"),
     "the helper needs more memory from week to week"),
    ("explorer-restart-ignored", TRAY, "                _onTaskbarCreated();\n", "", cases("Explorer_restart_removes_the_button_again_at_once"),
     "after Explorer restarts the button is back"),
    ("waits-for-a-hung-browser", TRAY,
     '        [DllImport("user32.dll")]\n        public static extern bool ShowWindowAsync(',
     '        [DllImport("user32.dll", EntryPoint = "ShowWindow")]\n        public static extern bool ShowWindowAsync(',
     cases("Hung_browser_does_not_block_the_helper"), "a hung browser takes the helper and the mouse with it"),
    # Starting the browser
    ("start-twice", TRAY, "if (_launchingAside || LaunchSettling(IsAsideBrowserRunning()))", "if (_launchingAside)",
     cases("Icon_clicked_twice_starts_the_browser_once_and_shows_it"), "two clicks open two windows"),
    ("start-slow-browser-given-up", TRAY, "int limit = running ? Math.Max(LAUNCH_SETTLE_MS, Outside.RelaunchSettleMs) : LAUNCH_SETTLE_MS;",
     "int limit = LAUNCH_SETTLE_MS;", cases("Slow_start_is_waited_for_while_the_browser_runs"),
     "a false alarm and a second browser while the first one is still starting"),
    ("start-in-the-own-folder", TRAY, "                    psi.WorkingDirectory = Path.GetDirectoryName(useScript ? _asideUpScript : exe);\n", "",
     cases("Menu_and_settings_start_the_browser_into_the_tray", "Own_start_script_is_used"),
     "the folder of the helper cannot be removed while the browser runs"),
    ("start-welcome-promises-too-much", TRAY, "ShowBalloon(_closeToTray ? BALLOON_WELCOME : BALLOON_WELCOME_MINIMIZE,", "ShowBalloon(BALLOON_WELCOME,",
     cases("First_start_says_where_the_icon_is_and_only_once"), "says that the X hides the window although that is switched off"),
    ("start-click-forgotten", TRAY, "                if (show) _showAfterLaunch = true;\n", "",
     cases("Browser_started_into_the_tray_stays_there_until_the_icon_is_clicked"), "a click on the icon while the browser starts has no effect"),
    ("start-failure-not-told", TRAY, "                    AddSignal(SIGNAL_BALLOON_START_FAILED);\n", "",
     cases("Failed_start_is_told_and_can_be_tried_again"), "nothing happens and nobody says why"),
    # Restarting the browser
    ("restart-memory-reversed", TRAY, "i.SharedGB >= i.ThresholdGB;", "i.SharedGB <= i.ThresholdGB;", TABLE, "restarts when memory is low"),
    ("restart-with-two-windows", TRAY, "if (i.WindowCount > 1) return", "if (i.WindowCount > 2) return",
     TABLE + cases("Restart_is_refused_with_two_windows_or_a_running_tool"), "one of two windows does not come back"),
    ("restart-idle-in-milliseconds", TRAY, "return (int)(unchecked(now - lastInput) / 1000);", "return (int)unchecked(now - lastInput);", TABLE,
     "restarts while the user works"),
    ("restart-idle-from-the-wrong-side", TRAY, "IdleSecondsBetween(unchecked((uint)Environment.TickCount), info.dwTime)",
     "IdleSecondsBetween(info.dwTime, unchecked((uint)Environment.TickCount))", cases("Time_since_the_last_input_comes_from_Windows"),
     "restarts while the user works"),
    ("restart-full-screen-not-recognized", TRAY, "return state == 2 || state == 3 || state == 4 || state == 7;", "return false;", TABLE,
     "restarts during a presentation"),
    ("restart-sound-not-recognized", TRAY, "return sessionState == 1;", "return false;", TABLE, "restarts in the middle of a call"),
    ("restart-idle-ignored", TRAY, "inputs.IdleSeconds = Outside.IdleSeconds();", "inputs.IdleSeconds = int.MaxValue;", cases(AUTOMATIC),
     "restarts while the user works"),
    ("restart-full-screen-ignored", TRAY, "inputs.FullScreenBusy = Outside.FullScreen();", "inputs.FullScreenBusy = false;", cases(AUTOMATIC),
     "restarts during a presentation"),
    ("restart-sound-ignored", TRAY, "inputs.Audio = sample.ForGroup(pids, NativeMethods.ProcessStartUtc, Stopwatch.GetTimestamp());",
     "inputs.Audio = AudioState.Silent;", cases(AUTOMATIC), "restarts in the middle of a call"),
    ("restart-gigabytes-wrong", TRAY, "bytes / (1024.0 * 1024.0 * 1024.0)", "bytes / (1024.0 * 1024.0)", TABLE,
     "restarts with hardly any memory in use"),
    ("restart-tool-ignored", TRAY, "                else if (kind == KIND_CLI) cli = true;\n", "",
     cases("Restart_is_refused_with_two_windows_or_a_running_tool"), "breaks off the work of the command line tool"),
    ("restart-tool-forgotten-at-once", TRAY, "            if (cli) _lastCliSeenUtc = DateTime.UtcNow;\n", "",
     cases("Command_line_tool_seen_a_moment_ago_delays_the_restart"), "restarts between two calls of the command line tool"),
    ("restart-no-pause-after-a-failure", TRAY, 'SetBackoff(result == "restarted" ? COOLDOWN_AFTER_RESTART : BACKOFF_FAILED);',
     'if (result == "restarted") SetBackoff(COOLDOWN_AFTER_RESTART);', cases("Restart_that_cannot_open_the_browser_is_told"),
     "tries again every minute"),
    ("restart-no-pause-when-it-did-not-end", TRAY,
     "                    if (result == \"no-exit\") AddSignal(SIGNAL_BALLOON_NO_EXIT);\n                    SetBackoff(BACKOFF_FAILED);\n",
     "                    if (result == \"no-exit\") AddSignal(SIGNAL_BALLOON_NO_EXIT);\n", cases(NO_EXIT), "closes the window again and again"),
    ("restart-same-browser-again", TRAY, "                    _noExitMainPid = mainPid;\n", "", cases(NO_EXIT), "closes the window every six hours for nothing"),
    ("restart-never-opens-again", TRAY, "                    using (Outside.Start(psi)) { }\n                }\n                catch\n                {\n                    Interlocked.Exchange(ref _relaunchedTicks, 0);\n",
     "                }\n                catch\n                {\n                    Interlocked.Exchange(ref _relaunchedTicks, 0);\n",
     cases(RESTART), "the browser is gone"),
    ("restart-end-misread", TRAY, "(uint)ms) == NativeMethods.WAIT_OBJECT_0;", "(uint)ms) != NativeMethods.WAIT_OBJECT_0;", cases(RESTART),
     "the window does not go back to the tray and a wrong warning appears"),
    ("restart-stays-on-screen", TRAY, "rehide ? startTicks + TimeSpan.FromMilliseconds(REHIDE_GRACE_MS).Ticks : 0", "0", cases(RESTART),
     "the window pops up after an automatic restart"),
    ("restart-loses-the-profile", TRAY, "RelaunchOptions.Build(NativeMethods.ProcessArguments(mainPid))", "RelaunchOptions.Build(null)", cases(RESTART),
     "the browser comes back with another profile"),
    ("restart-file-name-becomes-an-option", TRAY, '                if (name == "single-argument") break;\n', "", TABLE + cases(RESTART),
     "the name of an opened file gives the browser an option, for example to start another program"),
    ("restart-end-of-options-ignored", TRAY, '                if (argument == "--") break;\n', "", TABLE, "a page or file name becomes an option of the browser"),
    ("restart-click-forgotten", TRAY, "                            if (_showAfterRestart) AddSignal(SIGNAL_SHOW_WINDOW);\n", "",
     cases("Icon_clicked_during_a_restart_opens_a_window_that_comes_up_minimized"), "a click on the icon during a restart has no effect"),
    ("restart-click-starts-another-browser", TRAY,
     "            if (_restarting || RelaunchSettling())\n            {\n                // A restart is opening",
     "            if (_cleanedUp)\n            {\n                // A restart is opening",
     cases("Icon_clicked_during_a_restart_leaves_the_window_open"), "a click on the icon during a restart opens a second browser"),
    ("restart-remembers-an-old-click", TRAY, "            _showAfterRestart = false;\n            _rehideCounts.Clear();\n", "            _rehideCounts.Clear();\n",
     cases("Click_during_one_restart_does_not_change_the_next"), "after one click the window pops up at every automatic restart"),
    ("restart-minimizes-without-end", TRAY, "                        if (done < 2)\n", "                        if (done < 2000)\n",
     cases("Window_brought_back_after_a_restart_stays_open"), "the window cannot be opened from the taskbar after a restart"),
    ("restart-takes-no-answer-for-a-yes", TRAY, "                    if (answer == PROMPT_STILL_OPEN)\n",
     "                    if (answer == PROMPT_STILL_OPEN && _cleanedUp)\n", cases("Page_that_goes_on_asking_is_left_alone"),
     "starts another browser over the one that still asks"),
    ("restart-during-a-sign-out", TRAY, "            SystemEvents.SessionEnding += OnSessionEnding;\n", "",
     cases("Browser_waits_until_Windows_has_decided_about_a_sign_out"), "opens the browser while Windows closes it"),
    ("restart-old-file-name", TRAY, "                string path = BrowserPath(mainPid);\n",
     "                string path = NativeMethods.ImagePath(mainPid);\n", cases(RENAMED), "after an update of the browser the old version is started"),
    ("restart-refusal-not-told", TRAY, '                else if (decision == "not-running") ShowBalloon(BALLOON_NOT_RUNNING);\n', "",
     cases("Restart_that_cannot_happen_says_why"), "Restart the browser now does nothing and nobody says why"),
    ("restart-memory-not-told", TRAY, "                ShowBalloon(BALLOON_HIGH);\n", "", cases("Memory_far_over_the_limit_is_told_once_an_hour"),
     "nobody says that memory runs out while automatic restart is off"),
    ("restart-memory-told-every-minute", TRAY, "                _lastBalloonUtc = now;\n", "", cases("Memory_far_over_the_limit_is_told_once_an_hour"),
     "the same message every minute"),
    ("restart-exit-leaves-it-closed", TRAY, "            if (_restartCritical)\n            {\n                // The browser is closed",
     "            if (_restartCritical && _cleanedUp)\n            {\n                // The browser is closed",
     cases("Exit_during_a_restart_waits_until_the_browser_is_back"), "ending the helper leaves the browser closed"),
    ("restart-hides-after-exit", TRAY, "bool rehide = rehideAfter && !_showAfterRestart;", "bool rehide = rehideAfter;",
     cases("Exit_during_a_restart_waits_until_the_browser_is_back"), "nobody is left to bring the window back"),
    ("restart-does-not-wait-for-a-window", TRAY, "                        if (recovery.Confirmed)\n", "                        if (recovery != null)\n",
     cases("Restarted_browser_without_a_window_is_told_and_not_started_twice"), "a failed restart is reported as done"),
    # Settings
    ("setting-automatic-on-by-default", TRAY, "        autoRestart = $false\n", "        autoRestart = $true\n", PREFS, "new users get automatic restarts without asking"),
    ("setting-browser-starts-by-default", TRAY, "        autoStartAside = $false\n", "        autoStartAside = $true\n",
     SETTINGS + documents("settings_and_their_defaults"), "the browser opens although nobody asked for it"),
    ("setting-korean-by-default", TRAY, "        language = 'auto'\n", "        language = 'ko'\n",
     SETTINGS + documents("settings_and_their_defaults"), "an English Windows gets a Korean menu"),
    ("setting-saved-off-ignored", TRAY, "    $settings.AutoRestart = $Prefs.autoRestart\n", "    $settings.AutoRestart = $true\n", SETTINGS,
     "restarts although it was turned off"),
    ("setting-off-ignored-inside", TRAY, "            _autoRestart = settings.AutoRestart;\n", "            _autoRestart = true;\n",
     cases("Automatic_restart_stays_off_when_it_is_off"), "restarts although it was turned off"),
    ("setting-swapped", TRAY, "            _restartIdleMinutes = Math.Max(1, settings.RestartIdleMinutes);\n",
     "            _restartIdleMinutes = Math.Max(1, settings.RestartCliQuietMinutes);\n", cases("Every_setting_reaches_the_helper_and_the_file"),
     "waits for the wrong number of minutes"),
    ("setting-save-failure-not-told", TRAY, "                if (tell) ShowBalloon(BALLOON_SAVE_FAILED);\n", "",
     cases("Setting_that_cannot_be_saved_is_told"), "a choice is lost without a word"),
    ("setting-close-only-one-way", TRAY, "            _closeToTray = !_closeToTray;\n", "            _closeToTray = false;\n",
     cases("Turned_off_the_X_closes_as_usual"), "hiding with the X can be switched off, but not on again"),
    ("setting-restart-only-one-way", TRAY, "            _autoRestart = !_autoRestart;\n", "            _autoRestart = false;\n",
     cases("Automatic_restart_stays_off_when_it_is_off"), "automatic restart cannot be switched on"),
    ("setting-language-always-korean", TRAY, "            else Korean = System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == \"ko\";\n",
     "            else Korean = true;\n", cases("Language_follows_Windows_unless_one_is_chosen"), "an English Windows gets a Korean menu"),
    ("settings-lost-over-a-comma", TRAY, "            if (_prefsUnreadable && !tell) return;\n", "", cases(UNREADABLE),
     "one wrong comma in the file costs every other choice"),
    ("settings-no-copy-of-the-old-file", TRAY, '_prefsUnreadable ? _prefsPath + ".bad" : null', "null", cases(UNREADABLE),
     "one wrong comma in the file costs every other choice"),
    ("settings-unreadable-not-told", TRAY, "            if (_prefsUnreadable)\n", "            if (_prefsUnreadable && _cleanedUp)\n", cases(UNREADABLE),
     "the defaults apply and nobody says why"),
    ("settings-lost-over-an-option", TRAY, "    if ($changed -and !$prefs.unreadable) {\n", "    if ($changed) {\n", KEPT,
     "a start with an option costs every choice in a file with one wrong comma"),
    ("settings-unreadable-not-noticed", TRAY, "            $prefs.unreadable = $true\n", "", script("settings_file_that_cannot_be_read_is_noticed"),
     "the defaults apply and nobody says why"),
    ("settings-empty-object-refused", TRAY, "$names = @($obj.PSObject.Properties | ForEach-Object { $_.Name })", "$names = @($obj.PSObject.Properties.Name)",
     script("settings_file_that_cannot_be_read_is_noticed"), "says that a correct file cannot be read"),
    ("settings-shared-by-a-writer-given-up", TRAY, "'Open', 'Read', 'ReadWrite, Delete')", "'Open', 'Read', 'Read')",
     script("settings_file_in_use_is_read_a_moment_later"), "the helper runs without the settings of the user"),
    ("settings-in-use-given-up", TRAY, "if ($try -ge 10 -or ", "if ($try -ge 1 -or ", script("settings_file_in_use_is_read_a_moment_later"),
     "the defaults apply because a backup had the file open for a moment"),
    ("setting-start-script-forgotten", TRAY, "    $settings.AsideUpScript = $AsideUpScript\n", "", script("every_path_is_handed_over"),
     "the own start script is never used"),
    ("setting-shortcut-folder-forgotten", TRAY, "    $settings.StartupDir = $StartupDir\n", "", script("every_path_is_handed_over"),
     "the shortcut is made in another folder than the one that was asked for"),
    ("option-of-a-second-start-not-told", TRAY,
     "    if ($ignored.Count) { [void][CloseToTrayHelper.AsideIpc]::SendCommand([CloseToTrayHelper.TrayIpcCommand]::OptionsNotUsed) }\n", "    if ($ignored.Count) { }\n",
     script("commands_and_second_starts_reach_the_running_helper"), "an option has no effect and nobody says so"),
    ("option-misspelled-is-ignored", TRAY, "[CmdletBinding(PositionalBinding = $false)]\n", "", OPTIONS, "-Quit starts a helper instead of ending one"),
    ("option-mode-not-kept", TRAY, "if ($Mode) { $prefs.mode = $Mode; $changed = $true }", "if ($Mode) { $prefs.mode = $Mode }", KEPT,
     "the choice is gone after the next start"),
    ("option-no-close-not-kept", TRAY, "if ($NoCloseToTray) { $prefs.closeToTray = $false; $changed = $true }",
     "if ($NoCloseToTray) { $prefs.closeToTray = $false }", KEPT, "the X hides again after the next start"),
    ("option-close-not-kept", TRAY, "if ($CloseToTray) { $prefs.closeToTray = $true; $changed = $true }",
     "if ($CloseToTray) { $prefs.closeToTray = $true }", KEPT, "the X closes the browser again after the next start"),
    ("option-language-not-kept", TRAY, "if ($Language) { $prefs.language = $Language.ToLowerInvariant(); $changed = $true }",
     "if ($Language) { $prefs.language = $Language.ToLowerInvariant() }", KEPT, "the menu is in the other language after the next start"),
    ("option-language-in-capitals", TRAY, "$prefs.language = $Language.ToLowerInvariant()", "$prefs.language = $Language", KEPT,
     "-Language EN has no effect, and nobody says so"),
    ("setting-language-in-capitals", TRAY, "($obj.language -in 'auto', 'ko', 'en')", "($obj.language -cin 'auto', 'ko', 'en')", SETTINGS,
     "KO in the settings file has no effect"),
    # Installer and uninstaller
    ("install-overwrites-edited-file", INSTALL, "            if ($before -notin $known) {\n", "            if ($false) {\n",
     install("edited_app_file_blocks_the_entire_upgrade", "foreign_skill_in_an_explicit_directory_blocks_before_anything_is_changed"),
     "a file that the user edited is lost"),
    ("install-overwrites-file-edited-meanwhile", INSTALL,
     '        if ((Get-Digest $Path $StopAt) -ne $Before) { throw "File changed during installation: $Path" }\n', "",
     install("file_changed_after_the_last_check_is_not_overwritten"), "a file that the user edits during the update is lost"),
    ("install-accepts-a-changed-source", INSTALL,
     '        if ($Source -and (Get-Digest $temp $StopAt) -ne $After) { throw "Source changed: $Source" }\n', "",
     install("release_file_changed_after_planning_is_not_installed"), "installs a file that nobody checked"),
    ("install-forgets-the-old-default", INSTALL, "    Save-OldRestartDefault $appPlan\n", "",
     install("update_keeps_automatic_restart_on_for_existing_users"), "an update switches automatic restart off without asking"),
    ("install-switches-restart-on-again", INSTALL,
     "if ('autoRestart' -in (Get-PropertyNames $current) -and $current.autoRestart -is [bool]) { return }", "if ($false) { return }",
     install("update_changes_only_the_restart_key"), "an update restarts the browser of someone who had switched that off"),
    ("running-helper-not-found", UNINSTALL, "FindWindow([NullString]::Value, ", "FindWindow($null, ",
     install("restart_replaces_a_running_helper", "uninstall_stops_its_running_helper"), "the old helper goes on running after an update (as in v0.4.1)"),
    ("uninstall-ends-another-helper", UNINSTALL, "        IsOwn = $named -eq $script -or [BundleNative]::IsSameFile($named, $script)\n", "        IsOwn = $true\n",
     install("helper_from_another_folder_is_left_alone"), "ends the helper of another installation"),
    ("uninstall-deletes-edited-file", UNINSTALL, "if ($curHash -and !$Force -and $curHash -notin $known) {", "if ($false) {",
     install("uninstall_self_deletes_preserves_user_files_and_guards_edits"), "a file that the user edited is lost"),
    ("uninstall-trusts-any-list", UNINSTALL, "if ($state.appDir -isnot [string] -or $state.appDir -ne $Owner) {", "if ($false) {",
     install("copied_app_manifest_and_shared_skills_rejected"), "removes the skills of another installation"),
    ("uninstall-stops-at-a-folder-in-use", UNINSTALL,
     '                Write-Host "Left an empty folder that another program is using. Delete it later: $Dir"\n', '                throw "in use: $Dir"\n',
     install("uninstall_goes_on_when_a_program_works_in_the_folder"), "the settings stay and the uninstaller says that it failed"),
    ("uninstall-deletes-settings-to-keep", UNINSTALL, "            if ($KeepPrefs.IsPresent -or !(Test-Path", "            if (!(Test-Path",
     install("uninstall_keeps_the_settings_when_asked"), "-KeepPrefs has no effect"),
    ("uninstall-leaves-the-shortcut", UNINSTALL, "        Invoke-FileOperation 'remove' $shortcut { Remove-Item -LiteralPath $shortcut -Force }\n", "",
     install("uninstall_self_deletes_preserves_user_files_and_guards_edits"), "Windows reports a missing file at every sign-in"),
    ("uninstall-takes-a-foreign-shortcut", UNINSTALL, "            (Test-BundleFile $Matches[1] $launcher)) {\n", "            $true) {\n",
     install("custom_uninstaller_remembers_skills_and_preserves_other_install"), "another installation no longer starts at sign-in"),
    ("uninstall-gives-up-early", UNINSTALL, "[int] $TimeoutSeconds = 190)", "[int] $TimeoutSeconds = 5)",
     documents("numbers_in_the_behaviour_documents"), "an update fails while the browser restarts"),
    ("install-starts-the-wrong-file", INSTALL, "        $vbs = Join-Path $app 'close-to-tray-launch.vbs'\n", "        $vbs = Join-Path $app 'close-to-tray.vbs'\n",
     install("restart_replaces_a_running_helper", "restart_starts_a_helper_when_none_runs"), "no helper runs after an update with -Restart"),
    ("launcher-without-permission", LAUNCHER, " -NoProfile -ExecutionPolicy Bypass -STA", " -NoProfile -STA",
     script("program_starts_from_its_launcher_and_ends") + install("launcher_ignores_a_foreign_module_path"), "nothing starts on a new Windows"),
    ("install-without-permission", "install.cmd", " -NoProfile -ExecutionPolicy Bypass -File", " -NoProfile -File",
     install("entry_points_survive_a_foreign_module_path"), "nothing can be installed on a new Windows"),
    ("uninstall-without-permission", "uninstall.cmd",
     '\n(goto) 2>nul & "%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass',
     '\n(goto) 2>nul & "%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoLogo -NoProfile',
     install("entry_points_survive_a_foreign_module_path"), "nothing can be uninstalled on a new Windows"),
    ("install-silent-about-a-lost-choice", INSTALL, "    $unknown = !$script.Before -and $Plan.Old\n", "    $unknown = $false\n",
     install("missing_old_script_is_no_reason_to_be_silent_about_automatic_restart"), "automatic restart is off after the update and nobody says so"),
    ("install-names-the-wrong-helper", INSTALL, "        if ($helper -and !$helper.IsOwn) {\n            Write-Host \"Notice:", "        if ($false) {\n            Write-Host \"Notice:",
     install("helper_from_another_folder_is_left_alone"), "advises -Restart, which then fails"),
    ("install-fails-over-an-unknown-helper", INSTALL, "        try { $helper = Get-HelperListener $app } catch { Write-Verbose $_.Exception.Message }\n",
     "        $helper = Get-HelperListener $app\n", install("unverifiable_helper_is_never_signalled"), "a finished installation is reported as failed"),
    ("install-silent-about-old-skills", INSTALL, "            if ($old.Count) {\n", "            if ($false) {\n",
     install("app_only_update_of_an_old_version_names_the_skills_it_leaves_behind"), "the skills stay after the helper was uninstalled"),
    ("install-names-skills-of-another-installation", INSTALL, "try { (Read-Installation 'aside-repl' $_).State } catch { $false }",
     "Test-Path -LiteralPath (Join-Path $_ $manifestName) -PathType Leaf",
     install("app_only_update_does_not_name_the_skills_of_another_installation"), "advises something that then fails"),
    ("install-takes-a-network-path", INSTALL, "if ($target -notmatch '^[A-Za-z]:\\\\') {", "if ($false) {",
     install("skill_folder_on_a_network_path_is_refused"), "says that a list is damaged that does not exist"),
    ("install-error-without-advice", INSTALL, "    if ($advice) { [Console]::Error.WriteLine($advice) }\n", "",
     install("errors_that_only_the_user_can_solve_say_what_to_do"), "an error names a problem and no way out"),
    ("uninstall-error-without-advice", UNINSTALL, "    if ($advice) { [Console]::Error.WriteLine($advice) }\n", "",
     install("errors_that_only_the_user_can_solve_say_what_to_do"), "an error names a problem and no way out"),
    ("uninstall-error-names-no-file", UNINSTALL, "            return Invoke-FileOperation 'read' $Path {\n", "            return & {\n",
     install("error_names_a_file_that_is_locked"), "nobody knows which file another program has locked"),
    ("uninstall-silent-about-old-files", UNINSTALL, "if ($old.Name -like 'app-backup-*') {", "if ($false) {",
     install("missing_manifest_is_reported_and_repaired"), "a folder with old files stays, and nobody says so"),
    ("uninstall-leaves-copies-of-the-settings", UNINSTALL, '        foreach ($file in $prefsFile, "$prefsFile.new", "$prefsFile.bad") {\n',
     "        foreach ($file in $prefsFile) {\n", install("uninstall_keeps_the_settings_when_asked"), "files and a folder stay behind"),
    ("release-with-a-stray-file", RELEASE, '    "SECURITY.md",\n', '    "SECURITY.md",\n    "tests/broken_copies.py",\n',
     release("deterministic_slim_release_zip_and_sha256sums"), "a file that nobody meant to publish is in the ZIP"),
    ("release-of-uncommitted-files", RELEASE, "        if changed:\n", "        if False:\n", release("build_for_a_tag_takes_only_what_the_tag_names"),
     "the ZIP holds something else than its tag"),
    ("release-with-an-uncommitted-list", RELEASE, "    files = (*RELEASE_FILES, \"tools/build_release_zip.py\")\n", "    files = RELEASE_FILES\n",
     release("build_for_a_tag_takes_only_what_the_tag_names"), "the ZIP lacks a file and nobody notices"),
    ("release-of-another-commit", RELEASE, "        if names_another_commit(REPO_ROOT, args.tag):\n", "        if False:\n",
     release("build_for_a_tag_takes_only_what_the_tag_names"), "the ZIP holds something else than its tag"),
    ("release-with-another-python", RELEASE, "        if sys.version_info[:2] != RELEASE_PYTHON:\n", "        if False:\n",
     release("build_for_a_tag_takes_only_what_the_tag_names"), "nobody can build the same ZIP again"),
    # Runner of the skill
    ("runner-starts-a-planted-program", RUNNER, "        if not absolute:\n            continue\n", "",
     runner("current_folder_and_relative_path_entries_are_not_searched"), "starts an aside.cmd that lies in a downloaded folder"),
    ("runner-lets-cmd-run-the-script", RUNNER, "        if problem:\n            parser.exit(2, problem)\n", "",
     runner("refused_batch_script_runs_nothing"), "a part of the script runs as a Windows command"),
    ("runner-forgets-quotation-marks", RUNNER, "        if units > WINDOWS_MAX_COMMAND_UNITS:\n", "        if False:\n",
     runner("quotation_marks_count_twice_for_the_limit"), "a long script fails with an error of Windows"),
    ("runner-overwrites-an-earlier-result", RUNNER, '        out = stdout.open("xb")\n', '        out = stdout.open("wb")\n',
     runner("out_never_overwrites_results_of_a_second_call"), "two calls with the same folder mix their results"),
    ("runner-waits-for-hours", RUNNER, "DEFAULT_TIMEOUT_SECONDS = 120", "DEFAULT_TIMEOUT_SECONDS = 12000",
     documents("defaults_that_the_text_repeats"), "an agent waits for hours for a script that hangs"),
    ("runner-timeout-looks-fine", RUNNER, "            timed_out = True\n            exit_code = 124\n", "            timed_out = True\n            exit_code = 0\n",
     runner("timeout_enforced_with_exit_124"), "a call that ran out of time is reported as done"),
    ("runner-ctrl-c-hides-the-results", RUNNER,
     '        except KeyboardInterrupt:\n            err.write(b"Aside REPL was interrupted.\\n")\n            exit_code = 130\n', "",
     runner("ctrl_c_ends_the_call_and_still_reports_the_folder"), "Ctrl+C ends in a long error of Python and no result"),
    ("runner-does-not-wait-for-the-output", RUNNER, "                wait_for_tree(deadline)\n", "",
     runner("waits_for_successful_child_after_cmd_shim_exits"), "the end of the output is missing"),
    ("runner-killed-leaves-the-script", RUNNER, "limits = ExtendedLimits(flags=0x2000)", "limits = ExtendedLimits(flags=0)",
     runner("killing_only_the_runner_ends_the_cli_and_its_child"), "a script goes on although its caller is gone"),
]

# The controller tests have stand-ins for the mouse and the taskbar, so they cannot see these.
ON_SCREEN = [
    ("screen-hook-stays-lost", TRAY, "            _silentMoves = 0;\n            UninstallHook();\n            EnsureHook();\n            return true;\n",
     "            _silentMoves = 0;\n            return true;\n",
     screen("17_close_button_works_again_after_windows_dropped_the_mouse_hook"), "after Windows dropped the hook the X closes the browser"),
    ("screen-button-stays", TRAY, "try { return _list.DeleteTab(hwnd) == 0; } catch { return false; }", "return true;",
     screen("02_minimize_button_removes_the_taskbar_button"), "a minimized browser stays in the taskbar"),
    ("screen-clock-set-back", TRAY, "            return new DateTime(TimeSpan.TicksPerDay + passed);\n", "            return DateTime.UtcNow;\n",
     screen("23_tray_goes_on_after_the_clock_was_set_back"), "nothing goes to the tray until the clock has caught up"),
    ("screen-full-screen-unnoticed", TRAY, "                return SHQueryUserNotificationState(out state) == 0 && IsFullScreenState(state);\n",
     "                return SHQueryUserNotificationState(out state) != 0 && IsFullScreenState(state);\n",
     screen("22_full_screen_program_is_recognized"), "the browser restarts during a presentation"),
]

SAME_BEHAVIOUR = [
    ("same-operands-swapped", TRAY, "_miCloseToTray.Checked = _closeToTray && _closeInterceptor.IsHookActive;",
     "_miCloseToTray.Checked = _closeInterceptor.IsHookActive && _closeToTray;", ["test_controller", "test_close_to_tray"], ""),
    ("same-extra-variable", TRAY, "            var copy = new HashSet<int>(pids);", "            var group = pids;\n            var copy = new HashSet<int>(group);",
     ["test_controller", "test_close_to_tray"], ""),
]


def run(entry: tuple) -> tuple[str, bool, str, float]:
    name, file, old, new, tests, effect = entry
    broken = entry not in SAME_BEHAVIOUR
    started = time.monotonic()
    with separate_desktop.scratch_folder() as folder:
        copy = folder / "copy"
        shutil.copytree(REPO, copy, ignore=shutil.ignore_patterns(".git", "dist", "__pycache__"))
        path = copy / file
        raw = path.read_bytes()
        crlf = b"\r\n" in raw
        text = raw.decode("utf-8").replace("\r\n", "\n")
        if text.count(old) != 1:
            return name, False, f"out of date: the text to replace occurs {text.count(old)} times in {file}", 0
        text = text.replace(old, new)
        path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
        env = dict(os.environ, CTT_GROUPS="1" if broken else "3", PYTHONDONTWRITEBYTECODE="1", TEMP=str(folder), TMP=str(folder))
        env.pop("CTT_SCRIPT", None)
        ok, notes = True, []
        # One test at a time: each of them has to notice the broken copy.
        for test in tests:
            selected = test.rsplit("test_controller.TestController.test_", 1)
            env["CTT_CASES"] = selected[1] if len(selected) == 2 else ""
            done = subprocess.run([sys.executable, "-m", "unittest", test], cwd=copy / "tests", env=env,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            output = done.stdout + done.stderr
            failed = re.findall(r"^FAIL: (\S+)", output, re.M)
            errors = re.findall(r"^ERROR: (\S+)", output, re.M)
            reasons = re.findall(r"^(?:AssertionError|desktop\.DesktopError): (?:False is not true : )?(.+)", output, re.M)
            if not broken:
                ok = ok and done.returncode == 0
                notes.append(f"{test}: " + ("passed" if done.returncode == 0 else f"FAILED {' '.join(failed + errors)}\n{output[-2500:]}"))
            elif errors or NO_RESULT in output:
                ok = False
                notes.append(f"{test}: did not run to the end, so it proves nothing\n{output[-1500:]}")
            elif failed:
                notes.append(f"{test.rsplit('.', 1)[1]}: {reasons[0][:160] if reasons else 'failed'}")
            else:
                ok = False
                notes.append(f"NOT NOTICED by {test} ({effect})")
    return name, ok, "\n      ".join(notes), time.monotonic() - started


def main(arguments: list[str]) -> int:
    entries, at_once = BROKEN + SAME_BEHAVIOUR, AT_ONCE
    if "--screen" in arguments:
        if os.environ.get("CLOSE_TO_TRAY_DESKTOP") != "1":
            print("--screen moves the mouse and changes the clock: set CLOSE_TO_TRAY_DESKTOP=1 on a desktop that nobody uses")
            return 2
        arguments.remove("--screen")
        entries, at_once = ON_SCREEN, 1
    if "--part" in arguments:
        at = arguments.index("--part")
        part, parts = map(int, arguments[at + 1].split("/"))
        del arguments[at:at + 2]
        entries = entries[part - 1::parts]
    if arguments:
        entries = [entry for entry in entries if entry[0].startswith(tuple(arguments))]
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(at_once) as pool:
        for name, ok, note, seconds in pool.map(run, entries):
            bad += not ok
            print(f"{'ok  ' if ok else 'BAD '} {name} ({seconds:.0f} s)\n      {note}", flush=True)
    print(f"{len(entries) - bad} of {len(entries)} as expected")
    return 1 if bad or not entries else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
