"""Exercise the Windows bundle installer and uninstaller in disposable directories."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
SKILL_SOURCE = Path(".agents/skills/aside-repl")
APP_FILES = ("close-to-tray.ps1", "close-to-tray-launch.vbs", "uninstall.ps1", "uninstall.cmd", "LICENSE")
SKILL_FILES = ("SKILL.md", "scripts/run_repl.py", "examples/readme-title.js")


def _live_helper_running() -> bool:
    """A Close to Tray Helper runs in this session (its listener window or its session-wide mutex exists).

    The installer and uninstaller stop a running helper through that mutex and window, which a temporary profile
    does not isolate, so tests that run them must not run next to a live helper."""
    if sys.platform != "win32":
        return False
    import ctypes
    if ctypes.windll.user32.FindWindowW(None, "CloseToTrayHelperIpcListener"):
        return True
    handle = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, "Local\\Close-To-Tray-Helper")
    if handle:
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    return False


LIVE_HELPER = _live_helper_running()


@unittest.skipUnless(sys.platform == "win32", "Windows bundle installer")
class TestBundleInstall(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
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
            timeout=30,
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
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=30,
        )

    def profile_alias(self):
        # TEMP may use a DOS alias while the installed script sees its long path.
        # On volumes without 8.3 names the API returns the original spelling.
        import ctypes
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

    @unittest.skipIf(LIVE_HELPER, "a live Close to Tray Helper runs here; the uninstaller would stop it")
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
        self.install(error_file="Linked path requires manual review")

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

    @unittest.skipIf(LIVE_HELPER, "a live Close to Tray Helper runs here; the uninstaller would stop it")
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

    @unittest.skipIf(LIVE_HELPER, "live helper in this session")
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
        self.assertEqual(shortcut.read_bytes(), link)
        self.assertEqual(prefs.read_bytes(), b"keep preferences")

    @unittest.skipIf(LIVE_HELPER, "live helper in this session")
    def test_unmanaged_directory_never_removes_anything_else(self):
        self.install("-AllHosts")
        shortcut = self.make_shortcut(self.app)
        before, link = self.installed_files(), shortcut.read_bytes()
        wrong = self.profile / "wrong"
        wrong.mkdir()
        self.uninstall("-AppDir", wrong, "-StartupDir", self.startup, "-Force")
        self.assertEqual(self.installed_files(), before)
        self.assertEqual(shortcut.read_bytes(), link)

    @unittest.skipIf(LIVE_HELPER, "live helper in this session")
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

    @unittest.skipIf(LIVE_HELPER, "live helper in this session")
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

    @unittest.skipIf(LIVE_HELPER, "live helper in this session")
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

    @unittest.skipIf(LIVE_HELPER, "live helper in this session")
    def test_non_shortcut_is_preserved_even_with_force(self):
        self.install("-AppOnly")
        shortcut = self.startup / "Close To Tray Helper.lnk"
        shortcut.write_bytes(b"not a shortcut")
        self.uninstall("-Force", "-StartupDir", self.startup)
        self.assertFalse(self.app.exists())
        self.assertEqual(shortcut.read_bytes(), b"not a shortcut")

    def test_only_owned_listener_can_be_signalled_and_timeout_fails_closed(self):
        # An in-process mock instead of the session-wide window, mutex or CIM.
        # Count calls to ensure a foreign or unreadable command never gets Stop.
        result = self.powershell(r"""
            . $env:TEST_SCRIPT
            Add-Type -TypeDefinition @'
using System;
public static class BundleListener {
    public static int Stops;
    public static IntPtr FindWindow(string cls, string title) { return new IntPtr(1); }
    public static uint GetWindowThreadProcessId(IntPtr window, out uint pid) { pid = 22; return 1; }
    public static uint RegisterWindowMessage(string name) { return 42; }
    public static bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam) {
        if (message != 42 || wParam.ToInt32() != 1) return false;
        Stops++;
        return true;
    }
}
'@
            function Get-CimInstance { [pscustomobject]@{ Name='powershell.exe'; CommandLine=$command } }
            function Test-HelperRunning { return $true }
            $prefix = '"powershell.exe" -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File '
            $file = Join-Path $env:TEST_APP 'close-to-tray.ps1'
            foreach ($command in @('', ($prefix + '"C:\other\close-to-tray.ps1"'),
                                   ('powershell.exe -Command echo -File "' + $file + '"'))) {
                try { Stop-BundleHelper $env:TEST_APP 0; throw 'unexpected success' }
                catch { if ($_.Exception.Message -notlike 'Cannot verify*') { throw } }
            }
            if ([BundleListener]::Stops) { throw 'signalled the wrong process' }
            $command = $prefix + '"' + $file + '"'
            try { Stop-BundleHelper $env:TEST_APP 0; throw 'unexpected success' }
            catch { if ($_.Exception.Message -notlike 'Helper did not exit*') { throw } }
            if ([BundleListener]::Stops -ne 1) { throw 'owned process not signalled exactly once' }
            Write-Output 'owned listener verified'
        """, TEST_SCRIPT=str(self.package / "uninstall.ps1"), TEST_APP=str(self.app))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_foreign_skill_blocks_install_before_any_other_host_is_changed(self):
        self.skills[-1].mkdir(parents=True)
        upstream = (self.package / SKILL_SOURCE / "SKILL.md").read_bytes()
        for content in (b"user-owned skill", upstream):
            with self.subTest(identical_to_release=content == upstream):
                (self.skills[-1] / "SKILL.md").write_bytes(content)
                before = self.installed_files()
                self.install("-AllHosts", error_file="SKILL.md")
                self.assertEqual(self.installed_files(), before)

    def test_modified_managed_file_blocks_entire_upgrade(self):
        self.install("-AllHosts")
        (self.skills[-1] / "scripts/run_repl.py").write_bytes(b"local edit")
        (self.package / "LICENSE").write_bytes(b"release update")
        with (self.package / SKILL_SOURCE / "SKILL.md").open("ab") as f:
            f.write(b"\r\nNew release note.\r\n")
        before = self.installed_files()
        self.install("-AllHosts", error_file="run_repl.py")
        self.assertEqual(self.installed_files(), before)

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


if __name__ == "__main__":
    unittest.main()
