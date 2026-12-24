"""Behaviour tests of the controller in close-to-tray.ps1 (Windows only).

Every case in tests/controller/Cases.cs becomes one test here. The cases use real windows and the real controller, on a
desktop of their own: nothing appears on the screen, and a helper or browser that runs on this PC is not touched.

CTT_SCRIPT   another close-to-tray.ps1 to test (tests/broken_copies.py uses it)
CTT_CASES    only these cases, separated by commas
CTT_GROUPS   how many groups of cases run at the same time (3)
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import pathlib
import re
import sys
import unittest

import separate_desktop

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = pathlib.Path(os.environ.get("CTT_SCRIPT") or HERE.parent / "close-to-tray.ps1").resolve()
SOURCE = (HERE / "controller" / "Cases.cs").read_text(encoding="utf-8")
CASES = re.findall(r"public static void (\w+)\(\)", SOURCE.split("public static class Cases", 1)[1].split("public static class Runner", 1)[0])
SELECTED = [name for name in os.environ.get("CTT_CASES", "").split(",") if name] or CASES
GROUPS = int(os.environ.get("CTT_GROUPS", "3"))


def run_group(names: list[str]) -> tuple[dict[str, dict], str]:
    """Runs some cases in one PowerShell process on a desktop of its own."""
    with separate_desktop.scratch_folder() as folder:
        results = folder / "results.jsonl"
        done = separate_desktop.run([
            separate_desktop.POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-STA",
            "-File", str(HERE / "controller" / "run.ps1"),
            "-Script", str(SCRIPT), "-Results", str(results), "-Cases", ",".join(names),
        ], timeout=300)
        lines = results.read_text(encoding="utf-8").splitlines() if results.is_file() else []
    found = {entry["case"]: entry for entry in map(json.loads, lines)}
    note = f"exit code {done.returncode}{', stopped after the time limit' if done.timed_out else ''}\n{done.output}"
    return found, note


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestController(unittest.TestCase):
    results: dict[str, dict] = {}
    notes: list[str] = []

    @classmethod
    def setUpClass(cls) -> None:
        groups = [SELECTED[start::GROUPS] for start in range(GROUPS)]
        with concurrent.futures.ThreadPoolExecutor(GROUPS) as pool:
            for found, note in pool.map(run_group, [group for group in groups if group]):
                cls.results.update(found)
                cls.notes.append(note)

    def check(self, name: str) -> None:
        result = self.results.get(name)
        self.assertIsNotNone(result, "no result for this case\n" + "\n".join(self.notes))
        self.assertTrue(result["ok"], result["error"])


def _case(name: str):
    def test(self: TestController) -> None:
        self.check(name)
    return test


for _name in SELECTED:
    setattr(TestController, "test_" + _name, _case(_name))


if __name__ == "__main__":
    unittest.main()
