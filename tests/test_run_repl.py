"""Offline tests for .agents/skills/aside-repl/scripts/run_repl.py.

Small stand-ins replace the Aside CLI. They talk to the test over a loopback
socket, so the tests wait for events instead of guessing how fast a PC starts
processes. A stand-in ends when the test closes its socket.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
RUN_REPL = REPO / ".agents/skills/aside-repl/scripts/run_repl.py"
WINDOWS = sys.platform == "win32"
WAIT = 60  # Seconds before a missing event counts as a failure.

STUB_PRELUDE = """\
import json, os, socket, subprocess, sys, time

def connect(name):
    link = socket.create_connection(("127.0.0.1", int(os.environ["TEST_PORT"])))
    link.sendall(name.encode("ascii") + b"\\n")
    return link

def spawn_child():
    return subprocess.Popen([sys.executable, __file__, "child"], stdout=sys.stdout, stderr=sys.stderr)

"""

# Python itself plays the native program: "python repl <code>" runs the file
# called "repl" in the current folder. No executable has to be created for this.
NATIVE_DRIVER = """\
import importlib.util, sys
spec = importlib.util.spec_from_file_location("run_repl", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.cli_candidates = lambda: iter([sys.executable])
sys.exit(module.main(sys.argv[2:]))
"""

# Makes one job function fail, and first gives a wrongly started CLI time to show up.
BROKEN_JOB_DRIVER = """\
import ctypes, runpy, sys, time
real, broken = ctypes.WinDLL, sys.argv[2]

def refuse(*args):
    time.sleep(2)
    ctypes.set_last_error(5)
    return 0

class Library:
    def __init__(self, *args, **kwargs):
        self.library = real(*args, **kwargs)
    def __getattr__(self, name):
        return refuse if name == broken else getattr(self.library, name)

ctypes.WinDLL = Library
sys.argv = [sys.argv[1]] + sys.argv[3:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


# Ctrl+C goes to every process of a console. The first script lets the runner hear it even if the tests themselves
# were started without; the second one joins the runner's own console and presses the keys there.
HEARS_CTRL_C = """\
import ctypes, runpy, sys
if sys.platform == "win32":
    ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(None, False)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
PRESS_CTRL_C = """\
import ctypes, sys
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.FreeConsole()
if not kernel.AttachConsole(int(sys.argv[1])) or not kernel.SetConsoleCtrlHandler(None, True) \\
        or not kernel.GenerateConsoleCtrlEvent(0, 0):
    sys.exit(f"Windows error {ctypes.get_last_error()}")
"""


def load_runner():
    spec = importlib.util.spec_from_file_location("run_repl_under_test", RUN_REPL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def remove_tree(path):
    # An ended process can hold its working folder for a moment longer.
    deadline = time.monotonic() + WAIT
    while path.exists():
        shutil.rmtree(path, ignore_errors=True)
        if time.monotonic() > deadline:
            raise AssertionError(f"Could not remove {path}")
        time.sleep(0.05)


class Listener:
    """Accepts the connections of stand-in processes and keeps them by name."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.server.settimeout(0.1)
        self.port = self.server.getsockname()[1]
        self.links = {}

    def wait_for(self, name, runner=None, limit=WAIT):
        """Return the named connection, or None if it does not come."""
        deadline = time.monotonic() + limit
        while name not in self.links:
            ended = runner is not None and runner.poll() is not None
            try:
                link, _ = self.server.accept()
            except socket.timeout:
                if ended or time.monotonic() > deadline:
                    return None
                continue
            link.settimeout(WAIT)
            try:
                with link.makefile("rb") as stream:
                    self.links[stream.readline().decode("ascii").strip()] = link
            except OSError:
                link.close()
        return self.links[name]

    def close(self):
        for link in self.links.values():
            link.close()
        self.server.close()


class TestRunRepl(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix="run-repl-test-")))
        self.addCleanup(remove_tree, self.root)
        self.bin_dir = self.root / "bin"
        self.results = self.root / "results"
        self.results.mkdir()

    # Helpers

    def listener(self):
        listener = Listener()
        self.addCleanup(listener.close)
        return listener

    def script(self, text, name="task.js"):
        path = self.root / name
        path.write_bytes(text.encode("utf-8"))
        return path

    def shim(self, folder, windows_text, posix_text=None, name=None):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (name or ("aside.cmd" if WINDOWS else "aside"))
        path.write_text(windows_text if WINDOWS else posix_text, encoding="utf-8")
        path.chmod(0o755)
        return path

    def echo_shim(self, folder, word, name=None):
        return self.shim(folder, f"@echo {word}\n", f"#!/bin/sh\necho {word}\n", name)

    def stub(self, body, folder=None, arguments="%*"):
        folder = folder or self.bin_dir
        folder.mkdir(parents=True, exist_ok=True)
        code = folder / "fake_aside.py"
        code.write_text(STUB_PRELUDE + body, encoding="utf-8")
        self.shim(
            folder,
            f'@echo off\n"%STUB_PYTHON%" "%~dp0fake_aside.py" {arguments}\n',
            f'#!/bin/sh\nexec "{sys.executable}" "{code}" "$@"\n',
        )

    def env(self, *path, port=0):
        env = os.environ.copy()
        # PATH holds nothing else, so an installed Aside CLI can never start.
        env["PATH"] = os.pathsep.join(str(item) for item in (path or [self.bin_dir]))
        env["STUB_PYTHON"] = sys.executable
        env["TEST_PORT"] = str(port)
        env["PYTHONIOENCODING"] = "utf-8"
        for name in ("TEMP", "TMP", "TMPDIR"):
            env[name] = str(self.results)
        if WINDOWS:
            env["PATHEXT"] = ".COM;.EXE;.BAT;.CMD"
            # This setting hides the current-folder problem the runner must handle.
            env.pop("NODEFAULTCURRENTDIRECTORYINEXEPATH", None)
        return env

    def start(self, args, env, cwd=None, command=None, flags=0):
        process = subprocess.Popen(
            [sys.executable, *(command or [RUN_REPL]), *map(str, args)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd or self.root,
            encoding="utf-8", errors="replace", creationflags=flags,
        )

        def stop():
            if process.poll() is None:
                process.kill()
            process.communicate()

        self.addCleanup(stop)
        return process

    def finish(self, process):
        out, err = process.communicate(timeout=2 * WAIT)
        return process.returncode, out, err

    def run_runner(self, args, env, **options):
        return self.finish(self.start(args, env, **options))

    def assert_result(self, finished, code):
        """Check the one JSON document against the files; return it with both contents."""
        returncode, out, err = finished
        self.assertEqual(returncode, code, err)
        data = json.loads(out)
        self.assertEqual(data["exit_code"], code)
        self.assertIs(data["timed_out"], code == 124)
        self.assertEqual(err, f"Output folder: {data['directory']}\n")
        contents = []
        for key in ("stdout", "stderr"):
            path = Path(data[key]["path"])
            self.assertEqual(path, Path(data["directory"]) / f"{key}.txt")
            contents.append(path.read_bytes())
            self.assertEqual(data[key]["bytes"], len(contents[-1]))
            self.assertEqual(data[key]["sha256"], hashlib.sha256(contents[-1]).hexdigest())
        return data, contents[0], contents[1]

    def assert_refused(self, finished, code, *words):
        returncode, out, err = finished
        self.assertEqual(returncode, code, err)
        self.assertEqual(out, "")
        self.assertNotIn("Output folder:", err)
        for word in words:
            self.assertIn(word, err)
        self.assertEqual(list(self.results.iterdir()), [], "a refused call left a folder")

    def assert_ended(self, link, what):
        link.settimeout(30)
        try:
            while link.recv(4096):
                pass
        except socket.timeout:
            self.fail(f"{what} is still running")
        except OSError:
            pass  # A killed process can reset the connection instead of closing it.

    # Results and usage errors

    def test_captures_both_streams_and_reports_the_folder(self):
        self.stub(
            "assert sys.argv[1] == 'repl'\n"
            "print('got ' + sys.argv[2])\n"
            "sys.stderr.write('warn-line\\n')\n"
        )
        data, out, err = self.assert_result(
            self.run_runner([self.script("let a = 1; a")], self.env()), 0)
        self.assertEqual(out.strip(), b"got let a = 1; a")
        self.assertEqual(err.strip(), b"warn-line")
        self.assertEqual(Path(data["directory"]).parent, self.results)

    def test_unusable_scripts_return_exit_2(self):
        self.stub("")
        for text, word in (("  \r\n\t ", "empty"), ("a\0b", "NUL")):
            with self.subTest(word=word):
                self.assert_refused(self.run_runner([self.script(text)], self.env()), 2, word)
        missing = self.run_runner([self.root / "missing.js"], self.env())
        self.assert_refused(missing, 2, "Cannot read")

    def test_missing_aside_on_path_returns_127(self):
        finished = self.run_runner([self.script("go")], self.env(self.root / "nothing"))
        self.assert_refused(finished, 127, "PATH")

    @unittest.skipUnless(WINDOWS, "Windows command-line limit guard")
    def test_oversize_script_guard_on_windows(self):
        self.stub("")
        finished = self.run_runner([self.script("a" * 30001)], self.env())
        self.assert_refused(finished, 2, "limit")

    def test_out_uses_a_new_or_empty_folder(self):
        self.stub("print('done')\n")
        script = self.script("go")
        empty = self.root / "empty"
        empty.mkdir()
        for given, folder in ((empty, empty), ("new/deep", self.root / "new" / "deep")):
            with self.subTest(given=str(given)):
                data, out, _ = self.assert_result(
                    self.run_runner(["--out", given, script], self.env()), 0)
                self.assertEqual(data["directory"], str(folder))
                self.assertEqual(out.strip(), b"done")
        self.assertEqual(list(self.results.iterdir()), [], "a temporary folder was made as well")

    def test_out_refuses_a_used_folder_or_a_file(self):
        listener = self.listener()
        self.stub("connect('started')\n")
        script = self.script("go")
        used = self.root / "used"
        used.mkdir()
        (used / "notes.txt").write_text("keep", encoding="ascii")
        for target, word in ((used, "not empty"), (used / "notes.txt", "Cannot use")):
            with self.subTest(target=target.name):
                finished = self.run_runner(["--out", target, script], self.env(port=listener.port))
                self.assert_refused(finished, 2, word)
        # An unset variable in the caller must not turn the current folder into the output folder.
        self.assert_refused(self.run_runner(["--out", "", script], self.env(port=listener.port)), 2, "no name")
        self.assertIsNone(listener.wait_for("started", limit=0.5))
        self.assertEqual((used / "notes.txt").read_text(encoding="ascii"), "keep")
        self.assertEqual(len(list(used.iterdir())), 1)

    def test_out_never_overwrites_results_of_a_second_call(self):
        # The other call wrote its file after this one had seen an empty folder.
        module = load_runner()
        self.stub("print('second')\n")
        used = self.root / "used"
        used.mkdir()
        (used / "stdout.txt").write_text("first", encoding="ascii")
        with mock.patch.dict(os.environ, self.env()), \
                mock.patch.object(module.Path, "iterdir", return_value=iter(())), \
                contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as stopped:
            module.main(["--out", str(used), str(self.script("go"))])
        self.assertEqual(stopped.exception.code, 2)
        self.assertEqual((used / "stdout.txt").read_text(encoding="ascii"), "first")

    # Finding the program

    def test_current_folder_and_relative_path_entries_are_not_searched(self):
        planted = self.root / "planted"
        self.echo_shim(planted, "planted")
        self.echo_shim(planted / "sub", "planted")
        self.echo_shim(self.root / "trusted", "trusted")
        entries = ["", ".", "sub", os.path.join(".", "sub"), os.path.join("..", "planted")]
        if WINDOWS:
            drive, rest = os.path.splitdrive(str(planted))
            entries += ['""', drive, drive + "sub", rest]
        script = self.script("go")
        self.assert_refused(self.run_runner([script], self.env(*entries), cwd=planted), 127)
        env = self.env(*entries, self.root / "trusted")
        _, out, _ = self.assert_result(self.run_runner([script], env, cwd=planted), 0)
        self.assertEqual(out.strip(), b"trusted")

    def test_first_path_entry_wins(self):
        self.echo_shim(self.root / "one", "one")
        self.echo_shim(self.root / "two", "two")
        env = self.env(self.root / "two", self.root / "one")
        _, out, _ = self.assert_result(self.run_runner([self.script("go")], env), 0)
        self.assertEqual(out.strip(), b"two")

    @unittest.skipUnless(WINDOWS, "PATHEXT is a Windows setting")
    def test_pathext_decides_within_one_folder(self):
        self.echo_shim(self.bin_dir, "bat", "aside.bat")
        self.echo_shim(self.bin_dir, "cmd", "aside.cmd")
        # npm also writes a shell script without an extension. Windows cannot start it.
        self.echo_shim(self.bin_dir, "none", "aside")
        script = self.script("go")
        for pathext, word in ((".JS;.CMD;.BAT", b"cmd"), (".bat;.cmd", b"bat"), ("", b"bat")):
            with self.subTest(pathext=pathext):
                env = self.env()
                env["PATHEXT"] = pathext
                _, out, _ = self.assert_result(self.run_runner([script], env), 0)
                self.assertEqual(out.strip(), word)

    @unittest.skipUnless(WINDOWS, "Windows path forms")
    def test_quoted_and_forward_slash_entries_give_a_normal_absolute_path(self):
        shim = self.echo_shim(self.bin_dir, "x")
        for entry in (f'"{self.bin_dir}"', self.bin_dir.as_posix() + "/"):
            with self.subTest(entry=entry), mock.patch.dict(os.environ, self.env(entry)):
                self.assertEqual([path.lower() for path in load_runner().cli_candidates()],
                                 [str(shim).lower()])

    @unittest.skipIf(WINDOWS, "Windows has no executable bit")
    def test_program_must_be_executable(self):
        self.echo_shim(self.bin_dir, "x").chmod(0o644)
        self.assert_refused(self.run_runner([self.script("go")], self.env()), 127)

    # Batch files

    @unittest.skipUnless(WINDOWS, "Batch files are a Windows feature")
    def test_batch_file_never_receives_text_that_cmd_would_change_or_run(self):
        module = load_runner()
        for name in ("aside.cmd", "aside.bat"):
            folder = self.root / name[-3:]
            self.echo_shim(folder, "x", name)
            for unsafe in "\n\r\t\x01\x1f\x7f\x85\u2028\"%!^&|<>()":
                with self.subTest(name=name, unsafe=ascii(unsafe)), \
                        mock.patch.dict(os.environ, self.env(folder)), \
                        mock.patch.object(module, "run_cli") as run_cli, \
                        contextlib.redirect_stderr(io.StringIO()) as err, \
                        self.assertRaises(SystemExit) as stopped:
                    module.main(["--out", str(self.root / "unused"), str(self.script(f"a {unsafe} b"))])
                self.assertEqual(stopped.exception.code, 2)
                run_cli.assert_not_called()
                self.assertIn("batch file", err.getvalue())
                self.assertIn("aside.exe", err.getvalue())
        self.assertFalse((self.root / "unused").exists())

    @unittest.skipUnless(WINDOWS, "Batch files are a Windows feature")
    def test_refused_batch_script_runs_nothing(self):
        self.stub("print('started')\n")
        for text in ("go & echo x>injected.txt", "first\nsecond"):
            with self.subTest(text=text):
                finished = self.run_runner([self.script(text)], self.env())
                self.assert_refused(finished, 2, "batch file", str(self.bin_dir), "aside.exe")
        self.assertFalse((self.root / "injected.txt").exists())

    @unittest.skipUnless(WINDOWS, "Batch files are a Windows feature")
    def test_refusal_names_a_native_program_later_on_path(self):
        # Files are only pretended here: tests must not create an .exe.
        module = load_runner()
        first, later = r"C:\shims", r"C:\native"
        existing = {first + r"\aside.cmd", later + r"\aside.exe"}
        script = str(self.script("a(b)"))
        with mock.patch.dict(os.environ, self.env(first, later)), \
                mock.patch.object(module.os.path, "isfile", existing.__contains__), \
                mock.patch.object(module.os, "access", return_value=True), \
                contextlib.redirect_stderr(io.StringIO()) as err, \
                self.assertRaises(SystemExit) as stopped:
            self.assertEqual(list(module.cli_candidates()), [first + r"\aside.cmd", later + r"\aside.exe"])
            module.main([script])
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn(later + r"\aside.exe", err.getvalue())

    @unittest.skipUnless(WINDOWS, "Batch files are a Windows feature")
    def test_exe_and_cmd_in_one_folder_follow_pathext(self):
        module = load_runner()
        existing = {r"C:\both\aside.cmd", r"C:\both\aside.exe"}
        for pathext, winner in ((".EXE;.CMD", "aside.exe"), (".CMD;.EXE", "aside.cmd")):
            with self.subTest(pathext=pathext), \
                    mock.patch.dict(os.environ, dict(self.env(r"C:\both"), PATHEXT=pathext)), \
                    mock.patch.object(module.os.path, "isfile", existing.__contains__), \
                    mock.patch.object(module.os, "access", return_value=True):
                self.assertEqual(next(module.cli_candidates()), "C:\\both\\" + winner)

    @unittest.skipUnless(WINDOWS, "Batch files are a Windows feature")
    def test_batch_file_in_an_awkward_folder_gets_safe_text_unchanged(self):
        for folder, arguments, code in (
            ("R&D,x", "%*", "a=1,b=2;a*b?\\"),
            ("Program Files (x86)", "%*", "let a = 1; a\\"),
            ("it's=a", "%1 %2", "a=1,b=2;a*b?"),
        ):
            with self.subTest(folder=folder):
                self.stub("print(json.dumps(sys.argv[1:]))\n", self.root / folder, arguments)
                # Most editors end a file with a line break. It carries no meaning and must not cause a refusal.
                _, out, err = self.assert_result(
                    self.run_runner([self.script(code + "\r\n")], self.env(self.root / folder)), 0)
                self.assertEqual(json.loads(out), ["repl", code], err)

    @unittest.skipUnless(WINDOWS, "Batch files are a Windows feature")
    def test_percent_in_the_batch_file_path_is_refused(self):
        folder = self.root / "%OS%"
        self.echo_shim(folder, "x")
        finished = self.run_runner([self.script("go")], self.env(folder))
        self.assert_refused(finished, 2, "path contains %")

    @unittest.skipUnless(WINDOWS, "cmd.exe searches the current folder first")
    def test_batch_file_does_not_start_helpers_from_the_current_folder(self):
        self.shim(self.bin_dir, "@helper\n")
        self.echo_shim(self.bin_dir, "trusted", "helper.cmd")
        planted = self.root / "planted"
        self.echo_shim(planted, "planted", "helper.cmd")
        _, out, _ = self.assert_result(
            self.run_runner([self.script("go")], self.env(), cwd=planted), 0)
        self.assertEqual(out.strip(), b"trusted")

    def test_native_program_receives_every_character(self):
        folder = self.root / "work"
        folder.mkdir()
        (folder / "repl").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="ascii")
        code = 'if (a < 1 && b > 2 | !c ^ d) {\n\tlog("%PATH% \\"q\\" \\\\");\n}\n// \ud55c\uae00 \\'
        finished = self.run_runner([self.script(code)], self.env(), cwd=folder,
                                   command=["-c", NATIVE_DRIVER, RUN_REPL])
        _, out, _ = self.assert_result(finished, 0)
        self.assertEqual(json.loads(out), [code])

    @unittest.skipUnless(WINDOWS, "Windows command-line limit")
    def test_quotation_marks_count_twice_for_the_limit(self):
        folder = self.root / "work"
        folder.mkdir()
        (folder / "repl").write_text("import sys\nprint(len(sys.argv[1]))\n", encoding="ascii")

        def run(quotes):
            return self.run_runner([self.script('"' * quotes + "a" * (30000 - quotes))], self.env(), cwd=folder,
                                   command=["-c", NATIVE_DRIVER, RUN_REPL])

        self.assert_refused(run(3000), 2, "limit")
        _, out, _ = self.assert_result(run(2000), 0)
        self.assertEqual(out.strip(), b"30000")

    # Process lifetime

    def test_timeout_enforced_with_exit_124(self):
        # The stand-in never ends by itself, so it does not matter whether it was up in time.
        listener = self.listener()
        self.stub("connect('parent').recv(1)\n")
        finished = self.run_runner(["--timeout", "0.5", self.script("go")], self.env(port=listener.port))
        _, _, err = self.assert_result(finished, 124)
        self.assertIn(b"timed out after 0.5s", err)

    def test_timeout_stops_a_writing_child_before_hashing_both_streams(self):
        self.stub(
            "if sys.argv[1] != 'child':\n"
            "    spawn_child()\n"
            "    connect('parent').recv(1)\n"
            "    sys.exit()\n"
            "link = None\n"
            "while True:\n"
            "    print('tick', flush=True)\n"
            "    print('tick', file=sys.stderr, flush=True)\n"
            "    link = link or connect('child')\n"
            "    link.settimeout(0.02)\n"
            "    try:\n"
            "        link.recv(1)\n"
            "        break\n"
            "    except socket.timeout:\n"
            "        pass\n"
        )
        script = self.script("go")
        for timeout in (4, 15, 60):  # A slow PC gets another, longer try.
            listener = self.listener()
            runner = self.start(["--timeout", timeout, script], self.env(port=listener.port))
            child = listener.wait_for("child", runner, limit=2 * WAIT)
            finished = self.finish(runner)
            if child is not None:
                break
        else:
            self.fail("the child never started")
        data, out, err = self.assert_result(finished, 124)
        self.assertIn(b"tick", out)
        self.assertIn(b"tick", err)
        self.assert_ended(child, "a child of the timed-out call")
        self.assertEqual(Path(data["stdout"]["path"]).read_bytes(), out)
        self.assertEqual(Path(data["stderr"]["path"]).read_bytes(), err)

    def test_timeout_is_scoped_and_other_run_keeps_its_exit_code(self):
        listener = self.listener()
        self.stub(
            "link = connect(sys.argv[2])\n"
            "if link.recv(1):\n"
            "    print('survived')\n"
            "    sys.exit(7)\n"
        )
        env = self.env(port=listener.port)
        survivor = self.start([self.script("survivor", "survivor.js")], env)
        link = listener.wait_for("survivor", survivor)
        self.assertIsNotNone(link, "the first call did not start")
        self.assert_result(self.run_runner(["--timeout", "0.5", self.script("other")], env), 124)
        link.sendall(b"1")
        _, out, _ = self.assert_result(self.finish(survivor), 7)
        self.assertEqual(out.strip(), b"survived")

    def test_ctrl_c_ends_the_call_and_still_reports_the_folder(self):
        # The stand-in does not react to Ctrl+C itself, like a program that is busy.
        listener = self.listener()
        self.stub(
            "import signal\n"
            "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
            "print('first part', flush=True)\n"
            "connect('parent').recv(1)\n"
        )
        runner = self.start([self.script("go")], self.env(port=listener.port), command=["-c", HEARS_CTRL_C, RUN_REPL],
                            flags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
        parent = listener.wait_for("parent", runner)
        self.assertIsNotNone(parent, "the stand-in did not start")
        if WINDOWS:
            pressed = subprocess.run([sys.executable, "-c", PRESS_CTRL_C, str(runner.pid)], capture_output=True, text=True)
            self.assertEqual(pressed.returncode, 0, pressed.stderr)
        else:
            runner.send_signal(signal.SIGINT)
        _, out, err = self.assert_result(self.finish(runner), 130)
        self.assertIn(b"first part", out)
        self.assertIn(b"interrupted", err)
        self.assertNotIn(b"Traceback", err)
        self.assert_ended(parent, "the interrupted call")

    @unittest.skipUnless(WINDOWS, "Windows job lifetime")
    def test_waits_for_successful_child_after_cmd_shim_exits(self):
        listener = self.listener()
        self.stub(
            "if sys.argv[1] != 'child':\n"
            "    link = connect('parent')\n"
            "    spawn_child()\n"
            "    sys.exit()\n"
            "connect('child').recv(1)\n"
            "print('final output')\n"
            "print('final error', file=sys.stderr)\n"
        )
        runner = self.start([self.script("go")], self.env(port=listener.port))
        child = listener.wait_for("child", runner)
        self.assertIsNotNone(child, "the child did not start")
        self.assert_ended(listener.wait_for("parent"), "the parent")
        with self.assertRaises(subprocess.TimeoutExpired, msg="the runner left its child behind"):
            runner.wait(timeout=1.5)
        child.sendall(b"1")
        _, out, err = self.assert_result(self.finish(runner), 0)
        self.assertEqual((out.strip(), err.strip()), (b"final output", b"final error"))

    @unittest.skipUnless(WINDOWS, "Windows job lifetime")
    def test_killing_only_the_runner_ends_the_cli_and_its_child(self):
        listener = self.listener()
        self.stub(
            "if sys.argv[1] == 'child':\n"
            "    connect('child').recv(1)\n"
            "else:\n"
            "    spawn_child()\n"
            "    connect('parent').recv(1)\n"
        )
        runner = self.start([self.script("go")], self.env(port=listener.port))
        links = {name: listener.wait_for(name, runner) for name in ("parent", "child")}
        self.assertNotIn(None, links.values(), "the stand-ins did not start")
        runner.kill()
        _, out, err = self.finish(runner)
        for name, link in links.items():
            self.assert_ended(link, f"the {name}")
        # The folder was announced before the start, so it is known without the JSON.
        self.assertEqual(out, "")
        self.assertRegex(err, r"\AOutput folder: .+\n\Z")
        self.assertTrue(Path(err[len("Output folder: "):].rstrip("\n"), "stdout.txt").is_file())

    @unittest.skipUnless(WINDOWS, "Windows job lifetime")
    def test_command_is_not_sent_unless_the_job_is_ready(self):
        self.stub("connect('started')\n")
        script = self.script("go")
        for function in ("SetInformationJobObject", "AssignProcessToJobObject"):
            with self.subTest(function=function):
                listener = self.listener()
                finished = self.run_runner(
                    [script], self.env(port=listener.port),
                    command=["-c", BROKEN_JOB_DRIVER, RUN_REPL, function])
                _, _, err = self.assert_result(finished, 1)
                self.assertIn(b"Cannot launch Aside CLI", err)
                self.assertIsNone(listener.wait_for("started", limit=0.5))


if __name__ == "__main__":
    unittest.main()
