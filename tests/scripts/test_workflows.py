"""Tests for the GitHub workflows in .github/workflows/: what one workflow keeps in step with another.

The release workflow runs the script tests with the REQUIRE_* flags of the Script tests PR check, so a tool
missing from the dev image fails them there too, never skips them. A release is dispatched by hand on any
ref, so nothing makes it run on a commit that passed the PR checks (#157).

Both run the command with espressif/esp-idf-ci-action, whose docker run passes the container no environment
of the step but IDF_TARGET (its action.yml at v1.2.0: the one -e is IDF_TARGET), so the flags are set on the
command line, and the tests read them there.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import re
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[2]
PR_CHECKS = ".github/workflows/pr_checks.yml"
RELEASE = ".github/workflows/esp32_release.yml"
WORKFLOWS = (PR_CHECKS, RELEASE)

COMMAND = "./scripts/run_all_tests.sh --scripts"
SCRIPT_TESTS = re.compile(rf"{re.escape(COMMAND)}\b")
FLAG = re.compile(r"\bREQUIRE_[A-Z0-9_]+=\S+")


class ScriptTestCommand(NamedTuple):
    line: int
    flags: frozenset


def script_test_command(path, root):
    """The ScriptTestCommand of the one line in path, under root, that runs the script tests: its number, and
    the set of REQUIRE_*=<value> assignments on it."""
    text = (root / path).read_text(encoding="utf-8")
    found = [
        ScriptTestCommand(number, frozenset(FLAG.findall(line)))
        for number, line in enumerate(text.split("\n"), start=1)
        if SCRIPT_TESTS.search(line)
    ]
    if not found:
        raise AssertionError(f"{path}: no line runs {COMMAND}")
    if len(found) > 1:
        places = ", ".join(f"{path}:{command.line}" for command in found)
        raise AssertionError(f"{path}: {len(found)} lines run the script tests, expected one: {places}")
    return found[0]


def flags_report(root=REPO_ROOT):
    """None when the release workflow's script tests set the REQUIRE_* flags of the Script tests PR check,
    else a message that names both files, the line of each command, and the flags that differ."""
    commands = {path: script_test_command(path, root) for path in WORKFLOWS}
    if commands[PR_CHECKS].flags == commands[RELEASE].flags:
        return None
    lines = ["The release workflow's script tests set other REQUIRE_* flags than the Script tests PR check:"]
    lines += [
        f"  {path}:{command.line} sets {' '.join(sorted(command.flags)) or 'none'}"
        for path, command in commands.items()
    ]
    for path, other in [(PR_CHECKS, RELEASE), (RELEASE, PR_CHECKS)]:
        only = sorted(commands[path].flags - commands[other].flags)
        if only:
            lines.append(f"  only in {path}: {' '.join(only)}")
    return "\n".join(lines)


class ScriptTestFlagsTests(unittest.TestCase):
    FLAGS = ["REQUIRE_A=1", "REQUIRE_B=1"]
    # The line of the command in each workflow, counted in the texts make_repo writes.
    LINES = {PR_CHECKS: 3, RELEASE: 4}

    def make_repo(self, flags):
        """A folder holding the two workflows, each running the script tests with the flags that flags gives
        its path ({path: [flag, ...]}). Returns its path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        commands = {path: " ".join([*flags[path], COMMAND]) for path in WORKFLOWS}
        texts = {
            PR_CHECKS: f"check:\n  - name: Script tests\n    command: {commands[PR_CHECKS]}\n",
            RELEASE: f"command: |\n  set -e\n  echo tests\n  {commands[RELEASE]}\n",
        }
        for path, text in texts.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
        return root

    def test_the_release_workflow_sets_the_flags_of_the_script_tests_pr_check(self):
        report = flags_report()
        if report:
            self.fail(report)

    def test_the_same_flags_in_both_pass(self):
        self.assertIsNone(flags_report(self.make_repo(dict.fromkeys(WORKFLOWS, self.FLAGS))))

    def test_a_flag_dropped_from_either_workflow_is_named_with_both_files(self):
        for place, other in [(PR_CHECKS, RELEASE), (RELEASE, PR_CHECKS)]:
            with self.subTest(dropped_from=place):
                report = flags_report(self.make_repo({place: ["REQUIRE_A=1"], other: self.FLAGS}))
                self.assertIsNotNone(report, f"REQUIRE_B=1 dropped from {place} was not reported")
                self.assertIn(f"{place}:{self.LINES[place]} sets REQUIRE_A=1\n", report)
                self.assertIn(f"{other}:{self.LINES[other]} sets REQUIRE_A=1 REQUIRE_B=1\n", report)
                self.assertTrue(report.endswith(f"only in {other}: REQUIRE_B=1"), report)

    def test_a_workflow_runs_the_script_tests_on_exactly_one_line(self):
        # None: no line runs them, so the test cannot pass on a scan that found nothing. Two: which one the
        # check is cannot be told, so the test names both rather than comparing the first.
        for path in WORKFLOWS:
            for count, expected in [
                (0, "no line runs"),
                (2, f"2 lines run the script tests, expected one: {path}:"),
            ]:
                with self.subTest(path=path, lines=count):
                    root = self.make_repo(dict.fromkeys(WORKFLOWS, self.FLAGS))
                    text = (root / path).read_text(encoding="utf-8")
                    text = text.replace(COMMAND, "true") if count == 0 else text + f"  {COMMAND}\n"
                    (root / path).write_text(text, encoding="utf-8")
                    with self.assertRaises(AssertionError) as raised:
                        flags_report(root)
                    self.assertIn(path, str(raised.exception))
                    self.assertIn(expected, str(raised.exception))


if __name__ == "__main__":
    unittest.main()
