"""Verify the release ZIP (deterministic, complete, its links work), the documents' version and a ZIP install round trip."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote
import zipfile

REPO = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPO / "tools/build_release_zip.py"
sys.path.insert(0, str(REPO / "tools"))
from build_release_zip import helper_version  # noqa: E402

VERSION = helper_version()
CONTENT = """
    install.cmd install.ps1 uninstall.cmd uninstall.ps1 close-to-tray.ps1 close-to-tray-launch.vbs
    LICENSE README.md README.en.md README.ko.md SECURITY.md
    .agents/skills/aside-repl/SKILL.md .agents/skills/aside-repl/scripts/run_repl.py
    .agents/skills/aside-repl/examples/readme-title.js
""".split()
INVISIBLE_RE = re.compile(r"[\u00ad\u034f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u3164\uffa0]")
TEXT_SUFFIXES = {".ps1", ".vbs", ".cmd", ".cs", ".py", ".js", ".md", ".yml", ".yaml", ".txt", ".json", ".svg"}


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


class TestReleaseBundle(unittest.TestCase):
    def test_documents_name_the_version_of_the_script(self):
        minor = VERSION.rsplit(".", 1)[0]
        for name in ("README.md", "README.en.md"):
            text = (REPO / name).read_text(encoding="utf-8")
            self.assertEqual(set(re.findall(r"close-to-tray-helper-(\d+\.\d+\.\d+)-windows\.zip", text)), {VERSION}, name)
            self.assertEqual(re.findall(r"gh release verify(?:-asset)? v(\d+\.\d+\.\d+)", text), [VERSION] * 2, name)
            self.assertRegex(text, rf"releases/tag/v{re.escape(VERSION)}\)", f"{name} has no change log entry")
        self.assertIn(f"`v{minor}.x`", (REPO / "SECURITY.md").read_text(encoding="utf-8"))

    def test_build_refuses_another_tag(self):
        with tempfile.TemporaryDirectory() as td:
            done = subprocess.run([sys.executable, str(BUILD_SCRIPT), "--tag", "v0.0.1", "--out", td],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            self.assertEqual(os.listdir(td), [])

    def test_build_for_a_tag_takes_only_what_the_tag_names(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            for name in (*CONTENT, "tools/build_release_zip.py"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / name, repo / name)
            tool = repo / "tools/build_release_zip.py"
            wanted = "RELEASE_PYTHON = (3, 12)"
            text = tool.read_text(encoding="utf-8")
            self.assertEqual(text.count(wanted), 1)

            def python(*version: int) -> None:
                tool.write_text(text.replace(wanted, f"RELEASE_PYTHON = {version}"), encoding="utf-8")

            def git(*command: str) -> None:
                subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                                "-c", "core.autocrlf=false", *command], check=True, capture_output=True)

            def build(out: str, *options: str):
                return subprocess.run([sys.executable, str(tool), "--out", str(Path(td) / out), *options],
                                      capture_output=True, text=True, timeout=30)

            def assert_refused(reason: str) -> None:
                done = build("refused", "--tag", f"v{VERSION}")
                self.assertEqual(done.returncode, 2, done.stdout)
                self.assertIn(reason, done.stderr.replace("\n", " "))
                self.assertFalse((Path(td) / "refused").exists())

            python(*sys.version_info[:2])
            for command in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "t"]):
                git(*command)
            done = build("new tag", "--tag", f"v{VERSION}")
            self.assertEqual(done.returncode, 0, done.stderr)
            git("tag", "-a", "-m", "t", f"v{VERSION}")
            done = build("tagged", "--tag", f"v{VERSION}")
            self.assertEqual(done.returncode, 0, done.stderr)

            tool.write_text(tool.read_text(encoding="utf-8") + "# another list of files\n", encoding="utf-8")
            assert_refused("commit these files first: tools/build_release_zip.py")
            python(*sys.version_info[:2])
            with (repo / "SECURITY.md").open("ab") as file:
                file.write(b"\r\none more line\r\n")
            assert_refused("commit these files first: SECURITY.md")
            git("commit", "-q", "-a", "-m", "later")
            assert_refused("already names another commit")
            python(sys.version_info[0], sys.version_info[1] + 1)
            assert_refused("for a release: another version")
            self.assertEqual(build("trial").returncode, 0)

    def assert_links_lead_somewhere(self, folder: Path) -> None:
        """Every relative link of a document leads to a file, and every link to a heading of a document to that heading."""
        for document in sorted(folder.rglob("*.md")):
            text = document.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)\s]+)\)|(?:src|srcset|href)=\"([^\"]+)\"", text):
                target = "".join(target)
                if re.match(r"[a-z]+:", target):
                    continue
                name, _, heading = target.partition("#")
                other = (document.parent / name).resolve() if name else document
                self.assertTrue(other.exists(), f"{document.name}: {target}")
                if heading:
                    lines = re.findall(r"^#+ (.+)$", other.read_text(encoding="utf-8"), re.M)
                    anchors = {re.sub(r"[^\w\- ]", "", line.lower()).replace(" ", "-") for line in lines}
                    self.assertIn(unquote(heading), anchors, f"{document.name}: {target}")

    def test_links_in_the_documents_lead_somewhere(self):
        self.assert_links_lead_somewhere(REPO)

    def test_repo_text_files_have_no_bom_or_invisible_unicode(self):
        for p in sorted(REPO.rglob("*")):
            if ".git" in p.parts or "__pycache__" in p.parts or "dist" in p.parts or not p.is_file():
                continue
            if p.suffix.lower() not in TEXT_SUFFIXES and p.name not in ("LICENSE", ".gitignore", ".gitattributes"):
                continue
            raw = p.read_bytes()
            rel = p.relative_to(REPO).as_posix()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM in {rel}")
            text = raw.decode("utf-8")
            self.assertEqual(INVISIBLE_RE.findall(text), [], f"Invisible Unicode in {rel}")

    def test_deterministic_slim_release_zip_and_sha256sums(self):
        with tempfile.TemporaryDirectory() as td:
            out1 = Path(td) / "out1"
            out2 = Path(td) / "out2"
            env = os.environ.copy()
            env["SOURCE_DATE_EPOCH"] = "1763732889"
            for out_dir in (out1, out2):
                proc = subprocess.run(
                    [sys.executable, str(BUILD_SCRIPT), "--out", str(out_dir)],
                    capture_output=True, text=True, env=env, timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

            z1 = out1 / f"close-to-tray-helper-{VERSION}-windows.zip"
            z2 = out2 / f"close-to-tray-helper-{VERSION}-windows.zip"
            self.assertEqual(z1.read_bytes(), z2.read_bytes(), "Release ZIP must be byte-deterministic")
            self.assertLess(z1.stat().st_size, 150_000, "Slim release ZIP should exclude docs/visuals bloat")

            digest = hashlib.sha256(z1.read_bytes()).hexdigest()
            sums = (out1 / "SHA256SUMS.txt").read_text(encoding="utf-8").strip()
            self.assertEqual(sums, f"{digest}  {z1.name}")

            with zipfile.ZipFile(z1, "r") as zf:
                self.assertEqual(sorted(zf.namelist()), sorted(f"close-to-tray-helper-{VERSION}/{name}" for name in CONTENT))
                unpacked = Path(td) / "links"
                zf.extractall(unpacked)
                self.assert_links_lead_somewhere(unpacked)

            if sys.platform == "win32":
                if LIVE_HELPER:
                    self.assertNotIn("GITHUB_ACTIONS", os.environ, "a helper is still running, so this part would be skipped")
                    self.skipTest("ZIP checks passed; the install round trip is skipped because a live Close to Tray "
                                  "Helper runs here and the uninstaller would stop it")
                extract_dir = Path(td) / "extracted"
                with zipfile.ZipFile(z1, "r") as zf:
                    zf.extractall(extract_dir)
                pkg = extract_dir / f"close-to-tray-helper-{VERSION}"
                prof = Path(td) / "zip_user"
                prof.mkdir()
                startup = Path(td) / "zip_startup"
                startup.mkdir()
                inst_env = os.environ.copy()
                inst_env.update(
                    CI="1",
                    USERPROFILE=str(prof),
                    LOCALAPPDATA=str(prof / "AppData/Local"),
                )
                inst_env.pop("CODEX_HOME", None)
                inst_env.pop("CLAUDE_CONFIG_DIR", None)
                p_inst = subprocess.run(
                    [inst_env["COMSPEC"], "/d", "/c", "call", str(pkg / "install.cmd"), "-AllHosts"],
                    env=inst_env, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(p_inst.returncode, 0, p_inst.stdout + p_inst.stderr)
                app_dir = prof / "AppData/Local/CloseToTrayHelper/app"
                self.assertTrue((app_dir / "close-to-tray.ps1").is_file())
                self.assertTrue((app_dir / "uninstall.cmd").is_file())
                p_uninst = subprocess.run(
                    [inst_env["COMSPEC"], "/d", "/c", "call", str(app_dir / "uninstall.cmd"), "-StartupDir", str(startup)],
                    cwd=app_dir, env=inst_env, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(p_uninst.returncode, 0, p_uninst.stdout + p_uninst.stderr)
                self.assertFalse(app_dir.exists())


if __name__ == "__main__":
    unittest.main()
