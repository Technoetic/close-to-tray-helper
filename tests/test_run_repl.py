"""Offline unit tests for .agents/skills/aside-repl/scripts/run_repl.py."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[1]
RUN_REPL = REPO / ".agents/skills/aside-repl/scripts/run_repl.py"


class TestRunRepl(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.created_dirs: list[Path] = []

    def tearDown(self):
        for d in self.created_dirs:
            shutil.rmtree(d, ignore_errors=True)

    def _make_stub(self, py_body: str) -> dict[str, str]:
        stub_py = self.bin_dir / "fake_aside.py"
        stub_py.write_text(py_body, encoding="utf-8")
        if sys.platform == "win32":
            shim = self.bin_dir / "aside.cmd"
            shim.write_text(
                '@echo off\n"%STUB_PYTHON%" "%~dp0fake_aside.py" %*\n',
                encoding="ascii",
            )
        else:
            shim = self.bin_dir / "aside"
            shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{stub_py}" "$@"\n', encoding="utf-8")
            shim.chmod(0o755)
        env = os.environ.copy()
        # No fallback to an installed browser or CLI if the stub cannot start.
        env["PATH"] = str(self.bin_dir)
        env["STUB_PYTHON"] = sys.executable
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
        return env

    def _run(self, args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(RUN_REPL), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=20,
        )

    def test_captures_stdout_stderr_and_sha256(self):
        env = self._make_stub(
            "import json, sys\n"
            "assert sys.argv[1] == 'repl'\n"
            "print(json.dumps({'received_len': len(sys.argv[2])}))\n"
            "sys.stderr.write('warn-line\\n')\n"
        )
        script = self.root / "ok.js"
        script.write_text("console.log('hi');\n", encoding="utf-8")
        proc = self._run([str(script)], env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.strip())
        out_path = Path(data["stdout"]["path"])
        err_path = Path(data["stderr"]["path"])
        self.created_dirs.append(out_path.parent)
        self.assertEqual(data["exit_code"], 0)
        self.assertFalse(data["timed_out"])
        self.assertEqual(data["stdout"]["sha256"], hashlib.sha256(out_path.read_bytes()).hexdigest())
        self.assertEqual(data["stderr"]["sha256"], hashlib.sha256(err_path.read_bytes()).hexdigest())
        self.assertIn("received_len", out_path.read_text(encoding="utf-8"))
        self.assertIn("warn-line", err_path.read_text(encoding="utf-8"))

    def test_empty_and_missing_script_return_exit_2(self):
        empty = self.root / "empty.js"
        empty.write_text("  \r\n\t ", encoding="utf-8")
        p1 = self._run([str(empty)])
        self.assertEqual(p1.returncode, 2)
        self.assertIn("empty", p1.stderr.lower())

        p2 = self._run([str(self.root / "missing.js")])
        self.assertEqual(p2.returncode, 2)
        self.assertIn("cannot read", p2.stderr.lower())

    def test_missing_aside_on_path_returns_127(self):
        script = self.root / "ok.js"
        script.write_text("console.log(1);", encoding="utf-8")
        env = os.environ.copy()
        env["PATH"] = str(self.root / "empty_bin")
        proc = self._run([str(script)], env=env)
        self.assertEqual(proc.returncode, 127)
        self.assertIn("PATH", proc.stderr)

    def test_timeout_enforced_with_exit_124(self):
        env = self._make_stub("import time\ntime.sleep(5)\n")
        script = self.root / "slow.js"
        script.write_text("await new Promise(r => setTimeout(r, 5000));", encoding="utf-8")
        proc = self._run(["--timeout", "0.5", str(script)], env=env)
        self.assertEqual(proc.returncode, 124, proc.stderr)
        data = json.loads(proc.stdout.strip())
        err_path = Path(data["stderr"]["path"])
        self.created_dirs.append(err_path.parent)
        self.assertEqual(data["exit_code"], 124)
        self.assertTrue(data["timed_out"])
        self.assertIn("timed out", err_path.read_text(encoding="utf-8").lower())

    def test_timeout_stops_late_child_writes_before_hashing_both_streams(self):
        marker = self.root / "late.txt"
        delayed = (
            "import pathlib, sys, time\n"
            "print('child ready', flush=True)\n"
            "time.sleep(1.8)\n"
            f"pathlib.Path({str(marker)!r}).write_text('late')\n"
            "print('late stdout', flush=True)\n"
            "print('late stderr', file=sys.stderr, flush=True)\n"
        )
        env = self._make_stub(
            "import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', {delayed!r}], stdout=sys.stdout, stderr=sys.stderr)\n"
            "time.sleep(4)\n"
        )
        script = self.root / "late.js"
        script.write_text("console.log(1);", encoding="utf-8")
        proc = self._run(["--timeout", "1.1", str(script)], env=env)
        self.assertEqual(proc.returncode, 124, proc.stderr)
        data = json.loads(proc.stdout)
        self.created_dirs.append(Path(data["stdout"]["path"]).parent)
        self.assertTrue(data["timed_out"])
        self.assertIn(b"child ready", Path(data["stdout"]["path"]).read_bytes())
        time.sleep(2.1)
        self.assertFalse(marker.exists(), "a timed-out descendant continued running")
        for key in ("stdout", "stderr"):
            record = data[key]
            content = Path(record["path"]).read_bytes()
            self.assertNotIn(b"late ", content)
            self.assertEqual(record["bytes"], len(content))
            self.assertEqual(record["sha256"], hashlib.sha256(content).hexdigest())

    def test_timeout_is_scoped_and_other_run_keeps_its_exit_code(self):
        env = self._make_stub(
            "import sys, time\n"
            "if sys.argv[2] == 'survivor':\n"
            "    time.sleep(1.5)\n"
            "    print('survived')\n"
            "    sys.exit(7)\n"
            "time.sleep(3)\n"
        )
        script = self.root / "survivor.js"
        script.write_text("survivor", encoding="utf-8")
        other = self.root / "other.js"
        other.write_text("other", encoding="utf-8")
        with subprocess.Popen(
            [sys.executable, str(RUN_REPL), str(script)], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as survivor:
            timed = self._run(["--timeout", "0.5", str(other)], env=env)
            out, err = survivor.communicate(timeout=8)
        self.assertEqual(timed.returncode, 124, timed.stderr)
        self.created_dirs.append(Path(json.loads(timed.stdout)["stdout"]["path"]).parent)
        self.assertEqual(survivor.returncode, 7, err)
        data = json.loads(out)
        path = Path(data["stdout"]["path"])
        self.created_dirs.append(path.parent)
        self.assertFalse(data["timed_out"])
        self.assertEqual(data["exit_code"], 7)
        self.assertEqual(path.read_bytes().strip(), b"survived")
        self.assertEqual(data["stdout"]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())

    @unittest.skipUnless(sys.platform == "win32", "Windows job lifetime")
    def test_waits_for_successful_child_after_cmd_shim_exits(self):
        delayed = (
            "import sys, time\n"
            "time.sleep(0.4)\n"
            "print('final output')\n"
            "print('final error', file=sys.stderr)\n"
        )
        env = self._make_stub(
            "import subprocess, sys\n"
            f"subprocess.Popen([sys.executable, '-c', {delayed!r}], stdout=sys.stdout, stderr=sys.stderr)\n"
        )
        script = self.root / "late-success.js"
        script.write_text("console.log(1);", encoding="utf-8")
        proc = self._run([str(script)], env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.created_dirs.append(Path(data["stdout"]["path"]).parent)
        for key, line in (("stdout", b"final output"), ("stderr", b"final error")):
            record = data[key]
            content = Path(record["path"]).read_bytes()
            self.assertIn(line, content)
            self.assertEqual(record["bytes"], len(content))
            self.assertEqual(record["sha256"], hashlib.sha256(content).hexdigest())

    @unittest.skipUnless(sys.platform == "win32", "Windows command-line limit guard")
    def test_oversize_script_guard_on_windows(self):
        big = self.root / "big.js"
        big.write_text("//" + ("a" * 31000), encoding="utf-8")
        proc = self._run([str(big)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("limit", proc.stderr.lower())


if __name__ == "__main__":
    unittest.main()
