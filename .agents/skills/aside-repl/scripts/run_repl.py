"""Pass a UTF-8 JavaScript file to Aside REPL and capture both output streams."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

DEFAULT_TIMEOUT_SECONDS = 120
WINDOWS_MAX_CODE_CHARS = 30000


# The launcher blocks until its parent has assigned it to a private Windows job.
# Starting the CLI first and assigning it afterwards races short-lived .cmd shims.
# JSON goes over stdin, so the extra process does not expand the command line.
_LAUNCHER = """
import json, subprocess, sys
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

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def api(name, result, *args):
        function = getattr(kernel, name)
        function.restype = result
        function.argtypes = args
        return function

    handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    create = api("CreateJobObjectW", handle, ctypes.c_void_p, wintypes.LPCWSTR)
    assign = api("AssignProcessToJobObject", boolean, handle, handle)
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

    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _LAUNCHER],
            stdin=subprocess.PIPE, stdout=out, stderr=err,
        ) as process:
            if not assign(job, int(process._handle)):
                error = ctypes.WinError(ctypes.get_last_error())
                process.stdin.close()  # No command was sent. The launcher exits on EOF.
                raise error
            try:
                deadline = time.monotonic() + timeout
                process.communicate(json.dumps(command).encode("ascii"), timeout=timeout)
                # A successful shim may have left a writer holding both files.
                wait_for_tree(deadline)
                return process.returncode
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
        except subprocess.TimeoutExpired:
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
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.exit(2, "Timeout must be greater than zero.\n")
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
    executable = shutil.which("aside")
    if executable is None:
        parser.exit(127, "Aside CLI was not found on PATH.\n")

    directory = Path(tempfile.mkdtemp(prefix="aside-repl-"))
    stdout = directory / "stdout.txt"
    stderr = directory / "stderr.txt"
    timed_out = False
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            exit_code = run_cli([executable, "repl", code], out, err, args.timeout)
        except subprocess.TimeoutExpired:
            err.write(f"Aside REPL timed out after {args.timeout:g}s.\n".encode("utf-8"))
            timed_out = True
            exit_code = 124
        except OSError as error:
            err.write(f"Cannot launch Aside CLI: {error}\n".encode("utf-8"))
            exit_code = 1

    print(
        json.dumps(
            {
                "exit_code": exit_code,
                "timed_out": timed_out,
                "stdout": describe(stdout),
                "stderr": describe(stderr),
            }
        )
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
