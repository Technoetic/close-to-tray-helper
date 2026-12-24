"""Exercise the Windows bundle installer and uninstaller in disposable directories.

Every test copies the bundle and gives its mutexes, listener window and stop message unique names, and the
helper in the bundle is a stub. The tests therefore never see or signal a real helper in the same session.
"""
import ctypes
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid


REPO = Path(__file__).resolve().parents[1]
SKILL_SOURCE = Path(".agents/skills/aside-repl")
APP_FILES = ("close-to-tray.ps1", "close-to-tray-launch.vbs", "uninstall.ps1", "uninstall.cmd", "LICENSE")
SKILL_FILES = ("SKILL.md", "scripts/run_repl.py", "examples/readme-title.js")


HELPER_MUTEX = "Local\\Close-To-Tray-Helper"
LISTENER_TITLE = "CloseToTrayHelperIpcListener"
STOP_MESSAGE = "CloseToTrayHelper_Command_v1"
INSTALL_MUTEX = "Local\\CloseToTrayHelper.Bundle.Install"
IPC_NAMES = (HELPER_MUTEX, LISTENER_TITLE, STOP_MESSAGE, INSTALL_MUTEX)
LAUNCH = '"%s" -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden ' % os.path.join(
    os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")
CREATE_NO_WINDOW = 0x08000000

# Holds the mutex, owns a real top-level window and ends on the stop message, like the helper. Files in
# CTT_STUB_DIR change its behaviour. It ends by itself after two minutes, whatever a test does.
STUB_HELPER = r"""$ErrorActionPreference = 'Stop'
$dir = $env:CTT_STUB_DIR
function Write-StubLog($Text) { [IO.File]::AppendAllText("$dir\$PID.log", "$Text`n") }
$created = $false
$mutex = New-Object Threading.Mutex($true, 'Local\Close-To-Tray-Helper', [ref]$created)
if (!$created) { exit 3 }
try {
    Write-StubLog "script=$PSCommandPath"
    if (Test-Path "$dir\window-delay-ms") { Start-Sleep -Milliseconds ([int](Get-Content "$dir\window-delay-ms")) }
    Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;
public class StubWindow : NativeWindow {
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern uint RegisterWindowMessage(string name);
    readonly int stop; readonly string dir; readonly string log;
    public StubWindow(string title, string message, string dir, string log) {
        stop = (int)RegisterWindowMessage(message); this.dir = dir; this.log = log;
        CreateHandle(new CreateParams { Caption = title, ExStyle = 0x80 });
    }
    protected override void WndProc(ref Message m) {
        if (m.Msg == stop) {
            File.AppendAllText(log, "message=" + m.WParam.ToInt32() + "\n");
            if (m.WParam.ToInt32() == 1 && !File.Exists(Path.Combine(dir, "ignore-stop"))) Application.ExitThread();
            return;
        }
        base.WndProc(ref m);
    }
}
'@
    $window = New-Object StubWindow('CloseToTrayHelperIpcListener', 'CloseToTrayHelper_Command_v1', $dir, "$dir\$PID.log")
    $timer = New-Object Windows.Forms.Timer
    $timer.Interval = 120000
    $timer.add_Tick({ [Windows.Forms.Application]::ExitThread() })
    $timer.Start()
    Write-StubLog 'ready'
    [Windows.Forms.Application]::Run()
    $window.DestroyHandle()
    if (Test-Path "$dir\on-stop.ps1") { & "$dir\on-stop.ps1" }
    Write-StubLog 'exit'
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
"""


@unittest.skipUnless(sys.platform == "win32", "Windows bundle installer")
class TestBundleInstall(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.remove_root, temp)
        self.addCleanup(self.end_helpers)
        self.children = []
        self.root = Path(temp.name)
        self.package = self.root / "release [bundle]"
        self.profile = self.root / "test user [1]"
        self.profile.mkdir()
        self.local = self.profile / "AppData/Local"
        self.app = self.local / "CloseToTrayHelper/app"
        self.startup = self.root / "startup [1]"
        self.startup.mkdir()
        self.env = os.environ.copy()
        self.env.update(
            CI="1",
            # What a new Windows does with scripts: an entry point has to bring its own permission.
            PSExecutionPolicyPreference="Restricted",
            USERPROFILE=str(self.profile),
            HOME=str(self.profile),
            HOMEDRIVE=self.profile.drive,
            HOMEPATH=str(self.profile)[len(self.profile.drive):],
            APPDATA=str(self.profile / "AppData/Roaming"),
            LOCALAPPDATA=str(self.local),
        )
        for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            self.env.pop(name, None)
        self.skills = [
            self.profile / ".agents/skills/aside-repl",
            self.profile / ".claude/skills/aside-repl",
            self.profile / ".gemini/config/skills/aside-repl",
        ]
        release_files = [Path(name) for name in ("install.cmd", "install.ps1", *APP_FILES)]
        release_files.extend(SKILL_SOURCE / name for name in SKILL_FILES)
        for rel in release_files:
            self.assertTrue((REPO / rel).is_file(), f"Missing release file: {rel}")
            dest = self.package / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dest)
        self.stub = self.root / "stub"
        self.stub.mkdir()
        self.env["CTT_STUB_DIR"] = str(self.stub)
        self.names = {name: f"{name}-{uuid.uuid4().hex}" for name in IPC_NAMES}
        (self.package / "close-to-tray.ps1").write_bytes(STUB_HELPER.replace("\n", "\r\n").encode("ascii"))
        self.rename_ipc("close-to-tray.ps1", HELPER_MUTEX, LISTENER_TITLE, STOP_MESSAGE)
        self.rename_ipc("uninstall.ps1", *IPC_NAMES)
        self.rename_ipc("install.ps1", INSTALL_MUTEX)

    def remove_root(self, temp):
        # A helper that the installer started works in this folder until its process ends, which is a moment
        # after it gives up the mutex. No test holds a handle to that process.
        for _ in range(100):
            try:
                shutil.rmtree(self.root)
                break
            except OSError:
                time.sleep(0.1)
        temp.cleanup()

    def rename_ipc(self, name, *expected):
        path = self.package / name
        data = path.read_bytes()
        for old in IPC_NAMES:
            # A name in an unexpected place would reach the real helper.
            self.assertEqual(data.count(old.encode()), int(old in expected), f"{old} in {name}")
            data = data.replace(old.encode(), self.names[old].encode())
        path.write_bytes(data)

    # -- the stub helper -------------------------------------------------
    def helper_window(self):
        find = ctypes.windll.user32.FindWindowW
        find.argtypes, find.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p], ctypes.c_void_p
        return find(None, self.names[LISTENER_TITLE])

    def helper_pid(self):
        """The process that owns the listener window, or None."""
        window = self.helper_window()
        pid = ctypes.c_ulong(0)
        if window:
            ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(pid))
        return pid.value or None

    def helper_mutex_exists(self):
        kernel = ctypes.windll.kernel32
        kernel.OpenMutexW.restype = ctypes.c_void_p
        handle = kernel.OpenMutexW(0x00100000, False, self.names[HELPER_MUTEX])
        if handle:
            kernel.CloseHandle(ctypes.c_void_p(handle))
        return bool(handle)

    def wait_for(self, condition, what, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"Timed out: {what}")
            time.sleep(0.05)

    def helper_log(self, pid):
        path = self.stub / f"{pid}.log"
        return path.read_text() if path.exists() else ""

    def start_helper(self, script, arguments=None, wait=True):
        """Start a stub the way the launcher does."""
        child = subprocess.Popen(LAUNCH + (arguments or f'-File "{script}"'), env=self.env, cwd=self.root,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=CREATE_NO_WINDOW)
        self.children.append(child)
        self.wait_for(self.helper_window if wait else self.helper_mutex_exists, "stub helper started")
        return child

    def end_helpers(self):
        for name in ("ignore-stop", "on-stop.ps1"):
            (self.stub / name).unlink(missing_ok=True)
        message = ctypes.windll.user32.RegisterWindowMessageW(self.names[STOP_MESSAGE])
        deadline = time.monotonic() + 15
        while self.helper_mutex_exists() and time.monotonic() < deadline:
            window = self.helper_window()
            if window:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(window), message, ctypes.c_void_p(1), None)
            time.sleep(0.1)
        for child in self.children:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        self.assertFalse(self.helper_mutex_exists(), "a stub helper is still running")

    def _run_cmd(self, batch_path: Path, *args, error_file=None, cwd=None) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            [self.env["COMSPEC"], "/d", "/c", "call", str(batch_path), *map(str, args)],
            cwd=cwd or self.root,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=60,
        )
        if error_file is None:
            self.assertEqual(proc.returncode, 0, proc.stdout)
        else:
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertIn(error_file, proc.stdout)
        return proc

    def install(self, *args, error_file=None, cwd=None):
        return self._run_cmd(self.package / "install.cmd", *args, error_file=error_file, cwd=cwd)

    def uninstall(self, *args, batch_path=None, error_file=None, cwd=None):
        return self._run_cmd(batch_path or (self.package / "uninstall.cmd"), *args, error_file=error_file, cwd=cwd)

    def powershell(self, code, **env):
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
             "$ErrorActionPreference='Stop'; " + code],
            cwd=self.root, env=dict(self.env, **env), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=60,
        )

    def profile_alias(self):
        # TEMP may use a DOS alias while the installed script sees its long path.
        # On volumes without 8.3 names the API returns the original spelling.
        short = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(self.profile), short, len(short))
        self.assertTrue(0 < length < len(short))
        return Path(short.value)

    def make_shortcut(self, app):
        shortcut = self.startup / "Close To Tray Helper.lnk"
        result = self.powershell(r"""
            $sc = (New-Object -ComObject WScript.Shell).CreateShortcut($env:TEST_LINK)
            $sc.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe'
            $sc.Arguments = '//B //Nologo "{0}"' -f $env:TEST_LAUNCHER
            $sc.WorkingDirectory = Split-Path -Parent $env:TEST_LAUNCHER
            $sc.Save()
        """, TEST_LINK=str(shortcut), TEST_LAUNCHER=str(app / "close-to-tray-launch.vbs"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(shortcut.is_file())
        return shortcut

    def assert_payloads(self, app, skills):
        for name in APP_FILES:
            self.assertEqual((app / name).read_bytes(), (self.package / name).read_bytes())
        for dest in skills:
            for name in SKILL_FILES:
                with self.subTest(dest=dest, name=name):
                    self.assertEqual(
                        (dest / name).read_bytes(),
                        (self.package / SKILL_SOURCE / name).read_bytes(),
                    )

    def installed_files(self):
        return {
            f.relative_to(self.profile): f.read_bytes()
            for dest in [self.app, *self.skills]
            if dest.exists()
            for f in dest.rglob("*")
            if f.is_file()
        }

    def test_clean_profile_does_not_create_unused_agent_dirs(self):
        proc = self.install()
        self.assert_payloads(self.app, [])
        for agent_dir in (".agents", ".claude", ".gemini"):
            self.assertFalse((self.profile / agent_dir).exists(), agent_dir)
        self.assertIn("-AllHosts", proc.stdout)

    def test_detected_single_agent_installs_only_that_agent(self):
        (self.profile / ".claude").mkdir()
        self.install()
        self.assert_payloads(self.app, [self.skills[1]])
        self.assertFalse((self.profile / ".agents").exists())
        self.assertFalse((self.profile / ".gemini").exists())

    def test_all_hosts_installs_and_updates_managed_files(self):
        self.install("-AllHosts")
        self.assert_payloads(self.app, self.skills)
        extra = self.skills[1] / "my-notes.txt"
        extra.write_bytes(b"keep my file")
        # Model a subsequent release with both runtime and skill updates.
        (self.package / "LICENSE").write_bytes(b"new license\r\n")
        with (self.package / SKILL_SOURCE / "SKILL.md").open("ab") as f:
            f.write(b"\r\nNew release note.\r\n")
        self.install()
        self.install()
        self.assert_payloads(self.app, self.skills)
        self.assertEqual(extra.read_bytes(), b"keep my file")

    def test_app_only_skips_skills_even_when_foreign_skill_exists(self):
        self.skills[1].mkdir(parents=True)
        (self.skills[1] / "SKILL.md").write_bytes(b"user-owned skill")
        self.install("-AppOnly")
        self.assert_payloads(self.app, [])
        self.assertEqual((self.skills[1] / "SKILL.md").read_bytes(), b"user-owned skill")

    def test_custom_agent_homes(self):
        self.env["CODEX_HOME"] = str(self.profile / "custom codex")
        self.env["CLAUDE_CONFIG_DIR"] = str(self.profile / "custom claude")
        (self.profile / ".gemini").mkdir()
        self.install()
        self.assert_payloads(self.app, [
            self.profile / "custom codex/skills/aside-repl",
            self.profile / "custom claude/skills/aside-repl",
            self.skills[2],
        ])
        for default in self.skills[:2]:
            self.assertFalse(default.exists(), default)

    def test_explicit_app_and_skills_directories(self):
        app = self.profile / "my app [2]"
        skills_dir = self.profile / "shared skills [3]"
        self.install("-AppDir", app, "-SkillsDir", skills_dir)
        self.assert_payloads(app, [skills_dir / "aside-repl"])
        for default in [self.app, *self.skills]:
            self.assertFalse(default.exists(), default)

    def test_ancestor_junction_on_dot_claude_succeeds_while_target_junction_blocks(self):
        real_claude = self.root / "dotfiles_claude"
        real_claude.mkdir()
        junc_claude = self.profile / ".claude"
        mk = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc_claude), str(real_claude)], capture_output=True, text=True)
        self.assertEqual(mk.returncode, 0, mk.stderr)
        # Installing into a symlinked/junctioned .claude dotfiles folder should work cleanly.
        self.install()
        self.assert_payloads(self.app, [self.skills[1]])
        # Uninstall through the junctioned .claude folder should also succeed cleanly.
        self.uninstall("-StartupDir", self.startup)
        self.assertFalse(self.app.exists())
        self.assertFalse(self.skills[1].exists())
        self.assertTrue(real_claude.exists())

        # A junction directly at the managed target (aside-repl itself) MUST still be blocked.
        escape_dir = self.root / "escape_target"
        escape_dir.mkdir()
        (junc_claude / "skills").mkdir(parents=True, exist_ok=True)
        mk2 = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.skills[1]), str(escape_dir)], capture_output=True, text=True)
        self.assertEqual(mk2.returncode, 0, mk2.stderr)
        self.assertIn("-AppOnly", self.install(error_file="Linked path requires manual review").stdout)

    def test_v020_manifest_upgrades_cleanly_to_v021(self):
        # Simulate an existing v0.2.0 installation whose app manifest only tracked 3 files.
        self.app.mkdir(parents=True)
        v020_files = ("close-to-tray.ps1", "close-to-tray-launch.vbs", "LICENSE")
        manifest_files = {}
        for name in v020_files:
            dest = self.app / name
            shutil.copyfile(self.package / name, dest)
            manifest_files[name] = [hashlib.sha256(dest.read_bytes()).hexdigest().upper()]
        manifest = {"format": "close-to-tray-helper/app/1", "files": manifest_files}
        (self.app / ".close-to-tray-bundle.json").write_text(json.dumps(manifest), encoding="utf-8")

        self.install("-AppOnly")
        self.assert_payloads(self.app, [])
        self.assertTrue((self.app / "uninstall.cmd").is_file())
        self.assertTrue((self.app / "uninstall.ps1").is_file())

    def test_uninstall_self_deletes_preserves_user_files_and_guards_edits(self):
        self.install("-AllHosts")
        prefs = self.app.parent / "prefs.json"
        prefs.write_text('{"mode":"DeleteTab"}', encoding="utf-8")
        shortcut = self.make_shortcut(self.profile_alias() / self.app.relative_to(self.profile))
        extra = self.skills[1] / "my-notes.txt"
        extra.write_bytes(b"keep my file")

        # Locally edited file blocks uninstall unless -Force is passed.
        (self.skills[0] / "SKILL.md").write_bytes(b"local user tweak")
        self.uninstall("-StartupDir", self.startup, error_file="SKILL.md")
        self.assertTrue(self.app.exists())
        self.assertTrue(shortcut.exists())

        # Running the installed app/uninstall.cmd FROM cwd=self.app (as Explorer double-click does)
        # with -Force cleans everything cleanly while keeping extra user files.
        self.uninstall("-StartupDir", self.startup, "-Force", batch_path=self.app / "uninstall.cmd", cwd=self.app)
        self.assertFalse(self.app.exists())
        self.assertFalse(self.app.parent.exists())
        self.assertFalse(prefs.exists())
        self.assertFalse(shortcut.exists())
        self.assertFalse((self.skills[0] / "SKILL.md").exists())
        self.assertEqual(extra.read_bytes(), b"keep my file")
        self.assertFalse((self.skills[1] / "SKILL.md").exists())
        self.assertFalse((self.skills[2]).exists())

    def settings_files(self):
        # The helper writes .new before it replaces the file, and keeps one that it could not read as .bad.
        return [self.app.parent / f"prefs.json{end}" for end in ("", ".new", ".bad")]

    def test_uninstall_keeps_the_settings_when_asked(self):
        for options, kept in ((["-KeepPrefs"], True), ([], False)):
            self.install("-AppOnly")
            for file in self.settings_files():
                file.write_bytes(file.name.encode())
            self.uninstall("-StartupDir", self.startup, *options)
            self.assertFalse(self.app.exists())
            self.assertEqual([file.read_bytes() for file in self.settings_files() if file.exists()],
                             [b"prefs.json", b"prefs.json.new", b"prefs.json.bad"] if kept else [])
        self.assertFalse(self.app.parent.exists())

    def test_uninstall_finds_an_unreadable_settings_file_that_stands_alone(self):
        self.install("-AppOnly")
        self.settings_files()[2].write_bytes(b"{ broken")
        self.uninstall("-StartupDir", self.startup)
        self.assertFalse(self.app.parent.exists())

    def test_custom_uninstaller_remembers_skills_and_preserves_other_install(self):
        self.install("-AllHosts")
        prefs = self.app.parent / "prefs.json"
        prefs.write_bytes(b"keep preferences")
        shortcut = self.make_shortcut(self.app)
        before, link = self.installed_files(), shortcut.read_bytes()
        app = self.app.parent / "custom [2]"
        skills = self.profile / "other skills"
        alias = self.profile_alias()
        self.install("-AppDir", alias / app.relative_to(self.profile),
                     "-SkillsDir", alias / skills.relative_to(self.profile))
        self.install("-AppDir", app, "-AppOnly")
        self.uninstall("-StartupDir", self.startup, batch_path=app / "uninstall.cmd", cwd=app)
        self.assertFalse(app.exists())
        self.assertFalse((skills / "aside-repl").exists())
        self.assertEqual(self.installed_files(), before)
        self.assertTrue(shortcut.exists())
        self.assertEqual(shortcut.read_bytes(), link)
        self.assertEqual(prefs.read_bytes(), b"keep preferences")

    def test_unmanaged_directory_never_removes_anything_else(self):
        self.install("-AllHosts")
        shortcut = self.make_shortcut(self.app)
        before, link = self.installed_files(), shortcut.read_bytes()
        wrong = self.profile / "wrong"
        wrong.mkdir()
        self.uninstall("-AppDir", wrong, "-StartupDir", self.startup, "-Force")
        self.assertEqual(self.installed_files(), before)
        self.assertEqual(shortcut.read_bytes(), link)

    def test_copied_app_manifest_and_shared_skills_rejected(self):
        self.install("-AllHosts")
        before = self.installed_files()
        other = self.profile / "other"
        self.install("-AppDir", other, "-AllHosts", error_file="different installation")
        self.assertFalse(other.exists())
        shutil.copytree(self.app, other)
        self.uninstall("-StartupDir", self.startup, "-Force", batch_path=other / "uninstall.cmd",
                       error_file="different installation")
        self.assertEqual(self.installed_files(), before)

    def test_force_does_not_authorize_paths_outside_the_payload(self):
        self.install("-AppOnly")
        extra = self.app.parent / "keep.txt"
        extra.write_bytes(b"private")
        manifest = self.app / ".close-to-tray-bundle.json"
        state = json.loads(manifest.read_text(encoding="utf-8"))
        state["files"][r"..\keep.txt"] = [hashlib.sha256(extra.read_bytes()).hexdigest()]
        manifest.write_text(json.dumps(state), encoding="utf-8")
        self.uninstall("-StartupDir", self.startup, "-Force", error_file="Invalid file")
        self.assertEqual(extra.read_bytes(), b"private")
        self.assert_payloads(self.app, [])

    def test_force_revalidates_changes_after_preflight(self):
        self.install("-AppOnly")
        result = self.powershell("""
            . $env:TEST_SCRIPT -Force
            $app = $env:TEST_APP
            $plan = New-UninstallPlan 'app' $app
            [IO.File]::WriteAllText((Join-Path $app 'LICENSE'), 'edited while waiting')
            Invoke-UninstallPlan $plan
        """, TEST_SCRIPT=str(self.package / "uninstall.ps1"),
            TEST_APP=str(self.profile_alias() / self.app.relative_to(self.profile)))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("File changed during uninstallation", result.stdout)
        self.assertEqual((self.app / "LICENSE").read_text(), "edited while waiting")
        self.assertTrue((self.app / "close-to-tray.ps1").exists())

    def test_non_shortcut_is_preserved_even_with_force(self):
        self.install("-AppOnly")
        shortcut = self.startup / "Close To Tray Helper.lnk"
        shortcut.write_bytes(b"not a shortcut")
        self.uninstall("-Force", "-StartupDir", self.startup)
        self.assertFalse(self.app.exists())
        self.assertEqual(shortcut.read_bytes(), b"not a shortcut")

    def test_foreign_skill_in_a_detected_host_is_skipped_and_the_rest_installed(self):
        self.skills[-1].mkdir(parents=True)
        upstream = (self.package / SKILL_SOURCE / "SKILL.md").read_bytes()
        for content in (b"user-owned skill", upstream):
            with self.subTest(identical_to_release=content == upstream):
                (self.skills[-1] / "SKILL.md").write_bytes(content)
                proc = self.install("-AllHosts")
                line = next(line for line in proc.stdout.splitlines() if "Skipped a skill folder" in line)
                self.assertIn(str(self.skills[-1].relative_to(self.profile)), line)
                self.assertIn("not installed by this installer", line)
                self.assert_payloads(self.app, self.skills[:2])
                self.assertEqual([f.name for f in self.skills[-1].rglob("*")], ["SKILL.md"])
                self.assertEqual((self.skills[-1] / "SKILL.md").read_bytes(), content)
                self.assert_recorded(self.skills[:2])

    def test_foreign_skill_in_an_explicit_directory_blocks_before_anything_is_changed(self):
        good, bad = self.profile / "a skills", self.profile / "b skills"
        (bad / "aside-repl").mkdir(parents=True)
        (bad / "aside-repl/SKILL.md").write_bytes(b"user-owned skill")
        before = self.tree()
        proc = self.install("-SkillsDir", f"{good},{bad}", error_file="SKILL.md")
        self.assertIn("-AppOnly", proc.stdout)
        self.assert_tree(before)

    def test_edited_skill_is_skipped_but_stays_recorded(self):
        self.install("-AllHosts")
        edited = self.skills[-1] / "scripts/run_repl.py"
        edited.write_bytes(b"local edit")
        kept = {f: f.read_bytes() for f in self.skills[-1].rglob("*") if f.is_file()}
        self.release_update()
        proc = self.install("-AllHosts")
        self.assertRegex(proc.stdout, r"Skipped a skill folder \(edited locally\): .*run_repl\.py")
        self.assert_payloads(self.app, self.skills[:2])
        self.assertEqual({f: f.read_bytes() for f in self.skills[-1].rglob("*") if f.is_file()}, kept)
        # The uninstaller still knows the folder and protects the edit.
        self.assert_recorded(self.skills)
        self.uninstall("-StartupDir", self.startup, error_file="run_repl.py")

    def test_edited_app_file_blocks_the_entire_upgrade(self):
        self.install("-AllHosts")
        (self.app / "uninstall.cmd").write_bytes(b"local edit")
        self.release_update()
        before = self.tree()
        self.install("-AllHosts", error_file="uninstall.cmd")
        self.assert_tree(before)

    def tree(self):
        """Everything in the profile except what Windows PowerShell itself writes there."""
        tree = {p.relative_to(self.profile).as_posix(): p.read_bytes() if p.is_file() else None
                for p in self.profile.rglob("*")}
        return {name: data for name, data in tree.items()
                if name not in ("AppData", "AppData/Local")
                and not name.startswith(("AppData/Roaming", "AppData/Local/Microsoft"))}

    def assert_tree(self, before):
        after = self.tree()
        changed = [name for name in sorted({*before, *after})
                   if name not in before or name not in after or before[name] != after[name]]
        self.assertEqual(changed, [])

    def release_update(self):
        (self.package / "LICENSE").write_bytes(b"release update")
        for path in (self.package / SKILL_SOURCE / "SKILL.md", self.package / "close-to-tray.ps1"):
            with path.open("ab") as f:
                f.write(b"\r\n# New release.\r\n")

    def assert_recorded(self, skills, app=None):
        state = json.loads(((app or self.app) / ".close-to-tray-bundle.json").read_text(encoding="utf-8"))
        # The installer writes long paths; TEMP may be a DOS alias.
        self.assertEqual(sorted(state["skillTargets"], key=str.lower),
                         sorted((os.path.realpath(s) for s in skills), key=str.lower))

    def test_incomplete_release_installs_no_files(self):
        (self.package / SKILL_SOURCE / "examples/readme-title.js").unlink()
        self.install("-AllHosts", error_file="readme-title.js")
        self.assertEqual(self.installed_files(), {})

    def test_legacy_uninstaller_in_mixed_package_never_executes(self):
        # Old uninstallers have no library mode. They must reject the new
        # argument during binding, before any uninstallation work starts.
        (self.package / "uninstall.ps1").write_text("""
            [CmdletBinding()]
            param($AppDir, $SkillsDir, [switch] $AppOnly, [switch] $SkipSkills)
            [IO.File]::WriteAllText((Join-Path $env:USERPROFILE 'ran.txt'), 'unexpected')
        """, encoding="ascii")
        # The localized parameter name can wrap across console lines.
        self.install("-AppOnly", error_file="NamedParameterNotFound")
        self.assertFalse((self.profile / "ran.txt").exists())
        self.assertEqual(self.installed_files(), {})

    # -- a running helper ------------------------------------------------
    def test_restart_replaces_a_running_helper(self):
        self.install("-AppOnly")
        old = self.start_helper(self.app / "close-to-tray.ps1")
        self.release_update()
        proc = self.install("-AppOnly", "-Restart")
        self.assertIn("Stopped running Close to Tray Helper.", proc.stdout)
        self.assertIn("Restarted Close to Tray Helper with the updated files.", proc.stdout)
        self.assertEqual(old.wait(timeout=5), 0)
        self.assertEqual(self.helper_log(old.pid).splitlines()[-2:], ["message=1", "exit"])
        new = self.helper_pid()
        self.assertTrue(new)
        self.assertNotEqual(new, old.pid)
        self.assertIn(str(self.app.relative_to(self.profile)), self.helper_log(new))
        self.assert_payloads(self.app, [])

    def test_restart_starts_a_helper_when_none_runs(self):
        proc = self.install("-AppOnly", "-Restart")
        self.assertIn("Started Close to Tray Helper.", proc.stdout)
        self.assertNotIn("Restarted", proc.stdout)
        self.assertIn(str(self.app.relative_to(self.profile)), self.helper_log(self.helper_pid()))

    def test_update_without_restart_leaves_the_running_helper_alone(self):
        self.install("-AppOnly")
        child = self.start_helper(self.app / "close-to-tray.ps1")
        self.release_update()
        line = next(line for line in self.install("-AppOnly").stdout.splitlines() if "currently running" in line)
        self.assertIn("install.cmd -Restart", line)
        self.assertEqual(self.helper_pid(), child.pid)
        self.assertNotIn("message=", self.helper_log(child.pid))

    def test_uninstall_stops_its_running_helper(self):
        self.install("-AllHosts")
        child = self.start_helper(self.app / "close-to-tray.ps1")
        proc = self.uninstall("-StartupDir", self.startup, batch_path=self.app / "uninstall.cmd", cwd=self.app)
        self.assertIn("Stopped running Close to Tray Helper.", proc.stdout)
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertFalse(self.app.parent.exists())
        self.assertEqual([s for s in self.skills if s.exists()], [])

    def test_uninstall_goes_on_when_a_program_works_in_the_folder(self):
        for folder in (self.app, self.app.parent):
            with self.subTest(folder=folder.name):
                self.install("-AppOnly")
                prefs = self.app.parent / "prefs.json"
                prefs.write_bytes(b"{}")
                terminal = subprocess.Popen([sys.executable, "-c", "input()"], cwd=folder, stdin=subprocess.PIPE)
                try:
                    proc = self.uninstall("-StartupDir", self.startup)
                    self.assertEqual(list(folder.iterdir()), [])
                finally:
                    terminal.communicate(b"\n")
                note = next(line for line in proc.stdout.splitlines() if "empty folder" in line)
                self.assertTrue(note.endswith(str(folder.relative_to(self.profile))), note)
                self.assertFalse(prefs.exists())
                self.assertIn("Uninstall complete.", proc.stdout)

    def test_helper_from_another_folder_is_left_alone(self):
        other = self.profile / "copy A"
        self.install("-AppDir", other, "-AppOnly")
        self.install("-AppOnly")
        for file in self.settings_files():
            file.write_bytes(b"{}")
        child = self.start_helper(other / "close-to-tray.ps1")
        self.release_update()
        before = self.tree()
        proc = self.install("-AppOnly", "-Restart", error_file="belongs to another folder")
        self.assertIn(r"copy A\close-to-tray.ps1", proc.stdout)
        self.assert_tree(before)

        line = next(line for line in self.install("-AppOnly").stdout.splitlines() if "currently running" in line)
        self.assertIn(r"copy A\close-to-tray.ps1", line)
        self.assertNotIn("-Restart", line)

        proc = self.uninstall("-StartupDir", self.startup)
        line = next(line for line in proc.stdout.splitlines() if "another folder" in line)
        self.assertIn(r"copy A\close-to-tray.ps1", line)
        self.assertFalse(self.app.exists())
        self.assertTrue(all(file.exists() for file in self.settings_files()), "the running copy still uses these")
        self.assertEqual(self.helper_pid(), child.pid)
        self.assertNotIn("message=", self.helper_log(child.pid))

    def test_helper_started_through_a_junction_is_recognized(self):
        self.install("-AppOnly")
        link = self.root / "link"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.app)], capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stderr)
        self.addCleanup(lambda: link.exists() and link.rmdir())
        child = self.start_helper(link / "close-to-tray.ps1")
        self.assertIn("Stopped running", self.uninstall("-StartupDir", self.startup).stdout)
        self.assertEqual(child.wait(timeout=5), 0)
        link.rmdir()

    def test_unverifiable_helper_is_never_signalled(self):
        self.install("-AppOnly")
        script = self.app / "close-to-tray.ps1"
        child = self.start_helper(script, f"-Command \"& '{script}'\"")
        before = self.tree()
        self.uninstall("-StartupDir", self.startup, error_file="Cannot verify the running helper")
        self.install("-AppOnly", "-Restart", error_file="Cannot verify the running helper")
        self.assert_tree(before)
        # Without -Restart there is nothing to signal, so the update goes through.
        self.assertIn("currently running", self.install("-AppOnly").stdout)
        self.assertEqual(self.helper_pid(), child.pid)
        self.assertNotIn("message=", self.helper_log(child.pid))

    def test_helper_that_does_not_exit_times_out_after_one_stop_message(self):
        self.install("-AppOnly")
        (self.stub / "ignore-stop").touch()
        child = self.start_helper(self.app / "close-to-tray.ps1")
        result = self.powershell("""
            . $env:TEST_SCRIPT
            Stop-BundleHelper (Get-RunningHelper $env:TEST_APP) 1
        """, TEST_SCRIPT=str(self.app / "uninstall.ps1"), TEST_APP=str(self.app))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Helper did not exit within 1 s", result.stdout)
        self.assertEqual(self.helper_log(child.pid).count("message=1"), 1)
        self.assertIsNone(child.poll())

    def test_starting_helper_is_waited_for(self):
        self.install("-AppOnly")
        (self.stub / "window-delay-ms").write_text("2000")
        child = self.start_helper(self.app / "close-to-tray.ps1", wait=False)
        self.assertIsNone(self.helper_window())
        self.assertIn("Stopped running", self.uninstall("-StartupDir", self.startup).stdout)
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertFalse(self.app.exists())

    def hold_helper_mutex(self):
        kernel = ctypes.windll.kernel32
        kernel.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel.CreateMutexW(None, False, self.names[HELPER_MUTEX])
        self.assertTrue(handle)
        done = threading.Lock()

        def release():
            if done.acquire(blocking=False):
                kernel.CloseHandle(ctypes.c_void_p(handle))
        self.addCleanup(release)
        return release

    def test_ending_helper_without_a_window_counts_as_stopped(self):
        self.install("-AppOnly")
        release = self.hold_helper_mutex()
        timer = threading.Timer(3, release)
        timer.start()
        self.addCleanup(timer.join)
        proc = self.uninstall("-StartupDir", self.startup)
        self.assertNotIn("Stopped running", proc.stdout)
        self.assertFalse(self.app.exists())

    def test_mutex_without_a_window_is_refused_after_the_wait(self):
        self.install("-AppOnly")
        release = self.hold_helper_mutex()
        before = self.tree()
        self.uninstall("-StartupDir", self.startup, error_file="Cannot verify the running helper window")
        release()
        self.assert_tree(before)

    # -- guards against changes while the installer waits -------------------
    def write_on_stop(self, path, content):
        (self.stub / "on-stop.ps1").write_text(f"[IO.File]::WriteAllText('{path}', '{content}')", encoding="ascii")

    def test_file_changed_while_waiting_for_the_helper_is_not_overwritten(self):
        self.install("-AppOnly")
        self.start_helper(self.app / "close-to-tray.ps1")
        self.release_update()
        self.write_on_stop(self.app / "LICENSE", "edited while waiting")
        before = self.tree()
        self.install("-AppOnly", "-Restart", error_file="File changed during installation")
        before[(self.app / "LICENSE").relative_to(self.profile).as_posix()] = b"edited while waiting"
        self.assert_tree(before)

    def test_file_changed_after_the_last_check_is_not_overwritten(self):
        target = self.profile / "target.txt"
        target.write_bytes(b"edited meanwhile")
        result = self.powershell("""
            . $env:TEST_LIBRARY
            $ast = [Management.Automation.Language.Parser]::ParseFile($env:TEST_SCRIPT, [ref]$null, [ref]$null)
            foreach ($f in $ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
                . ([scriptblock]::Create($f.Extent.Text))
            }
            foreach ($before in $null, ('0' * 64)) {
                try { Publish-File $env:TEST_TARGET $before $null $null 'new text' $env:USERPROFILE; 'PUBLISHED' }
                catch { $_.Exception.Message }
            }
        """, TEST_LIBRARY=str(self.package / "uninstall.ps1"), TEST_SCRIPT=str(self.package / "install.ps1"),
            TEST_TARGET=str(target))
        self.assertEqual(result.stdout.count("File changed during installation"), 2, result.stdout)
        self.assertNotIn("PUBLISHED", result.stdout)
        self.assertEqual(self.tree(), {"target.txt": b"edited meanwhile"})

    def test_release_file_changed_after_planning_is_not_installed(self):
        self.install("-AppOnly")
        self.start_helper(self.app / "close-to-tray.ps1")
        installed = (self.app / "LICENSE").read_bytes()
        self.release_update()
        self.write_on_stop(self.package / "LICENSE", "swapped while waiting")
        self.install("-AppOnly", "-Restart", error_file="Source changed")
        self.assertEqual((self.app / "LICENSE").read_bytes(), installed)
        self.assertEqual(list(self.app.glob("*.tmp")), [])
        # The interrupted update can be finished.
        self.install("-AppOnly")
        self.assert_payloads(self.app, [])

    # -- recorded skill folders -----------------------------------------
    def test_update_covers_recorded_skill_folders(self):
        one, two = self.profile / "skills one", self.profile / "skills two"
        self.install("-SkillsDir", f"{one},{two}")
        targets = [one / "aside-repl", two / "aside-repl"]
        self.assert_payloads(self.app, targets)
        self.assert_recorded(targets)
        self.release_update()
        old = (targets[0] / "SKILL.md").read_bytes()
        self.install("-AppOnly")
        self.assertEqual((targets[0] / "SKILL.md").read_bytes(), old)
        self.assert_recorded(targets)
        self.install()
        self.assert_payloads(self.app, targets)
        self.assert_recorded(targets)

    def test_lost_recorded_skill_folders_are_dropped_from_the_record(self):
        dirs = [self.profile / name for name in ("kept", "gone", "no manifest", "taken over")]
        targets = [d / "aside-repl" for d in dirs]
        self.install("-SkillsDir", ",".join(map(str, dirs)))
        shutil.rmtree(dirs[1])
        (targets[2] / ".close-to-tray-bundle.json").unlink()
        manifest = targets[3] / ".close-to-tray-bundle.json"
        state = json.loads(manifest.read_text(encoding="utf-8"))
        manifest.write_text(json.dumps(dict(state, appDir="C:\\another app")), encoding="utf-8")
        self.release_update()
        untouched = {f: f.read_bytes() for t in targets[2:] for f in t.rglob("*") if f.is_file()}
        proc = self.install()
        notes = [line for line in proc.stdout.splitlines() if "No longer updating" in line]
        self.assertEqual(len(notes), 3, proc.stdout)
        for name in ("gone", "no manifest", "taken over"):
            self.assertTrue(any(f"\\{name}\\aside-repl" in line for line in notes), proc.stdout)
        self.assertFalse(dirs[1].exists())
        self.assertEqual({f: f.read_bytes() for f in untouched}, untouched)
        self.assert_payloads(self.app, targets[:1])
        self.assert_recorded(targets[:1])

    # One custom folder stays healthy, the other is changed after it was recorded.
    def install_two_recorded_skills(self):
        dirs = [self.profile / "healthy skills", self.profile / "changed skills"]
        self.install("-SkillsDir", ",".join(map(str, dirs)))
        self.release_update()
        return [d / "aside-repl" for d in dirs]

    def update_with_changed_recorded_skill(self, healthy, changed, note, recorded):
        """A plain update names no folder, so a changed one must never stop it."""
        proc = self.install()
        notes = [line for line in proc.stdout.splitlines() if "recorded skill folder" in line]
        self.assertEqual(len(notes), 1, proc.stdout)
        self.assertIn(note, notes[0])
        self.assertIn(str(changed.relative_to(self.profile)), notes[0])
        self.assert_payloads(self.app, [healthy])
        self.assert_recorded(recorded)

    def test_recorded_skill_folder_that_became_a_junction_is_dropped(self):
        healthy, changed = self.install_two_recorded_skills()
        clone = self.root / "clone"
        changed.rename(clone)
        before = {f: f.read_bytes() for f in clone.rglob("*") if f.is_file()}
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(changed), str(clone)], capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stderr)
        self.addCleanup(changed.rmdir)
        self.update_with_changed_recorded_skill(healthy, changed, "No longer updating", [healthy])
        self.uninstall("-StartupDir", self.startup)
        self.assertFalse(healthy.exists())
        self.assertEqual({f: f.read_bytes() for f in clone.rglob("*") if f.is_file()}, before)

    def test_recorded_skill_folder_that_became_a_file_is_dropped(self):
        healthy, changed = self.install_two_recorded_skills()
        shutil.rmtree(changed)
        changed.write_bytes(b"mine")
        self.update_with_changed_recorded_skill(healthy, changed, "No longer updating", [healthy])
        self.assertEqual(changed.read_bytes(), b"mine")

    def test_recorded_skill_folder_with_a_folder_as_manifest_is_dropped(self):
        healthy, changed = self.install_two_recorded_skills()
        (changed / ".close-to-tray-bundle.json").unlink()
        (changed / ".close-to-tray-bundle.json").mkdir()
        self.update_with_changed_recorded_skill(healthy, changed, "No longer updating", [healthy])

    def test_recorded_skill_folder_with_a_read_only_file_stays_recorded(self):
        healthy, changed = self.install_two_recorded_skills()
        skill = changed / "SKILL.md"
        before = skill.read_bytes()
        skill.chmod(0o444)
        self.addCleanup(lambda: skill.exists() and skill.chmod(0o666))
        self.update_with_changed_recorded_skill(healthy, changed, "Read-only file", [healthy, changed])
        self.assertEqual(skill.read_bytes(), before)
        skill.chmod(0o666)
        self.install()
        self.assert_payloads(self.app, [healthy, changed])

    def test_recorded_skill_folder_with_an_unreadable_manifest_stays_recorded(self):
        healthy, changed = self.install_two_recorded_skills()
        manifest = changed / ".close-to-tray-bundle.json"
        before = (changed / "SKILL.md").read_bytes()

        def icacls(*args):
            result = subprocess.run(["icacls", str(manifest), *args], capture_output=True, text=True, errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        icacls("/deny", "*S-1-1-0:(RD)")
        try:
            with self.assertRaises(PermissionError):
                manifest.read_bytes()
            self.update_with_changed_recorded_skill(healthy, changed, "Skipped", [healthy, changed])
        finally:
            icacls("/remove:d", "*S-1-1-0")
        self.assertEqual((changed / "SKILL.md").read_bytes(), before)
        self.install()
        self.assert_payloads(self.app, [healthy, changed])

    def test_incomplete_release_is_not_blamed_on_a_recorded_skill_folder(self):
        self.install_two_recorded_skills()
        (self.package / SKILL_SOURCE / "examples/readme-title.js").unlink()
        before = self.tree()
        self.install(error_file="Missing bundle file")
        self.assert_tree(before)

    def record_skill_on_a_missing_drive(self):
        used = ctypes.windll.kernel32.GetLogicalDrives()
        letter = next(chr(65 + i) for i in range(25, 2, -1) if not used >> i & 1)
        lost = f"{letter}:\\skills\\aside-repl"
        manifest = self.app / ".close-to-tray-bundle.json"
        state = json.loads(manifest.read_text(encoding="utf-8"))
        state["skillTargets"].append(lost)
        manifest.write_text(json.dumps(state), encoding="utf-8")
        return lost

    def test_update_drops_a_recorded_skill_folder_on_a_missing_drive(self):
        custom = self.profile / "custom"
        self.install("-SkillsDir", custom)
        lost = self.record_skill_on_a_missing_drive()
        self.release_update()
        old = (custom / "aside-repl/SKILL.md").read_bytes()
        self.install("-AppOnly")
        self.assert_payloads(self.app, [])
        self.assertEqual((custom / "aside-repl/SKILL.md").read_bytes(), old)
        self.assert_recorded([custom / "aside-repl", lost])

        proc = self.install()
        note = next(line for line in proc.stdout.splitlines() if "No longer updating" in line)
        self.assertIn(lost, note)
        self.assert_payloads(self.app, [custom / "aside-repl"])
        self.assert_recorded([custom / "aside-repl"])

    def test_uninstall_with_a_recorded_skill_folder_on_a_missing_drive(self):
        custom = self.profile / "custom"
        for option in ("-AppOnly", None):
            with self.subTest(option=option):
                self.install("-SkillsDir", custom)
                lost = self.record_skill_on_a_missing_drive()
                proc = self.uninstall("-StartupDir", self.startup, *([option] if option else []))
                self.assertFalse(self.app.exists())
                self.assertEqual((custom / "aside-repl").exists(), bool(option))
                self.assertEqual(lost in proc.stdout, not option)

    def test_skill_of_an_old_version_in_another_folder_is_taken_over_first(self):
        # Before v0.4.0 the helper did not record where it had put the skill.
        self.install("-AppOnly")
        target = self.profile / "old skills" / "aside-repl"
        for name in SKILL_FILES:
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.package / SKILL_SOURCE / name, target / name)
        hashes = {str(Path(name)): [hashlib.sha256((target / name).read_bytes()).hexdigest().upper()] for name in SKILL_FILES}
        (target / ".close-to-tray-bundle.json").write_text(
            json.dumps({"format": "close-to-tray-helper/aside-repl/1", "files": hashes}), encoding="utf-8")
        proc = self.uninstall("-StartupDir", self.startup, "-SkillsDir", target.parent, error_file="not registered")
        self.assertIn("install.cmd -SkillsDir", proc.stdout)
        self.assertTrue(self.app.exists())
        self.install("-SkillsDir", target.parent)
        self.uninstall("-StartupDir", self.startup)
        self.assertFalse(target.exists())

    def as_older_version(self, folder, kind):
        """Give a folder the list that versions before v0.4.0 wrote: no owner and no skill folders."""
        manifest = folder / ".close-to-tray-bundle.json"
        files = json.loads(manifest.read_text(encoding="utf-8"))["files"]
        manifest.write_text(json.dumps({"format": f"close-to-tray-helper/{kind}/1", "files": files}), encoding="utf-8")

    def test_app_only_update_of_an_old_version_names_the_skills_it_leaves_behind(self):
        self.install("-AllHosts")
        self.as_older_version(self.app, "app")
        for skill in self.skills[:2]:
            self.as_older_version(skill, "aside-repl")
        shutil.rmtree(self.skills[2])
        notes = [line for line in self.install("-AppOnly").stdout.splitlines() if "without -AppOnly" in line]
        self.assertEqual([[str(skill.relative_to(self.profile)) in note for skill in self.skills] for note in notes],
                         [[True, True, False]])
        # What the note asks for is enough.
        self.assertNotIn("without -AppOnly", self.install().stdout)
        self.assertNotIn("without -AppOnly", self.install("-AppOnly").stdout)
        self.uninstall("-StartupDir", self.startup)
        self.assertEqual([skill for skill in self.skills if skill.exists()], [])

    def test_app_only_update_does_not_name_the_skills_of_another_installation(self):
        self.install("-AllHosts")
        other = self.root / "second copy"
        self.install("-AppDir", other, "-AppOnly")
        self.as_older_version(other, "app")
        self.assertNotIn("without -AppOnly", self.install("-AppDir", other, "-AppOnly").stdout)

    def test_skill_folder_on_a_network_path_is_refused(self):
        share = r"\\invalid-host\share"
        self.env["CLAUDE_CONFIG_DIR"] = share
        for options in (("-SkillsDir", share), ()):
            with self.subTest(options=options):
                said = self.install(*options, error_file="has to be on a drive with a letter").stdout
                self.assertIn("-AppOnly", said)
                self.assertNotIn("damaged", said)
                self.assertFalse(self.app.exists())
        self.install("-AppOnly")

    def test_stray_word_and_backslash_before_a_quote_are_explained(self):
        one, two = self.root / "one", self.root / "two"
        self.install("-SkillsDir", f"{one},", two, error_file=two.name)
        self.install("-AppDir", f'{one}"', error_file="before the closing quote")
        self.install("-AppDir", self.package, error_file="extracted release")
        self.assertEqual([path for path in (one, two, self.app) if path.exists()], [])

    def test_uninstall_accepts_two_skill_folders_in_one_argument(self):
        dirs = [self.profile / name for name in ("a, b", "c", "d")]
        targets = [d / "aside-repl" for d in dirs]
        self.install("-SkillsDir", ",".join(map(str, dirs)))
        self.assert_payloads(self.app, targets)
        self.uninstall("-StartupDir", self.startup, "-SkillsDir", f"{dirs[0]},{dirs[1]}")
        self.assertEqual([t.exists() for t in targets], [False, False, True])

    def test_uninstall_line_with_an_option_from_the_readme(self):
        """After /k, cmd.exe keeps or drops the outer quotation marks, depending on the characters in the path."""
        line = re.search(r'^cmd /k ""%LOCALAPPDATA%.*"$', (REPO / "README.md").read_text(encoding="utf-8"), re.M).group(0)
        self.assertIn(f"\n{line}\n", (REPO / "README.ko.md").read_text(encoding="utf-8"))
        startup = self.root / "startup"
        startup.mkdir()
        for name in ("with a space", "without", "R&D", "Kim(x)"):
            with self.subTest(name):
                local = self.root / name
                self.env["LOCALAPPDATA"] = str(local)
                app, prefs = local / "CloseToTrayHelper/app", local / "CloseToTrayHelper/prefs.json"
                self.install("-AppOnly")
                prefs.write_bytes(b"{}")
                # The Run window of Windows puts the folder in place of the variable. "exit" closes the window at the end.
                done = subprocess.run(f'{line[:-1].replace("%LOCALAPPDATA%", str(local))} -StartupDir {startup}"', input="exit\n",
                                      env=self.env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                      errors="replace", timeout=100, creationflags=CREATE_NO_WINDOW)
                self.assertFalse(app.exists(), done.stdout)
                self.assertEqual(prefs.read_bytes(), b"{}")

    def test_powershell_array_of_skill_folders(self):
        result = self.powershell("& $env:TEST_SCRIPT -SkillsDir $env:TEST_A, $env:TEST_B; exit $LASTEXITCODE",
                                 TEST_SCRIPT=str(self.package / "install.ps1"),
                                 TEST_A=str(self.profile / "a"), TEST_B=str(self.profile / "b"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_payloads(self.app, [self.profile / "a/aside-repl", self.profile / "b/aside-repl"])

    # -- missing manifest -----------------------------------------------
    def backups(self):
        return list(self.app.parent.glob("app-backup-*"))

    def test_missing_manifest_is_reported_and_repaired(self):
        self.install("-AllHosts")
        (self.app / ".close-to-tray-bundle.json").unlink()
        (self.app / "LICENSE").write_bytes(b"edited")
        (self.app / "my notes.txt").write_bytes(b"mine")
        before = self.tree()
        for batch in (self.package / "uninstall.cmd", self.app / "uninstall.cmd"):
            proc = self.uninstall("-StartupDir", self.startup, "-Force", batch_path=batch, error_file="-Repair")
            self.assertIn(str(self.app.relative_to(self.profile)), proc.stdout)
            self.assertNotIn("No managed", proc.stdout)
        self.assertIn("-Repair", self.install(error_file="requires manual review").stdout)
        self.assert_tree(before)

        self.release_update()
        self.assertIn("-SkillsDir", self.install("-Repair").stdout)
        self.assert_payloads(self.app, self.skills)
        self.assertEqual((self.app / "my notes.txt").read_bytes(), b"mine")
        backup, = self.backups()
        self.assertRegex(backup.name, r"^app-backup-\d{8}-\d{6}$")
        self.assertEqual({f.name: f.read_bytes() for f in backup.iterdir()},
                         {n: before[(self.app / n).relative_to(self.profile).as_posix()] for n in APP_FILES})
        self.assertIn(backup.name, self.uninstall("-StartupDir", self.startup).stdout)
        self.assertEqual([f.name for f in self.app.iterdir()], ["my notes.txt"])
        self.assertTrue(backup.exists())

    def test_repair_keeps_an_edited_skill_known_and_the_old_restart_default(self):
        self.install_with_restart_default("$true", "-SkipSkills")
        self.install("-AllHosts")
        (self.app / ".close-to-tray-bundle.json").unlink()
        (self.skills[0] / "SKILL.md").write_bytes(b"local edit")
        self.install_with_restart_default("$false", "-Repair", app_only=False)
        self.assert_recorded(self.skills)
        self.assertEqual((self.skills[0] / "SKILL.md").read_bytes(), b"local edit")
        self.assertEqual(json.loads(self.prefs.read_bytes()), {"autoRestart": True})

    def test_unreadable_manifest_can_be_repaired(self):
        self.install("-AppOnly")
        manifest = self.app / ".close-to-tray-bundle.json"
        manifest.write_bytes(b"{ broken")
        self.assertIn("-Repair", self.install("-AppOnly", error_file="Unrecognized install manifest").stdout)
        self.install("-AppOnly", "-Repair")
        backup, = self.backups()
        self.assertEqual((backup / manifest.name).read_bytes(), b"{ broken")
        self.assert_payloads(self.app, [])

    def test_repair_changes_nothing_special_with_a_valid_manifest(self):
        self.install("-AppOnly")
        (self.app / "LICENSE").write_bytes(b"local edit")
        before = self.tree()
        self.install("-AppOnly", "-Repair", error_file="LICENSE")
        self.assert_tree(before)
        (self.app / "LICENSE").write_bytes((self.package / "LICENSE").read_bytes())
        self.install("-AppOnly", "-Repair")
        self.assertEqual(self.backups(), [])

    def test_failed_repair_puts_the_files_back(self):
        self.install("-AppOnly")
        (self.app / ".close-to-tray-bundle.json").unlink()
        before = self.tree()
        with (self.app / "LICENSE").open("rb"):  # moved last
            self.install("-AppOnly", "-Repair", error_file="LICENSE")
        self.assert_tree(before)

    def test_repair_does_not_follow_links(self):
        real = self.root / "real app"
        real.mkdir()
        (real / "LICENSE").write_bytes(b"someone else's")
        self.app.parent.mkdir(parents=True)
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.app), str(real)], capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stderr)
        self.addCleanup(self.app.rmdir)
        self.assertIn("Put a real folder there", self.install("-AppOnly", "-Repair", error_file="Linked path").stdout)
        self.assertIn("Put a real folder there",
                      self.uninstall("-StartupDir", self.startup, error_file="Linked path").stdout)
        self.assertEqual([f.name for f in real.iterdir()], ["LICENSE"])
        self.assertEqual(self.backups(), [])

    def test_unrelated_license_file_is_not_called_an_installation(self):
        other = self.profile / "other project"
        other.mkdir()
        (other / "LICENSE").write_bytes(b"theirs")
        self.assertIn("No managed", self.uninstall("-AppDir", other, "-StartupDir", self.startup).stdout)

    # -- files left behind or held open -----------------------------------
    def test_leftover_staging_files_are_removed(self):
        self.install("-AllHosts")
        good = f".close-to-tray-{uuid.uuid4().hex}.tmp"
        keep = [f".close-to-tray-{'0' * 31}.tmp", f".close-to-tray-{'A' * 32}.tmp", f"x{good}", f"{good}.bak"]
        folders = [self.app, self.skills[0], self.skills[1] / "scripts"]

        def litter():
            for folder in folders:
                for name in (good, *keep):
                    (folder / name).write_bytes(b"partial")
            (self.app / f".close-to-tray-{'1' * 32}.tmp").mkdir(exist_ok=True)

        for run in (lambda: self.install(), lambda: self.uninstall("-StartupDir", self.startup)):
            litter()
            run()
            for folder in folders:
                self.assertFalse((folder / good).exists(), folder)
                for name in keep:
                    self.assertTrue((folder / name).exists(), folder / name)
            self.assertTrue((self.app / f".close-to-tray-{'1' * 32}.tmp").is_dir())

    def test_uninstall_after_an_interrupted_first_install_leaves_no_folder(self):
        self.install("-AllHosts")
        # Killed while it staged the second skill file.
        for name in SKILL_FILES[1:]:
            (self.skills[1] / name).unlink()
        (self.skills[1] / "examples").rmdir()
        (self.skills[1] / "scripts" / f".close-to-tray-{uuid.uuid4().hex}.tmp").write_bytes(b"partial")
        self.uninstall("-StartupDir", self.startup)
        self.assertFalse(self.skills[1].exists())

    def test_uninstall_removes_a_leftover_staging_file_beside_the_preferences(self):
        self.install("-AppOnly")
        (self.app.parent / f".close-to-tray-{uuid.uuid4().hex}.tmp").write_bytes(b"partial")
        self.uninstall("-StartupDir", self.startup)
        self.assertFalse(self.app.parent.exists())

    def test_failed_update_says_that_the_helper_was_stopped(self):
        self.install("-AppOnly")
        child = self.start_helper(self.app / "close-to-tray.ps1")
        self.release_update()
        with (self.app / "LICENSE").open("rb"):
            proc = self.install("-AppOnly", "-Restart", error_file="Cannot replace")
        self.assertIn("is not running now", proc.stdout)
        self.assertEqual(child.wait(timeout=5), 0)

    def test_failed_install_removes_no_staging_file(self):
        self.install("-AppOnly")
        (self.app / "LICENSE").write_bytes(b"local edit")
        left = self.app / f".close-to-tray-{uuid.uuid4().hex}.tmp"
        left.write_bytes(b"partial")
        self.install("-AppOnly", error_file="LICENSE")
        self.assertTrue(left.exists())

    def test_error_names_a_file_that_is_held_open(self):
        self.install("-AppOnly")
        self.release_update()
        # Python opens files without FILE_SHARE_DELETE, so they can be read but not replaced or deleted.
        with (self.app / "LICENSE").open("rb"):
            self.assertRegex(self.install("-AppOnly", error_file="Cannot replace").stdout,
                             r"Cannot replace [^\r\n]*LICENSE: ")
            self.assertRegex(self.uninstall("-StartupDir", self.startup, error_file="Cannot remove").stdout,
                             r"Cannot remove [^\r\n]*LICENSE: ")
        self.assertEqual(list(self.app.glob("*.tmp")), [])
        self.install("-AppOnly")
        self.assert_payloads(self.app, [])

    def test_error_names_a_file_that_is_locked(self):
        self.install("-AppOnly")
        # The file can be opened, but not read. Windows names no file then.
        with (self.app / "LICENSE").open("rb+") as f:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            for run in (lambda: self.install("-AppOnly", error_file="Cannot read"),
                        lambda: self.uninstall("-StartupDir", self.startup, error_file="Cannot read")):
                self.assertRegex(run().stdout, r"Cannot read [^\r\n]*LICENSE: ")
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        self.assert_payloads(self.app, [])

    def test_errors_that_only_the_user_can_solve_say_what_to_do(self):
        self.app.parent.mkdir(parents=True)
        self.app.write_bytes(b"mine")
        self.assertIn("Rename it", self.install("-AppOnly", error_file="Unexpected file or directory").stdout)
        self.app.unlink()

        self.install("-AppOnly")
        self.release_update()
        read_only = self.app / "LICENSE"
        read_only.chmod(0o444)
        self.addCleanup(lambda: read_only.exists() and read_only.chmod(0o666))
        self.assertIn("Clear the Read-only box", self.install("-AppOnly", error_file="Read-only file").stdout)
        read_only.chmod(0o666)
        with read_only.open("rb"):
            self.assertIn("close the program", self.install("-AppOnly", error_file="Cannot replace").stdout)
        self.install("-AppOnly")

        manifest = self.app / ".close-to-tray-bundle.json"
        good = json.loads(manifest.read_text(encoding="utf-8"))
        for damaged in (None, dict(good, files={}), dict(good, files={"close-to-tray.ps1": "00"}), dict(good, skillTargets="x")):
            manifest.write_text("{ broken" if damaged is None else json.dumps(damaged), encoding="utf-8")
            for batch in (self.package / "uninstall.cmd", self.app / "uninstall.cmd"):
                with self.subTest(damaged=damaged, batch=batch.parent.name):
                    proc = self.uninstall("-StartupDir", self.startup, batch_path=batch, error_file="Uninstallation failed")
                    self.assertRegex(proc.stdout, r'install\.cmd -Repair -AppDir "[^"\r\n]*CloseToTrayHelper\\app"')
            self.assertEqual(self.install("-AppOnly", error_file="Installation failed").stdout.count("-Repair"), 1)

    # -- entry points ---------------------------------------------------
    def poison_module_path(self):
        """Modules that Windows PowerShell finds first and cannot load, like those of PowerShell 7."""
        poison = self.root / "pwsh modules"
        commands = {
            "Microsoft.PowerShell.Management": "Join-Path Test-Path Get-ChildItem Remove-Item Start-Process Set-Location",
            "Microsoft.PowerShell.Utility": "Write-Host ConvertFrom-Json ConvertTo-Json Sort-Object Start-Sleep "
                                            "New-Object Add-Type Add-Member Write-Verbose",
            "CimCmdlets": "Get-CimInstance",
        }
        for name, exported in commands.items():
            (poison / name).mkdir(parents=True)
            (poison / name / f"{name}.psd1").write_text(
                "@{ ModuleVersion='7.0.0.0'; GUID='%s'; PowerShellVersion='3.0'; CompatiblePSEditions=@('Core');"
                " NestedModules='Missing.Core.dll'; CmdletsToExport=@('%s'); FunctionsToExport=@() }"
                % (uuid.uuid4(), "','".join(exported.split())), encoding="ascii")
        # os.environ has upper-case names on Windows. Another spelling would be a second variable: Python 3.9
        # hands both to the child, and Windows takes the first.
        self.env["PSMODULEPATH"] = str(poison)
        check = self.powershell("Join-Path a b")
        self.assertNotEqual(check.returncode, 0, "the poisoned module path must break a plain command")
        return poison

    def test_entry_points_survive_a_foreign_module_path(self):
        self.poison_module_path()
        self.assertIn("Started Close", self.install("-AllHosts", "-Restart").stdout)  # install.cmd, launcher
        self.assert_payloads(self.app, self.skills)
        self.assertIn("Stopped running", self.uninstall("-StartupDir", self.startup).stdout)
        self.assertFalse(self.app.exists())

    def test_scripts_give_the_caller_its_module_path_back(self):
        poison = self.poison_module_path()
        result = self.powershell(r"""
            & "$env:TEST_PACKAGE\install.ps1" -AppOnly
            "code=$LASTEXITCODE path=$env:PSModulePath"
            & "$env:TEST_PACKAGE\uninstall.ps1" -StartupDir $env:TEST_STARTUP
            "code=$LASTEXITCODE path=$env:PSModulePath"
            & "$env:TEST_PACKAGE\install.ps1" -AppDir "$env:USERPROFILE\aside-repl" -SkillsDir $env:USERPROFILE
            "code=$LASTEXITCODE path=$env:PSModulePath"
        """, TEST_PACKAGE=str(self.package), TEST_STARTUP=str(self.startup))
        codes = re.findall(r"code=(\d) path=(\S.*?)[\r\n]", result.stdout.replace(str(poison), "POISON") + "\n")
        self.assertEqual([code for code, _ in codes], ["0", "0", "1"], result.stdout)
        self.assertEqual({path.startswith("POISON") for _, path in codes}, {True}, result.stdout)
        self.assertFalse(self.app.exists())

    def test_launcher_ignores_a_foreign_module_path(self):
        folder = self.root / "launcher [1]"
        folder.mkdir()
        shutil.copyfile(self.package / "close-to-tray-launch.vbs", folder / "close-to-tray-launch.vbs")
        (folder / "close-to-tray.ps1").write_text(
            "param([string] $First, [string] $Second)\n"
            "$text = Join-Path $First $Second\n"
            "[IO.File]::WriteAllText(\"$PSScriptRoot\\part\", \"$text|$([Environment]::GetEnvironmentVariable('PSModulePath'))\")\n"
            "[IO.File]::Move(\"$PSScriptRoot\\part\", \"$PSScriptRoot\\result\")\n", encoding="ascii")
        result = folder / "result"
        self.poison_module_path()
        for value in (self.env["PSMODULEPATH"], None):
            with self.subTest(module_path=value):
                self.env.pop("PSMODULEPATH", None)
                if value:
                    self.env["PSMODULEPATH"] = value
                subprocess.run(["wscript.exe", "//B", "//Nologo", str(folder / "close-to-tray-launch.vbs"), "a b", "c"],
                               env=self.env, cwd=self.root, timeout=30, check=True)
                self.wait_for(result.exists, "launched script wrote its result")
                text, _, modules = result.read_text(encoding="utf-8").partition("|")
                self.assertEqual(text, r"a b\c")
                self.assertNotIn("pwsh modules", modules)
                self.assertIn(r"windowspowershell\v1.0\modules", modules.lower())
                result.unlink()

    def test_install_cmd_alone_asks_to_extract_the_zip(self):
        preview = self.root / "Temp1_release (1).zip"
        preview.mkdir()
        shutil.copyfile(self.package / "install.cmd", preview / "install.cmd")
        outputs = []
        for args, ci in (((), "1"), (("-AppOnly",), None), ((), None)):
            self.env.pop("CI", None)
            if ci:
                self.env["CI"] = ci
            proc = self._run_cmd(preview / "install.cmd", *args, error_file="Extract all files")
            self.assertEqual(proc.returncode, 1)
            outputs.append(proc.stdout.strip())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(len(outputs[0].splitlines()), 1)
        self.assertGreater(len(outputs[2]), len(outputs[0]), "a double-clicked window must pause")
        self.assertEqual(list(self.profile.iterdir()), [])

    # -- the automatic restart default ------------------------------------
    def install_with_restart_default(self, default, *args, extra="", app_only=True):
        text = "$prefs = [ordered]@{\r\n        closeToTray = $true\r\n"
        if default:
            text += f"        autoRestart = {default}\r\n"
        (self.package / "close-to-tray.ps1").write_bytes((text + "}\r\n" + extra).encode("ascii"))
        return self.install(*(["-AppOnly"] if app_only else []), *args)

    @property
    def prefs(self):
        return self.app.parent / "prefs.json"

    def test_update_keeps_automatic_restart_on_for_existing_users(self):
        self.install_with_restart_default("$true")
        self.assertFalse(self.prefs.exists(), "a new installation stores nothing")
        proc = self.install_with_restart_default("$false")
        self.assertTrue(self.prefs.exists(), "the update forgot that automatic restart was on")
        self.assertEqual(json.loads(self.prefs.read_bytes()), {"autoRestart": True})
        self.assertEqual(len(re.findall("automatic restart", proc.stdout)), 1)
        self.prefs.unlink()
        proc = self.install_with_restart_default("$false", extra="# next release")
        self.assertFalse(self.prefs.exists(), "the old default is gone, so nothing is left to keep")
        self.assertNotIn("utomatic restart", proc.stdout)

    def test_missing_old_script_is_no_reason_to_be_silent_about_automatic_restart(self):
        for prefs, told in ((None, True), (b'{"mode":"HideWindow"}', True), (b'{"autoRestart":true}', False)):
            with self.subTest(prefs=prefs):
                self.app.exists() and shutil.rmtree(self.app)
                self.prefs.unlink(missing_ok=True)
                self.assertNotIn("utomatic restart", self.install_with_restart_default("$true").stdout)
                if prefs:
                    self.prefs.write_bytes(prefs)
                (self.app / "close-to-tray.ps1").unlink()
                proc = self.install_with_restart_default("$false")
                self.assertEqual("Automatic restart is off now" in proc.stdout, told, proc.stdout)
                self.assertEqual(self.prefs.read_bytes() if self.prefs.exists() else None, prefs)

    def test_update_from_a_version_without_the_setting_stores_nothing(self):
        self.install_with_restart_default(None)
        self.install_with_restart_default("$false")
        self.assertFalse(self.prefs.exists())

    def test_reinstalling_the_same_version_stores_nothing(self):
        self.install_with_restart_default("$true")
        self.install_with_restart_default("$true")
        self.assertFalse(self.prefs.exists())

    def test_update_changes_only_the_restart_key(self):
        rest = ('"mode":"HideWindow","restartAtGB":4.50,"big":12345678901234567890,"exp":1.5E+3,"none":null,'
                '"space":" ","two words":"a\\"b\\\\c \\u00e9","list":[1,[2,[{"deep":{"er":{"est":[]}}}]]],"empty":{}')
        cases = {
            "{" + rest + "}": None,
            '{"autoRestart":"yes",' + rest + "}": None,
            "{" + rest + ',"autoRestart":null}': None,
            '{"autoRestart":1,' + rest + ',"autoRestart":2}': None,
            '\ufeff{ "autoRestart" : 1 ,\r\n' + rest + "}\r\n": None,
            '{"autoRestart":false,' + rest + "}": "keep",
            '{"autoRestart": true, ' + rest + "}": "keep",
            "{}": None,
        }
        for text, expected in cases.items():
            with self.subTest(prefs=text):
                self.app.exists() and shutil.rmtree(self.app)
                self.app.parent.mkdir(parents=True, exist_ok=True)
                self.prefs.unlink(missing_ok=True)
                self.install_with_restart_default("$true")
                self.prefs.write_bytes(text.encode("utf-8"))
                self.install_with_restart_default("$false")
                data = self.prefs.read_bytes()
                if expected == "keep":
                    self.assertEqual(data, text.encode("utf-8"))
                    continue
                self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
                # parse_float=str also compares how each number is written.
                before = json.loads(text.lstrip("\ufeff"), parse_float=str)
                after = json.loads(data.decode("utf-8"), parse_float=str)
                self.assertIs(after.pop("autoRestart"), True)
                before.pop("autoRestart", None)
                self.assertEqual(after, before)
                self.assertEqual(sorted(p.name for p in self.app.parent.iterdir()), ["app", "prefs.json"])

    def test_update_leaves_unreadable_preferences_alone(self):
        for data in (b"{ broken", b"[1]", b"", b"null", b'"text"'):
            with self.subTest(prefs=data):
                self.app.exists() and shutil.rmtree(self.app)
                self.install_with_restart_default("$true")
                self.prefs.write_bytes(data)
                proc = self.install_with_restart_default("$false")
                self.assertIn("Automatic restart is now off by default", proc.stdout)
                self.assertEqual(self.prefs.read_bytes(), data)

    def test_choice_stored_while_the_helper_stops_is_respected(self):
        with (self.package / "close-to-tray.ps1").open("ab") as f:
            f.write(b"<#\r\n    autoRestart = $true\r\n#>\r\n")
        self.install("-AppOnly")
        self.start_helper(self.app / "close-to-tray.ps1")
        self.release_update()
        self.write_on_stop(self.prefs, '{"autoRestart":false}')
        self.install("-AppOnly", "-Restart")
        self.assertEqual(self.prefs.read_bytes(), b'{"autoRestart":false}')

    def test_nothing_is_replaced_when_the_choice_cannot_be_stored(self):
        self.install_with_restart_default("$true")
        self.prefs.write_bytes(b"{}")
        before = self.tree()
        text = "$prefs = @{\r\n    autoRestart = $false\r\n}\r\n"
        (self.package / "close-to-tray.ps1").write_text(text, encoding="ascii")
        with self.prefs.open("rb"):
            self.install("-AppOnly", error_file="prefs.json")
        self.assert_tree(before)



if __name__ == "__main__":
    unittest.main()
