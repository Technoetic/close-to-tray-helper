"""Compare what the documents say with what the code does: menu texts, options, settings, time limits and distances."""
from __future__ import annotations

import difflib
import pathlib
import re
import unittest

import broken_copies

REPO = pathlib.Path(__file__).resolve().parents[1]
TRAY = "close-to-tray.ps1"
UNINSTALL = "uninstall.ps1"
RUNNER = ".agents/skills/aside-repl/scripts/run_repl.py"
READMES = {"en": "README.en.md", "ko": "README.md"}
DOCUMENTS = (*READMES.values(), "README.ko.md", "SECURITY.md", "CONTRIBUTING.md", "docs/HOW-IT-WORKS.md", "docs/VISUAL-GUIDE.md",
             ".agents/skills/aside-repl/SKILL.md")

SECOND, MINUTE, HOUR = 1000, 60000, 3600000

# (file, where the code has the number, divided by, what HOW-IT-WORKS.md says, what VISUAL-GUIDE.md says)
NUMBERS = [
    (TRAY, r"winRect\.Right - Scaled\((\d+), dpi\)\) &&", 1, "at most {} pixels from the right edge", None),
    (TRAY, r"winRect\.Top \+ Scaled\((\d+), dpi\)\);", 1, "and {} from the top", None),
    (TRAY, r"SPOT_RECHECK_SECONDS = (\d+);", 1, "reads it again every {} seconds", "{}초마다 다시 읽습니다"),
    (TRAY, r"HIT_TEST_MS = (\d+);", 1, "Asking costs at most {} ms", "창에 묻는 시간은 {}ms까지입니다"),
    (TRAY, r"HIT_TEST_MS = (\d+);", 1, "no answer in {} ms", "{}ms 안에 답이 없음"),
    (TRAY, r"_swallowUpDeadlineUtc = DateTime\.UtcNow\.AddMilliseconds\((\d+)\)", SECOND, "for up to {} seconds", "뗌도 {}초 안이면"),
    (TRAY, r"_timer\.Interval = (\d+);", 1, "compares two things every {} ms", "도우미는 {}ms마다 두 가지를 견줍니다"),
    (TRAY, r"_timer\.Interval = (\d+);", 1, "looks at the browser's windows every {} ms", "도우미는 {}ms마다 브라우저 창을 살핍니다"),
    (TRAY, r"_retryHookAt = now \+ (\d+)L \* Stopwatch\.Frequency", 1, "tries again every {} seconds", "{}초마다 다시 시도합니다"),
    (TRAY, r"_lastLeftClick\)\.TotalMilliseconds < (\d+)\)", 1, "within {} ms is ignored", "{}ms가 지나기 전에 다시 누르면"),
    (TRAY, r"_suppressHideUntil = NativeMethods\.AwakeTime\(\)\.AddMilliseconds\((\d+)\)", SECOND, "for the next {} seconds", "{}초 동안 다시 숨기지 않습니다"),
    (TRAY, r"POLICY_INTERVAL_MS = (\d+);", SECOND, "Measure, every {} seconds", "재기({}초마다)"),
    (TRAY, r"age >= (\d+) \* Stopwatch\.Frequency", 1, "If the answer takes {} seconds", "답이 {}초 걸리거나"),
    (TRAY, r"CloseWaitMs = (\d+);", SECOND, "waits up to {} seconds for the browser to end", "브라우저가 끝나기를 {}초까지 기다립니다"),
    (TRAY, r"SlowExitWaitMs = (\d+);", SECOND, "{} seconds more", "{}초를 더 기다립니다"),
    (TRAY, r"RelaunchSettleMs = (\d+);", SECOND, "waits up to {} seconds for a window that stays", "보일 때까지 {}초까지 기다립니다"),
    (TRAY, r"LAUNCH_SETTLE_MS = (\d+);", SECOND, "waits {} seconds for a window", "창을 {}초 기다립니다"),
    (TRAY, r"RelaunchSettleMs = (\d+);", SECOND, "or {} while the process", "돌고 있으면 {}초까지"),
    (TRAY, r"PromptWaitMs = (\d+);", MINUTE, "waits up to {} minutes", "{}분까지 기다림"),
    (TRAY, r"COOLDOWN_AFTER_RESTART = TimeSpan\.FromHours\((\d+)\)", 1, "it pauses for {} hour,", "다시 시작한 뒤에는 {}시간"),
    (TRAY, r"BACKOFF_FAILED = TimeSpan\.FromHours\((\d+)\)", 1, "after a failed one for {} hours", "실패한 뒤에는 {}시간 쉽니다"),
    (TRAY, r"RECHECK_PROCESSES_SECONDS = (\d+);", 1, "looks again after {} seconds", "{}초 뒤에 다시 봅니다"),
    (UNINSTALL, r"\[int\] \$TimeoutSeconds = (\d+)\)", 1, "wait up to {} seconds, then stop", "{}초까지 기다리고, 그래도 끝나지 않으면"),
]


def read(name: str) -> str:
    return (REPO / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def words(name: str) -> str:
    """The document without line breaks inside sentences and table cells."""
    return re.sub(r"\s+|<br/>", " ", read(name))


def menu_texts() -> dict[str, dict[str, str]]:
    """Every text of a menu item in the script, by its name: {"MENU_SHOW": {"ko": ..., "en": ...}, ...}."""
    found = re.findall(r"static string (MENU_\w+|MEM_INFO_PREFIX) \{ get \{ return UiText\.Pick\(\s*\"(.*?)\",\s*\"(.*?)\"\); \} \}", read(TRAY))
    version = re.search(r"\$HelperVersion = '(.+?)'", read(TRAY)).group(1)
    return {name: {language: text.encode("ascii").decode("unicode_escape").replace("{0}", version)
                   for language, text in (("ko", korean), ("en", english))} for name, korean, english in found}


def parameters(name: str) -> list[str]:
    """The options that a user can give to a script."""
    block = read(name).split("\nparam(", 1)[1].split("\n)\n", 1)[0]
    lines = [line for line in block.split("\n") if "DontShow" not in line]
    return re.findall(r"\[(?:switch|string|string\[\])\]\s*\$(\w+)", "\n".join(lines))


class TestDocuments(unittest.TestCase):
    def assert_says(self, text: str, phrase: str, message: str) -> None:
        """assertIn would print the whole document."""
        self.assertTrue(phrase in text, f"{message}: {phrase!r} is missing")

    def test_default_readme_and_language_links(self):
        self.assertIn("[English](README.en.md)", read("README.md"))
        self.assertIn("[한국어](README.md)", read("README.en.md"))
        index = read("README.ko.md")
        self.assertIn("](README.md)", index)
        self.assertEqual(index.splitlines()[0], read("README.md").splitlines()[0])

    def test_readme_shows_every_menu_item_as_it_is(self):
        texts = menu_texts()
        self.assertGreaterEqual(len(texts), 12)
        for language, name in READMES.items():
            table = read(name)
            for item, text in texts.items():
                if item == "MENU_HOOK_FAILED":   # an addition to another item, not an item
                    continue
                self.assert_says(table, "**" + text[language], f"{name} does not name {item}")

    def test_bold_names_of_menu_items_are_exact(self):
        """A bold name that is nearly the text of a menu item would send the reader looking for something else."""
        texts = [text[language] for text in menu_texts().values() for language in ("ko", "en")]
        for name in DOCUMENTS:
            for bold in re.findall(r"\*\*([^*\n]+)\*\*", read(name)):
                near = difflib.get_close_matches(bold, texts, n=1, cutoff=0.7)
                if near and not near[0].startswith(bold.rstrip("…").rstrip()):
                    self.fail(f"{name} says **{bold}**; the menu says {near[0]!r}")

    def test_every_option_is_described(self):
        for script in (TRAY, "install.ps1", UNINSTALL):
            options = parameters(script)
            self.assertGreaterEqual(len(options), 7, script)
            for name in READMES.values():
                text = read(name)
                for option in options:
                    self.assertTrue(re.search(rf"`-{option}[` ]", text), f"{name} does not describe -{option} of {script}")

    def test_documents_name_no_option_that_does_not_exist(self):
        known = {option for script in (TRAY, "install.ps1", UNINSTALL) for option in parameters(script)}
        known |= {"ExecutionPolicy", "NoProfile", "STA", "File"}   # of powershell.exe
        for name in DOCUMENTS:
            for option in re.findall(r"`(?:\w+\.cmd )?-([A-Z]\w+)", read(name)):
                self.assertIn(option, known, f"{name} names -{option}")

    def test_settings_and_their_defaults(self):
        block = re.search(r"\$prefs = \[ordered\]@\{\n(.*?)\n    \}", read(TRAY), re.S).group(1)
        settings = dict(re.findall(r"^\s+(\w+) = (.+)$", block, re.M))
        self.assertEqual(len(settings), 11)
        for name in READMES.values():
            rows = dict(re.findall(r"^\| `(\w+)` \| `([^`]+)` \|", read(name), re.M))
            self.assertEqual(set(rows), set(settings), name)
            for key, code in settings.items():
                default = code.replace("$", "").replace("'", '"')
                default = re.sub(r"^(\d+)\.0$", r"\1", default)
                self.assertEqual(rows[key], default, f"{name}: {key}")

    def test_numbers_in_the_behaviour_documents(self):
        pages = [words("docs/HOW-IT-WORKS.md"), words("docs/VISUAL-GUIDE.md")]
        for file, pattern, divisor, *phrases in NUMBERS:
            found = set(re.findall(pattern, read(file)))
            self.assertEqual(len(found), 1, f"{file}: {pattern} is there {len(found)} times")
            number = f"{int(found.pop()) / divisor:g}"
            for page, phrase in zip(pages, phrases):
                if phrase:
                    self.assert_says(page, phrase.format(number), f"{file} has {number}")

    def test_defaults_that_the_text_repeats(self):
        limit = re.search(r"DEFAULT_TIMEOUT_SECONDS = (\d+)", read(RUNNER)).group(1)
        threshold = int(float(re.search(r"restartAtGB = ([\d.]+)", read(TRAY)).group(1)))
        self.assertEqual(len(re.findall(r"i\.SharedGB >= 2 \* basis;", read(TRAY))), 1)
        for name, phrase in (
            ("README.en.md", f"A call ends after {limit} seconds"),
            ("README.md", f"한 번의 호출은 {limit}초"),
            (".agents/skills/aside-repl/SKILL.md", f"the default time limit is {limit} seconds"),
            ("README.en.md", f"the browser holds {threshold} GB or more of that memory"),
            ("README.md", f"브라우저가 붙잡은 메모리가 {threshold}GB 이상입니다"),
            ("README.en.md", f"when the browser holds {2 * threshold} GB or more"),
            ("README.md", f"브라우저가 {2 * threshold}GB 이상 붙잡으면"),
            ("docs/HOW-IT-WORKS.md", f"twice the limit ({2 * threshold} GB with the defaults)"),
            ("docs/VISUAL-GUIDE.md", f"기준의 두 배(기본값으로 {2 * threshold}GB)"),
        ):
            self.assert_says(words(name), phrase, name)

    def test_number_of_broken_copies(self):
        for name, pattern in (("README.en.md", r"in more than (\d+) ways"), ("README.md", r"(\d+)가지 넘게")):
            claimed = int(re.search(pattern, read(name)).group(1))
            self.assertGreater(len(broken_copies.BROKEN), claimed, name)


if __name__ == "__main__":
    unittest.main()
