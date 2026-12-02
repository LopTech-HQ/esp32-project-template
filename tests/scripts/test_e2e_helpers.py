"""Tests for tests/e2e/e2e_helpers.py (markers in order, panic lines, core dump bytes in a flash image).

No device and no ESP-IDF needed: a stand-in DUT replays a serial log.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import os
import re
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tests" / "e2e"))

try:
    import pexpect
except ImportError:  # pexpect comes with pytest-embedded; a stand-in keeps these tests runnable without it
    pexpect = types.ModuleType("pexpect")
    pexpect.TIMEOUT = type("TIMEOUT", (Exception,), {})
    pexpect.EOF = type("EOF", (Exception,), {})
    sys.modules["pexpect"] = pexpect

import e2e_helpers as helpers  # noqa: E402

BOOT_LOG = """I (63) cpu_start: Pro cpu start user code
I (68) main_task: Calling app_main()
I (68) App: Application initialised.
I (68) App: Application running.
I (68) main_task: Returned from app_main()
"""


class FakeDut:
    """Replays a log the way pexpect does: each expect searches after the previous match."""

    def __init__(self, text):
        self.text = text
        self.position = 0
        handle = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        handle.write(text)
        handle.close()
        self.logfile = handle.name

    def close(self):
        os.remove(self.logfile)

    def _expect(self, marker):
        position = helpers._find(marker, self.text, self.position)
        if position < 0:
            raise pexpect.TIMEOUT("not found")
        self.position = position + 1

    def expect_exact(self, marker, timeout):
        self._expect(marker)

    def expect(self, pattern, timeout):
        self._expect(pattern)


class OrderTests(unittest.TestCase):
    def run_markers(self, text, markers):
        dut = FakeDut(text)
        self.addCleanup(dut.close)
        helpers.expect_in_order(dut, markers, timeout=2)

    def test_markers_in_order_pass(self):
        markers = ["cpu_start: Pro cpu start user code", re.compile(r"App: Application \w+\."),
                   "main_task: Returned from app_main()"]
        self.run_markers(BOOT_LOG, markers)

    def test_markers_out_of_order_show_the_expected_and_seen_order(self):
        with self.assertRaises(AssertionError) as raised:
            self.run_markers(BOOT_LOG, ["App: Application running.", "main_task: Calling app_main()"])
        message = str(raised.exception)
        self.assertIn('waited 2 s for "main_task: Calling app_main()"', message)
        self.assertIn('expected: "App: Application running." -> "main_task: Calling app_main()"', message)
        self.assertIn('seen:     "main_task: Calling app_main()" -> "App: Application running."', message)
        self.assertNotIn("missing:", message)

    def test_a_missing_marker_is_listed(self):
        with self.assertRaises(AssertionError) as raised:
            self.run_markers(BOOT_LOG, ["main_task: Calling app_main()", "never printed"])
        message = str(raised.exception)
        self.assertIn('seen:     "main_task: Calling app_main()"', message)
        self.assertIn('missing:  "never printed"', message)

    def test_seen_order_uses_first_appearance(self):
        markers = ["b", re.compile(r"a\d")]
        self.assertEqual(helpers.seen_order(markers, "x a1 b a2 b"), [markers[1], "b"])
        self.assertEqual(helpers.seen_order(["z"], "abc"), [])


class PanicTests(unittest.TestCase):
    def test_finds_the_panic_line(self):
        text = BOOT_LOG + "abort() was called at PC 0x4200ac66 on core 0\r\nBacktrace: 0x1\n"
        self.assertEqual(helpers.find_panic(text), "abort() was called at PC 0x4200ac66 on core 0")

    def test_guru_meditation(self):
        line = "Guru Meditation Error: Core  0 panic'ed (LoadProhibited). Exception was unhandled."
        self.assertEqual(helpers.find_panic(f"boot\n{line}\nmore"), line)

    def test_no_panic(self):
        self.assertIsNone(helpers.find_panic(BOOT_LOG))


class FlashImageTests(unittest.TestCase):
    def image_with(self, partition):
        handle = tempfile.NamedTemporaryFile(suffix=".bin", delete=False)
        handle.write(b"\xff" * 0x100 + partition)
        handle.close()
        self.addCleanup(os.remove, handle.name)
        return handle.name

    def test_reads_the_dump_by_its_length(self):
        dump = struct.pack("<I", 12) + b"abcdefgh"
        image = self.image_with(dump + b"\xff" * 52)
        self.assertEqual(helpers.coredump_from_flash_image(image, 0x100, 64), dump)

    def test_erased_partition_has_no_dump(self):
        image = self.image_with(b"\xff" * 64)
        self.assertIsNone(helpers.coredump_from_flash_image(image, 0x100, 64))

    def test_length_beyond_the_partition_is_no_dump(self):
        image = self.image_with(struct.pack("<I", 1000) + b"\0" * 60)
        self.assertIsNone(helpers.coredump_from_flash_image(image, 0x100, 64))


if __name__ == "__main__":
    unittest.main()
