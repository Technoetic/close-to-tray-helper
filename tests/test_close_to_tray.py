"""Unit tests for close-to-tray.ps1, close-to-tray-launch.vbs, and installer scripts (Windows only).

The self-test shows three small top-most test windows for a moment and installs a
temporary global mouse hook, so it runs only when CLOSE_TO_TRAY_SELFTEST=1 is set.
"""
from __future__ import annotations

import concurrent.futures
import ctypes
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1]
TRAY_PS1 = SCRIPTS_DIR / "close-to-tray.ps1"
LAUNCHER_VBS = SCRIPTS_DIR / "close-to-tray-launch.vbs"
INSTALL_PS1 = SCRIPTS_DIR / "install.ps1"
INSTALL_CMD = SCRIPTS_DIR / "install.cmd"
UNINSTALL_PS1 = SCRIPTS_DIR / "uninstall.ps1"
UNINSTALL_CMD = SCRIPTS_DIR / "uninstall.cmd"
PS_EXE = str(pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
RUN_SELFTEST = os.environ.get("CLOSE_TO_TRAY_SELFTEST") == "1"


def _run_ps(args: list[str], timeout: int = 60, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PS_EXE, "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=None if env is None else {**os.environ, **env},
    )


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestCloseToTray(unittest.TestCase):
    def test_files_exist_and_are_pure_ascii(self) -> None:
        for path in (TRAY_PS1, LAUNCHER_VBS, INSTALL_PS1, INSTALL_CMD, UNINSTALL_PS1, UNINSTALL_CMD):
            self.assertTrue(path.is_file(), f"Missing {path}")
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"Unexpected BOM in {path.name}")
            non_ascii = [b for b in raw if b >= 128]
            self.assertEqual(non_ascii, [], f"Non-ASCII bytes found in {path.name}")

    def test_launcher_vbs_has_hidden_sta_invocation(self) -> None:
        text = LAUNCHER_VBS.read_text(encoding="ascii")
        self.assertIn("close-to-tray.ps1", text)
        self.assertIn("-STA", text)
        self.assertIn("-WindowStyle Hidden", text)
        self.assertIn("shell.Run cmd, 0, False", text)

    def test_powershell_syntax_valid(self) -> None:
        for script in (TRAY_PS1, INSTALL_PS1, UNINSTALL_PS1):
            with self.subTest(script=script.name):
                cmd = (
                    "$t=$null; $e=$null; "
                    f"[void][System.Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$t, [ref]$e); "
                    "if ($e.Count -gt 0) { $e | ForEach-Object { Write-Error $_.Message }; exit 1 } "
                    "Write-Output 'PARSE_OK'"
                )
                proc = _run_ps(["-Command", cmd])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("PARSE_OK", proc.stdout)

    def test_ipc_reports_not_running_when_no_listener_exists(self) -> None:
        hwnd = ctypes.windll.user32.FindWindowW(None, "CloseToTrayHelperIpcListener")
        if hwnd:
            self.skipTest("A live CloseToTrayHelperIpcListener window is active on this desktop")
        proc = _run_ps(["-File", str(TRAY_PS1), "-Show", "-Json"])
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout.strip())
        self.assertEqual(data["action"], "show")
        self.assertFalse(data["running"])
        self.assertFalse(data["sent"])

    @unittest.skipUnless(RUN_SELFTEST, "set CLOSE_TO_TRAY_SELFTEST=1 to run the desktop self-test")
    def test_self_test_close_intercept_and_prefs_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefs = pathlib.Path(td) / "prefs.json"
            proc1 = _run_ps([
                "-File", str(TRAY_PS1),
                "-SelfTest", "-Json",
                "-PrefsPath", str(prefs),
                "-StartupDir", td,
                "-Mode", "HideWindow",
                "-NoCloseToTray",
            ])
            self.assertEqual(proc1.returncode, 0, proc1.stderr or proc1.stdout)
            data1 = json.loads(proc1.stdout.strip())
            self.assertTrue(data1["self_test_ok"])
            self.assertTrue(data1["window_recovery"])
            self.assertEqual(data1["mode"], "HideWindow")
            self.assertFalse(data1["close_to_tray"])
            self.assertTrue(data1["launcher_found"])
            self.assertIn("aside_up_found", data1)
            self.assertTrue(data1["ipc_msg_registered"])
            self.assertGreaterEqual(data1["tooltip_max_len"], 27)
            self.assertLessEqual(data1["tooltip_max_len"], 63)
            self.assertEqual(data1["apartment_state"], "STA")
            self.assertTrue(data1["icon_extracted"])
            self.assertEqual(data1["icon_from_exe"], data1["aside_exe_found"])
            self.assertTrue(prefs.is_file())

            ci = data1["close_intercept"]
            self.assertTrue(ci["hook_installed"])
            self.assertTrue(ci["hook_unhooked"])
            self.assertTrue(ci["uia_close_found"])
            self.assertTrue(ci["htclose_matched"])
            self.assertTrue(ci["single_intercepted"])
            self.assertTrue(ci["paired_up_swallowed"])
            self.assertTrue(ci["htclose_fallback_intercepted"])
            self.assertTrue(ci["client_passed"])
            self.assertTrue(ci["occluded_passed"])
            self.assertTrue(ci["multi_target_verified"])
            self.assertTrue(ci["multi_passed"])
            self.assertTrue(ci["disabled_passed"])

            # Second call without override flags should reload persisted prefs.
            proc2 = _run_ps([
                "-File", str(TRAY_PS1),
                "-SelfTest", "-Json",
                "-PrefsPath", str(prefs),
                "-StartupDir", td,
            ])
            self.assertEqual(proc2.returncode, 0, proc2.stderr or proc2.stdout)
            data2 = json.loads(proc2.stdout.strip())
            self.assertEqual(data2["mode"], "HideWindow")
            self.assertFalse(data2["close_to_tray"])

            # Third call with -CloseToTray restores true and persists it.
            proc3 = _run_ps([
                "-File", str(TRAY_PS1),
                "-SelfTest", "-Json",
                "-PrefsPath", str(prefs),
                "-StartupDir", td,
                "-CloseToTray",
            ])
            self.assertEqual(proc3.returncode, 0, proc3.stderr or proc3.stdout)
            data3 = json.loads(proc3.stdout.strip())
            self.assertTrue(data3["close_to_tray"])

    def test_restart_browser_ipc_reports_not_running_when_no_listener_exists(self) -> None:
        hwnd = ctypes.windll.user32.FindWindowW(None, "CloseToTrayHelperIpcListener")
        if hwnd:
            self.skipTest("A live CloseToTrayHelperIpcListener window is active on this desktop")
        proc = _run_ps(["-File", str(TRAY_PS1), "-RestartBrowser", "-Json"])
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout.strip())
        self.assertEqual(data["action"], "restart-browser")
        self.assertFalse(data["running"])
        self.assertFalse(data["sent"])

    def test_restart_policy_table_passes(self) -> None:
        # Pure decision table and prefs reading: no window is shown and no other process is touched.
        with tempfile.TemporaryDirectory() as td:
            proc = _run_ps([
                "-File", str(TRAY_PS1),
                "-PolicyTest", "-Json",
                "-PrefsPath", str(pathlib.Path(td) / "prefs.json"),
            ], timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            data = json.loads(proc.stdout.strip())
            self.assertEqual(data["action"], "policy-test")
            self.assertTrue(data["ok"], data["failed"])
            self.assertEqual(data["failed"], "")
            self.assertGreaterEqual(data["cases"], 90)
            prefs = data["prefs"]
            self.assertEqual(
                (prefs["auto_restart"], float(prefs["restart_at_gb"]), float(prefs["restart_after_hours"]), int(prefs["restart_idle_minutes"])),
                (False, 4.0, 0.0, 10),
            )

    def policy_test(self, body: str | None, *options: str, env: dict[str, str] | None = None) -> dict:
        """What the script makes of a settings file. Opens no window and touches no other process."""
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "prefs.json"
            if body is not None:
                path.write_text(body, encoding="utf-8")
            proc = _run_ps(["-File", str(TRAY_PS1), "-PolicyTest", "-Json", "-PrefsPath", str(path), *options], timeout=90, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return json.loads(proc.stdout.strip())

    def test_restart_prefs_are_validated(self) -> None:
        # (name, prefs file body, expected (autoRestart, restartAtGB, restartAfterHours, restartIdleMinutes, restartCliQuietMinutes))
        cases = [
            ("no-file", None, (False, 4.0, 0.0, 10, 15)),
            ("custom", '{"mode":"DeleteTab","autoRestart":true,"restartAtGB":8,"restartAfterHours":24,"restartIdleMinutes":30,"restartCliQuietMinutes":45}',
             (True, 8.0, 24.0, 30, 45)),
            ("out-of-range", '{"mode":"DeleteTab","restartAtGB":0.1,"restartAfterHours":5000,"restartIdleMinutes":0,"restartCliQuietMinutes":0}',
             (False, 4.0, 0.0, 10, 15)),
            ("zero-turns-a-trigger-off", '{"mode":"DeleteTab","restartAtGB":0,"restartAfterHours":0}', (False, 0.0, 0.0, 10, 15)),
            ("numeric-strings", '{"mode":"DeleteTab","restartAtGB":"6.5","restartIdleMinutes":"15"}', (False, 6.5, 0.0, 15, 15)),
            ("string-true-is-not-true", '{"mode":"DeleteTab","autoRestart":"true"}', (False, 4.0, 0.0, 10, 15)),
            ("junk-does-not-drop-a-valid-neighbor", '{"mode":"DeleteTab","restartAtGB":"abc","restartAfterHours":null,"restartIdleMinutes":20}',
             (False, 4.0, 0.0, 20, 15)),
            ("bools-are-not-numbers", '{"mode":"DeleteTab","restartAtGB":true,"restartIdleMinutes":false}', (False, 4.0, 0.0, 10, 15)),
            ("negative", '{"mode":"DeleteTab","restartAtGB":-3,"restartIdleMinutes":-5}', (False, 4.0, 0.0, 10, 15)),
            # Regression: without a "mode" key, StrictMode used to throw and drop every setting in the file.
            ("no-mode-key", '{"autoRestart":true,"restartAtGB":12}', (True, 12.0, 0.0, 10, 15)),
            ("v0.2.1-file", '{"mode":"HideWindow","autoStartAside":true,"closeToTray":false}', (False, 4.0, 0.0, 10, 15)),
            ("malformed", '{not json', (False, 4.0, 0.0, 10, 15)),
        ]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(lambda case: self.policy_test(case[1])["prefs"], cases))
        for (name, _, expected), prefs in zip(cases, answers):
            with self.subTest(case=name):
                self.assertEqual((
                    prefs["auto_restart"],
                    float(prefs["restart_at_gb"]),
                    float(prefs["restart_after_hours"]),
                    int(prefs["restart_idle_minutes"]),
                    int(prefs["restart_cli_quiet_minutes"]),
                ), expected)

    def test_every_setting_is_handed_over(self) -> None:
        # -PolicyTest prints the object that the resident helper starts with. Every value here differs from the default.
        body = {
            "mode": "HideWindow", "autoStartAside": True, "closeToTray": False, "autoRestart": True, "restartAtGB": 6.5,
            "restartAfterHours": 24, "restartIdleMinutes": 7, "restartCliQuietMinutes": 21, "language": "ko",
            "asideExe": "C:\\kept\\Aside.exe", "welcomeShown": True,
        }
        wrong_kind = {"mode": ["HideWindow"], "autoStartAside": "false", "closeToTray": "false", "restartAtGB": 6.5}
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            on, off, odd = pool.map(self.policy_test, map(json.dumps, [body, {"autoRestart": False, "restartAtGB": 6.5}, wrong_kind]))
        self.assertEqual(on["mode"], "HideWindow")
        settings = on["settings"]
        self.assertEqual({key: settings[key] for key in (
            "AutoStartAside", "CloseToTray", "AutoRestart", "RestartAtGB", "RestartAfterHours", "RestartIdleMinutes",
            "RestartCliQuietMinutes", "Language", "StoredAsideExe", "WelcomeShown", "StartAsideNow")}, {
            "AutoStartAside": True, "CloseToTray": False, "AutoRestart": True, "RestartAtGB": 6.5, "RestartAfterHours": 24.0,
            "RestartIdleMinutes": 7, "RestartCliQuietMinutes": 21, "Language": "ko", "StoredAsideExe": "C:\\kept\\Aside.exe",
            "WelcomeShown": True, "StartAsideNow": False})
        self.assertEqual(off["mode"], "DeleteTab")
        self.assertFalse(off["settings"]["AutoRestart"])
        self.assertTrue(off["settings"]["CloseToTray"])
        # A value of the wrong kind means the default for this one setting.
        self.assertEqual(odd["mode"], "DeleteTab")
        self.assertEqual([odd["settings"][key] for key in ("AutoStartAside", "CloseToTray", "RestartAtGB")], [False, True, 6.5])

    def test_unknown_options_and_stray_words_are_errors(self) -> None:
        # -PolicyTest keeps this harmless even for a script that would ignore the rest.
        for extra in (["-Quit"], ["stray"]):
            with self.subTest(extra=extra):
                proc = _run_ps(["-File", str(TRAY_PS1), "-PolicyTest", "-Json", *extra], timeout=90)
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertEqual(proc.stdout.strip(), "")
                self.assertIn(extra[0].lstrip("-"), proc.stderr)

    def test_browser_file_is_found_in_the_documented_order(self) -> None:
        # Two files that exist everywhere stand in for the browser; only their paths matter.
        system = pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        one, two = str(system / "cmd.exe"), str(system / "where.exe")
        kept = json.dumps({"asideExe": two})
        gone = json.dumps({"asideExe": r"C:\no such folder\Aside.exe"})
        nowhere = {"ASIDE_EXE": "", "LOCALAPPDATA": r"C:\no such folder"}
        # Windows sets the two Program Files variables itself for every new process, so an installed browser is found.
        usual = [pathlib.Path(os.environ.get(name, "")) / "Aside" / "Application" / "Aside.exe" for name in ("ProgramFiles", "ProgramFiles(x86)")]
        installed = next((str(path) for path in usual if path.is_file()), "")
        cases = [
            ("the option comes first", kept, ["-AsideExe", one], {**nowhere, "ASIDE_EXE": two}, one),
            ("then ASIDE_EXE", kept, [], {**nowhere, "ASIDE_EXE": one}, one),
            ("then the path in the settings", kept, [], nowhere, two),
            ("then the usual folders", None, [], nowhere, installed),
            ("a kept path without a file is skipped", gone, [], nowhere, installed),
            ("no network path", None, ["-AsideExe", "//invalid-host/share/Aside.exe"], nowhere, ""),
        ]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(lambda case: self.policy_test(case[1], *case[2], env=case[3]), cases))
        for (name, _, _, _, expected), data in zip(cases, answers):
            with self.subTest(case=name):
                self.assertEqual(data["settings"]["AsideExe"], expected)

    def test_second_start_answers_and_names_options_it_cannot_apply(self) -> None:
        # The test holds the mutex of a running helper; there is no helper window that could react.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.CreateMutexW(None, True, r"Local\Close-To-Tray-Helper")
        taken = ctypes.get_last_error() == 183   # ERROR_ALREADY_EXISTS
        try:
            if taken or not handle:
                self.skipTest("A helper is running in this session")
            with tempfile.TemporaryDirectory() as td:
                prefs = pathlib.Path(td) / "prefs.json"
                plain = _run_ps(["-File", str(TRAY_PS1), "-Json", "-StartAside"])
                options = _run_ps(["-File", str(TRAY_PS1), "-Json", "-Mode", "HideWindow", "-PrefsPath", str(prefs)])
                self.assertFalse(prefs.exists(), "a start that changes nothing must not write settings")
        finally:
            kernel32.CloseHandle(handle)
        self.assertEqual(plain.returncode, 0, plain.stderr or plain.stdout)
        self.assertEqual(json.loads(plain.stdout), {"action": "already-running", "ignored": []})
        self.assertEqual(options.returncode, 3, options.stderr or options.stdout)
        self.assertEqual(json.loads(options.stdout), {"action": "already-running", "ignored": ["Mode", "PrefsPath"]})

    def test_restart_feature_never_kills_the_browser(self) -> None:
        # The restart only asks windows to close; it must not end any process by force.
        text = TRAY_PS1.read_text(encoding="ascii")
        for banned in (".Kill(", "TerminateProcess", "taskkill", "Stop-Process"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("NativeMethods.WM_CLOSE", text)
        self.assertIn("--restore-last-session", text)

    def test_processes_are_opened_with_least_privilege(self) -> None:
        # Static source check: every OpenProcess call asks for PROCESS_QUERY_LIMITED_INFORMATION, plus SYNCHRONIZE
        # only where the restart waits for the browser to exit; nothing reads another process's memory or modules.
        text = TRAY_PS1.read_text(encoding="ascii")
        for banned in (".MainModule", "PROCESS_VM_READ", "ReadProcessMemory", "DuplicateHandle", ".HasExited", "p.StartTime"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("QueryFullProcessImageName", text)
        self.assertIn("public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;", text)
        self.assertIn("public const uint SYNCHRONIZE = 0x00100000;", text)
        calls = [a.replace("NativeMethods.", "").strip()
                 for a in re.findall(r"(?<!extern IntPtr )\bOpenProcess\(([^,]+),", text)]
        self.assertGreaterEqual(len(calls), 4, calls)
        for access in calls:
            self.assertIn(access, ("PROCESS_QUERY_LIMITED_INFORMATION", "SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION"))
        self.assertEqual(calls.count("SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION"), 1)

    def test_reopened_window_gives_the_foreground_back(self) -> None:
        # Static source check (the hand-back itself needs a live desktop): a reopened window that took the foreground
        # is minimized with SW_MINIMIZE, which hands the foreground to the window behind it; any other reopened window
        # is minimized without touching the foreground.
        text = TRAY_PS1.read_text(encoding="ascii")
        self.assertIn("public static extern IntPtr GetForegroundWindow();", text)
        self.assertRegex(
            text,
            r"GetWindowThreadProcessId\(NativeMethods\.GetForegroundWindow\(\), out fgPid\);\s+"
            r"int cmd = fgPid != 0 && fgPid == winPid \? NativeMethods\.SW_MINIMIZE : NativeMethods\.SW_SHOWMINNOACTIVE;\s+"
            r"NativeMethods\.ShowWindowAsync\(h, cmd\);",
        )

    def test_restart_is_not_read_as_restart_browser(self) -> None:
        # PowerShell accepts a unique prefix of a parameter name; -Restart must not close the browser. The parameter
        # list is read without running the script, and the script run below stays offline.
        keys = _run_ps(["-Command", f"(Get-Command -Name '{TRAY_PS1}').Parameters.Keys -join ','"])
        self.assertEqual(keys.returncode, 0, keys.stderr)
        names = keys.stdout.strip().split(",")
        self.assertIn("Restart", names)
        self.assertIn("RestartBrowser", names)
        # With -PolicyTest and a temporary settings file the run stays offline even if the -Restart guard were
        # removed (the script would then pass the policy test and exit 0, which fails below), so no skip is needed.
        with tempfile.TemporaryDirectory() as td:
            proc = _run_ps(["-File", str(TRAY_PS1), "-Restart", "-PolicyTest", "-Json",
                            "-PrefsPath", str(pathlib.Path(td) / "prefs.json")], timeout=90)
        self.assertEqual(proc.returncode, 2, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout.strip())
        self.assertEqual(data["action"], "none")
        self.assertEqual(data["browser"], "-RestartBrowser")

    def test_tray_icon_extracts_from_exe_and_falls_back_safely(self) -> None:
        # Load the compiled C# helper offline via -PolicyTest and exercise TryExtractIcon directly.
        cmd_exe = str(pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe")
        missing_exe = str(pathlib.Path(tempfile.gettempdir()) / "nonexistent-aside-icon-check.exe")
        aside_pf = str(pathlib.Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Aside" / "Application" / "Aside.exe")
        probe = (
            f"$null = & '{TRAY_PS1}' -PolicyTest -Json -PrefsPath '{missing_exe}.json'; "
            f"$cmdIco = [CloseToTrayHelper.AsideTrayContext]::TryExtractIcon('{cmd_exe}'); "
            "$cmdOk = ($null -ne $cmdIco -and $cmdIco.Width -gt 0 -and $cmdIco.Height -gt 0); "
            "if ($null -ne $cmdIco) { $cmdIco.Dispose() }; "
            "$emptyOk = ($null -eq [CloseToTrayHelper.AsideTrayContext]::TryExtractIcon('')); "
            f"$missOk = ($null -eq [CloseToTrayHelper.AsideTrayContext]::TryExtractIcon('{missing_exe}')); "
            "$uncOk = ($null -eq [CloseToTrayHelper.AsideTrayContext]::TryExtractIcon('\\\\invalid-host\\share\\Aside.exe')); "
            "$fwdUncOk = ($null -eq [CloseToTrayHelper.AsideTrayContext]::TryExtractIcon('//invalid-host/share/Aside.exe')); "
            "$mixUncOk = ($null -eq [CloseToTrayHelper.AsideTrayContext]::TryExtractIcon('\\/invalid-host\\share\\Aside.exe')); "
            f"$asidePath = '{aside_pf}'; "
            "$asideExists = (Test-Path -LiteralPath $asidePath -PathType Leaf); "
            "$asideOk = $true; "
            "if ($asideExists) { "
            "  $ai = [CloseToTrayHelper.AsideTrayContext]::TryExtractIcon($asidePath); "
            "  $asideOk = ($null -ne $ai -and $ai.Width -gt 0 -and $ai.Height -gt 0); "
            "  if ($null -ne $ai) { $ai.Dispose() } "
            "}; "
            "[ordered]@{ cmd_ok=$cmdOk; empty_ok=$emptyOk; miss_ok=$missOk; unc_ok=$uncOk; fwd_unc_ok=$fwdUncOk; mix_unc_ok=$mixUncOk; aside_exists=$asideExists; aside_ok=$asideOk } | ConvertTo-Json -Compress"
        )
        proc = _run_ps(["-Command", probe], timeout=90)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(res["cmd_ok"], res)
        self.assertTrue(res["empty_ok"], res)
        self.assertTrue(res["miss_ok"], res)
        self.assertTrue(res["unc_ok"], res)
        self.assertTrue(res["fwd_unc_ok"], res)
        self.assertTrue(res["mix_unc_ok"], res)
        self.assertTrue(res["aside_ok"], res)

    def test_install_and_uninstall_startup_in_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # 1. Explicit existing executable sets shortcut IconLocation to <exe>,0.
            cmd_exe = str(pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe")
            inst_exe = _run_ps([
                "-File", str(TRAY_PS1),
                "-InstallStartup", "-Json",
                "-StartupDir", td,
                "-AsideExe", cmd_exe,
            ])
            self.assertEqual(inst_exe.returncode, 0, inst_exe.stderr or inst_exe.stdout)
            exe_data = json.loads(inst_exe.stdout.strip())
            self.assertTrue(exe_data["ok"])
            self.assertEqual(exe_data["icon_exe"], cmd_exe)
            lnk = pathlib.Path(exe_data["shortcut"])
            self.assertTrue(lnk.is_file())
            self.assertEqual(lnk.name, "Close To Tray Helper.lnk")

            verify_cmd = (
                "$w = New-Object -ComObject WScript.Shell; "
                f"$s = $w.CreateShortcut('{lnk}'); "
                "Write-Output ($s.TargetPath + '|' + $s.Arguments + '|' + $s.IconLocation)"
            )
            chk_exe = _run_ps(["-Command", verify_cmd])
            self.assertEqual(chk_exe.returncode, 0, chk_exe.stderr)
            self.assertIn("wscript.exe", chk_exe.stdout.lower())
            self.assertIn("close-to-tray-launch.vbs", chk_exe.stdout.lower())
            self.assertTrue(chk_exe.stdout.strip().lower().endswith(f"|{cmd_exe.lower()},0"), chk_exe.stdout)

            # 2. Overwriting existing owned shortcut in-place with a missing executable clears stale IconLocation.
            missing_exe = str(pathlib.Path(td) / "missing-aside.exe")
            inst_missing = _run_ps([
                "-File", str(TRAY_PS1),
                "-InstallStartup", "-Json",
                "-StartupDir", td,
                "-AsideExe", missing_exe,
            ])
            self.assertEqual(inst_missing.returncode, 0, inst_missing.stderr or inst_missing.stdout)
            miss_data = json.loads(inst_missing.stdout.strip())
            self.assertTrue(miss_data["ok"])
            self.assertEqual(miss_data["icon_exe"], "")
            chk_miss = _run_ps(["-Command", verify_cmd])
            self.assertEqual(chk_miss.returncode, 0, chk_miss.stderr)
            self.assertTrue(chk_miss.stdout.strip().endswith("|,0"), chk_miss.stdout)

            # 3. Default lookup uses detected Aside.exe when installed, or empty fallback when absent.
            inst = _run_ps([
                "-File", str(TRAY_PS1),
                "-InstallStartup", "-Json",
                "-StartupDir", td,
            ])
            self.assertEqual(inst.returncode, 0, inst.stderr or inst.stdout)
            inst_data = json.loads(inst.stdout.strip())
            self.assertTrue(inst_data["ok"])
            self.assertEqual(inst_data["icon_exe"], inst_data["aside_exe"])

            chk = _run_ps(["-Command", verify_cmd])
            self.assertEqual(chk.returncode, 0, chk.stderr)
            self.assertIn("wscript.exe", chk.stdout.lower())
            self.assertIn("close-to-tray-launch.vbs", chk.stdout.lower())
            expected_icon = f"|{inst_data['icon_exe'].lower()},0" if inst_data["icon_exe"] else "|,0"
            self.assertTrue(chk.stdout.strip().lower().endswith(expected_icon), chk.stdout)

            # 4. Forward-slash UNC path is rejected without writing a network IconLocation.
            inst_unc = _run_ps([
                "-File", str(TRAY_PS1),
                "-InstallStartup", "-Json",
                "-StartupDir", td,
                "-AsideExe", "//invalid-host/share/Aside.exe",
            ])
            self.assertEqual(inst_unc.returncode, 0, inst_unc.stderr or inst_unc.stdout)
            unc_data = json.loads(inst_unc.stdout.strip())
            self.assertTrue(unc_data["ok"])
            self.assertEqual(unc_data["icon_exe"], "")
            chk_unc = _run_ps(["-Command", verify_cmd])
            self.assertEqual(chk_unc.returncode, 0, chk_unc.stderr)
            self.assertTrue(chk_unc.stdout.strip().endswith("|,0"), chk_unc.stdout)

            # Another installation cannot overwrite or remove this shortcut.
            other = pathlib.Path(td) / "other copy"
            other.mkdir()
            script = other / TRAY_PS1.name
            script.write_bytes(TRAY_PS1.read_bytes())
            (other / "close-to-tray-launch.vbs").write_text("' fixture", encoding="ascii")
            original = lnk.read_bytes()
            refused = _run_ps(["-File", str(script), "-InstallStartup", "-Json", "-StartupDir", td])
            self.assertNotEqual(refused.returncode, 0)
            preserved = _run_ps(["-File", str(script), "-UninstallStartup", "-Json", "-StartupDir", td])
            self.assertEqual(preserved.returncode, 0, preserved.stderr)
            self.assertFalse(json.loads(preserved.stdout)["removed"])
            self.assertEqual(lnk.read_bytes(), original)

            uninst = _run_ps([
                "-File", str(TRAY_PS1),
                "-UninstallStartup", "-Json",
                "-StartupDir", td,
            ])
            self.assertEqual(uninst.returncode, 0, uninst.stderr or uninst.stdout)
            uninst_data = json.loads(uninst.stdout.strip())
            self.assertTrue(uninst_data["ok"])
            self.assertTrue(uninst_data["removed"])
            self.assertFalse(lnk.exists())


if __name__ == "__main__":
    unittest.main()
