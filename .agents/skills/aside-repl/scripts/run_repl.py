"""Pass a UTF-8 JavaScript file to Aside REPL and capture both output streams."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

DEFAULT_TIMEOUT_SECONDS = 120
WINDOWS_MAX_CODE_CHARS = 30000
# What CreateProcess takes. It counts UTF-16 units, and every " needs a backslash.
WINDOWS_MAX_COMMAND_UNITS = 32766
# The file types CreateProcess can start, in the default PATHEXT order.
WINDOWS_PROGRAM_TYPES = (".com", ".exe", ".bat", ".cmd")
# cmd.exe drops everything after a line break and can act on the other characters.
BATCH_UNSAFE = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028\u2029"%!^&|<>()]')


def cli_candidates():
    """Yield every Aside CLI on PATH in search order, never from the current directory.

    shutil.which() also searches the current directory on Windows, and relative
    PATH entries depend on it everywhere.
    """
    windows = sys.platform == "win32"
    names = ["aside"]
    if windows:
        listed = [item.strip().lower() for item in os.environ.get("PATHEXT", "").split(";")]
        types = [item for item in listed if item in WINDOWS_PROGRAM_TYPES]
        names = ["aside" + item for item in types or WINDOWS_PROGRAM_TYPES]
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if windows:
            entry = entry.strip().strip('"')
            # Both a drive (or share) and a root: "C:bin" and "\bin" are relative.
            drive, rest = os.path.splitdrive(entry)
            absolute = drive.startswith(("\\\\", "//")) or (drive and rest[:1] in ("\\", "/"))
        else:
            absolute = entry.startswith("/")
        if not absolute:
            continue
        for name in names:
            path = os.path.join(entry, name)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                yield os.path.normpath(path) if windows else path


def is_batch(path):
    return path.lower().endswith((".cmd", ".bat"))


def batch_problem(executable, code, others):
    """Explain why this batch file must not receive the script, or return None."""
    if "%" in executable:
        found = "its own path contains %"
    else:
        match = BATCH_UNSAFE.search(code)
        if match is None:
            return None
        found = f"the script contains {ascii(match.group())}"
    message = (
        f"Nothing was started: the Aside CLI on PATH is a batch file ({executable}) and {found}. "
        "Batch files lose everything after a line break, and cmd.exe can run or change text around "
        "\" % ! ^ & | < > ( ). The native aside.exe accepts such scripts; put its folder first on PATH.\n"
    )
    native = next((path for path in others if not is_batch(path)), None)
    if native:
        message += f"A native program was found later in the search order: {native}\n"
    return message


# The launcher blocks until its parent has assigned it to a private Windows job.
# Starting the CLI first and assigning it afterwards races short-lived .cmd shims.
# JSON goes over stdin, so the extra process does not expand the command line.
_LAUNCHER = """
import json, signal, subprocess, sys
signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C reaches the parent, too, and that ends the whole job.
payload = sys.stdin.buffer.read()
if not payload:
    sys.exit(1)
try:
    sys.exit(subprocess.call(json.loads(payload), stdin=subprocess.DEVNULL))
except OSError as error:
    print(f"Cannot launch Aside CLI: {error}", file=sys.stderr)
    sys.exit(1)
"""


def _windows_run(command, out, err, timeout):
    import ctypes
    from ctypes import wintypes

    class Accounting(ctypes.Structure):
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION, including the four time fields.
        _fields_ = [
            ("times", ctypes.c_longlong * 4),
            ("faults", wintypes.DWORD),
            ("total", wintypes.DWORD),
            ("active", wintypes.DWORD),
            ("terminated", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION with its nested structures flattened.
        _fields_ = [
            ("process_time", ctypes.c_longlong),
            ("job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD),
            ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t),
            ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority_class", wintypes.DWORD),
            ("scheduling_class", wintypes.DWORD),
            ("io_counters", ctypes.c_ulonglong * 6),
            ("memory", ctypes.c_size_t * 4),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def api(name, result, *args):
        function = getattr(kernel, name)
        function.restype = result
        function.argtypes = args
        return function

    handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    create = api("CreateJobObjectW", handle, ctypes.c_void_p, wintypes.LPCWSTR)
    assign = api("AssignProcessToJobObject", boolean, handle, handle)
    configure = api("SetInformationJobObject", boolean, handle, ctypes.c_int, ctypes.c_void_p, dword)
    query = api("QueryInformationJobObject", boolean, handle, ctypes.c_int, ctypes.c_void_p,
                dword, ctypes.c_void_p)
    terminate = api("TerminateJobObject", boolean, handle, wintypes.UINT)
    close = api("CloseHandle", boolean, handle)
    job = create(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())

    def wait_for_tree(deadline):
        info = Accounting()
        while True:
            if not query(job, 1, ctypes.byref(info), ctypes.sizeof(info), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not info.active:
                return
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(command, timeout)
            time.sleep(0.01)

    env = None
    if is_batch(command[0]):
        # A list would leave a path such as C:\R&D\aside.cmd unquoted for cmd.exe.
        tail = "\\" * (len(command[2]) - len(command[2].rstrip("\\")))
        command = f'"{command[0]}" {command[1]} "{command[2]}{tail}"'
        # Shims often call a bare "node", which cmd.exe looks up in the current directory first.
        env = dict(os.environ, NoDefaultCurrentDirectoryInExePath="1")
    try:
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: this process holds the only handle, so
        # the CLI ends with it even when it is killed and cannot clean up.
        limits = ExtendedLimits(flags=0x2000)
        if not configure(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        with subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _LAUNCHER],
            stdin=subprocess.PIPE, stdout=out, stderr=err, env=env,
        ) as process:
            if not assign(job, int(process._handle)):
                error = ctypes.WinError(ctypes.get_last_error())
                process.stdin.close()  # No command was sent. The launcher exits on EOF.
                raise error
            try:
                deadline = time.monotonic() + timeout
                process.stdin.write(json.dumps(command).encode("ascii"))
                process.stdin.close()
                # Not process.wait(): on Windows Ctrl+C would not end that. And a
                # successful shim may have left a writer holding both files.
                wait_for_tree(deadline)
                return process.wait()
            except BaseException:
                # This unnamed job contains only the launcher and its descendants.
                if not terminate(job, 124):
                    raise ctypes.WinError(ctypes.get_last_error())
                wait_for_tree(None)
                raise
    finally:
        close(job)


def run_cli(command, out, err, timeout):
    if sys.platform == "win32":
        return _windows_run(command, out, err, timeout)
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                          start_new_session=True) as process:
        try:
            return process.wait(timeout=timeout)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise


def describe(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("script", type=Path, help="UTF-8 JavaScript file")
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Maximum execution time in seconds (default: {DEFAULT_TIMEOUT_SECONDS})",
    )
    parser.add_argument(
        "--out",
        metavar="DIR",
        help="Result folder, new or empty (default: a new temporary folder)",
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.exit(2, "Timeout must be greater than zero.\n")
    if args.out is not None and not args.out.strip():
        # An unset variable must not mean the current folder.
        parser.exit(2, "The output folder has no name.\n")
    try:
        code = args.script.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        parser.exit(2, f"Cannot read script: {error}\n")
    if not code.strip():
        parser.exit(2, "The JavaScript file is empty.\n")
    if sys.platform == "win32" and len(code) > WINDOWS_MAX_CODE_CHARS:
        parser.exit(
            2,
            f"Script exceeds Windows command-line safety limit ({len(code)} > {WINDOWS_MAX_CODE_CHARS} chars).\n",
        )
    if "\0" in code:
        parser.exit(2, "The JavaScript file contains a NUL character.\n")
    candidates = cli_candidates()
    executable = next(candidates, None)
    if executable is None:
        parser.exit(127, "Aside CLI was not found on PATH.\n")
    if is_batch(executable):
        # Editors end a file with a line break. The script means the same without it.
        code = code.rstrip("\r\n")
        problem = batch_problem(executable, code, candidates)
        if problem:
            parser.exit(2, problem)
    elif sys.platform == "win32":
        command = subprocess.list2cmdline([executable, "repl", code])
        units = len(command.encode("utf-16-le", "surrogatepass")) // 2
        if units > WINDOWS_MAX_COMMAND_UNITS:
            parser.exit(
                2,
                "Script exceeds the Windows command-line limit once its quotation marks are escaped "
                f"({units} > {WINDOWS_MAX_COMMAND_UNITS}).\n",
            )

    try:
        if args.out is None:
            directory = Path(tempfile.mkdtemp(prefix="aside-repl-"))
        else:
            directory = Path(os.path.abspath(args.out))
            directory.mkdir(parents=True, exist_ok=True)
            if any(directory.iterdir()):
                parser.exit(2, f"Output folder is not empty: {directory}\n")
        stdout = directory / "stdout.txt"
        stderr = directory / "stderr.txt"
        # Exclusive creation: a second run aimed at the same folder fails here.
        out = stdout.open("xb")
        err = stderr.open("xb")
    except OSError as error:
        parser.exit(2, f"Cannot use output folder: {error}\n")
    # Printed before the start, so the folder is known even if this process is killed.
    print(f"Output folder: {directory}", file=sys.stderr, flush=True)
    timed_out = False
    with out, err:
        try:
            exit_code = run_cli([executable, "repl", code], out, err, args.timeout)
        except subprocess.TimeoutExpired:
            err.write(f"Aside REPL timed out after {args.timeout:g}s.\n".encode("utf-8"))
            timed_out = True
            exit_code = 124
        except KeyboardInterrupt:
            err.write(b"Aside REPL was interrupted.\n")
            exit_code = 130
        except OSError as error:
            err.write(f"Cannot launch Aside CLI: {error}\n".encode("utf-8"))
            exit_code = 1

    print(
        json.dumps(
            {
                "exit_code": exit_code,
                "timed_out": timed_out,
                "directory": str(directory),
                "stdout": describe(stdout),
                "stderr": describe(stderr),
            }
        )
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
