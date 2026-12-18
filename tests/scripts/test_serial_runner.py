"""Tests for tests/esp32/serial_runner.py: how the on-target runner turns a Unity summary into an exit code.

No board, serial port or ESP-IDF needed: Unity output lines are fed into RunState as the runner reads them.
The runner imports pyserial, which ships with ESP-IDF's Python environment; run these tests where it is
installed (the dev image has it).

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tests" / "esp32"))

import serial_runner as runner  # noqa: E402


def finished_run(*lines):
    """Feed the lines to a fresh RunState one second apart and settle it as the runner does at the end."""
    state = runner.RunState()
    for second, line in enumerate(lines):
        state.feed(line, float(second))
    state.finish()
    return state


def report_text(state):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        runner.report(state, "serial.log", 120.0)
    return out.getvalue()


class AllTestsIgnoredTests(unittest.TestCase):
    SUMMARY = "3 Tests 0 Failures 3 Ignored"

    def test_a_run_where_every_test_is_ignored_fails(self):
        state = finished_run(self.SUMMARY, "OK")
        self.assertEqual(state.outcome, runner.EXIT_TEST_FAILURE)

    def test_the_report_says_no_test_passed_and_gives_the_counts(self):
        text = report_text(finished_run(self.SUMMARY, "OK"))
        self.assertIn("No on-target test passed", text)
        self.assertIn("3 tests, 0 failures, 3 ignored", text)
        self.assertNotIn("No on-target test ran", text)


class OtherSummariesTests(unittest.TestCase):
    def test_some_ignored_and_some_passed_still_passes(self):
        state = finished_run("3 Tests 0 Failures 1 Ignored", "OK")
        self.assertEqual(state.outcome, runner.EXIT_PASS)

    def test_a_clean_run_passes(self):
        state = finished_run("3 Tests 0 Failures 0 Ignored", "OK")
        self.assertEqual(state.outcome, runner.EXIT_PASS)

    def test_a_failure_still_fails_and_is_listed(self):
        state = finished_run(
            "main/a_tests.cpp:10:test_one:PASS",
            "main/a_tests.cpp:20:test_two:FAIL: Expected 1 Was 2",
            "3 Tests 1 Failures 0 Ignored",
            "FAIL",
        )
        self.assertEqual(state.outcome, runner.EXIT_TEST_FAILURE)
        text = report_text(state)
        self.assertIn("On-target tests failed: 3 tests, 1 failures, 0 ignored", text)
        self.assertIn("FAIL: test_two", text)

    def test_a_run_with_no_test_keeps_its_own_message(self):
        state = finished_run("0 Tests 0 Failures 0 Ignored", "OK")
        self.assertEqual(state.outcome, runner.EXIT_TEST_FAILURE)
        text = report_text(state)
        self.assertIn("No on-target test ran", text)
        self.assertNotIn("No on-target test passed", text)


if __name__ == "__main__":
    unittest.main()
