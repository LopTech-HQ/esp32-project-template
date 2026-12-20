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
        markers = [
            "cpu_start: Pro cpu start user code",
            re.compile(r"App: Application \w+\."),
            "main_task: Returned from app_main()",
        ]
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


class FakeCoreDump:
    """Stands in for esp_coredump.CoreDump: records its arguments and prints the core file's bytes."""

    calls = []

    def __init__(self, **kwargs):
        with open(kwargs["core"], "rb") as handle:
            self.core = handle.read()
        FakeCoreDump.calls.append(kwargs)

    def info_corefile(self):
        print(f"decoded {self.core!r}")


class FakeSerial:
    """A board connection that the test holds open: only its own dump_flash may read the flash."""

    port = "/dev/ttyACM0"

    def __init__(self, partition):
        self.partition = partition
        self.dumped = []

    def dump_flash(self, partition=None, address=None, size=None, output=None):
        self.dumped.append(partition)
        return self.partition


class ReadCoredumpOnABoardTests(unittest.TestCase):
    """On a board the test holds the serial port, so the dump is read through the DUT's own connection."""

    def setUp(self):
        FakeCoreDump.calls = []
        module = types.ModuleType("esp_coredump")
        module.CoreDump = FakeCoreDump
        saved = sys.modules.get("esp_coredump")
        sys.modules["esp_coredump"] = module
        self.addCleanup(self.restore_module, saved)
        logdir = tempfile.TemporaryDirectory()
        self.addCleanup(logdir.cleanup)
        self.logdir = logdir.name

    @staticmethod
    def restore_module(saved):
        if saved is None:
            sys.modules.pop("esp_coredump", None)
        else:
            sys.modules["esp_coredump"] = saved

    def board_dut(self, partition):
        coredump = {"offset": 0xF20000, "size": len(partition)}
        app = types.SimpleNamespace(
            partition_table={"coredump": coredump}, target="esp32s3", elf_file="app.elf", sdkconfig={}
        )
        return types.SimpleNamespace(app=app, serial=FakeSerial(partition), logdir=self.logdir)

    def test_reads_the_partition_through_the_dut_and_decodes_the_dump(self):
        dump = struct.pack("<I", 12) + b"abcdefgh"
        dut = self.board_dut(dump + b"\xff" * 52)
        decoded = helpers.read_coredump(dut)
        self.assertEqual(dut.serial.dumped, ["coredump"])
        self.assertEqual(decoded, f"decoded {dump!r}\n")
        self.assertEqual(len(FakeCoreDump.calls), 1)
        call = FakeCoreDump.calls[0]
        self.assertNotIn("port", call, "esp-coredump must not open the port the test holds")
        self.assertEqual((call["core_format"], call["prog"], call["chip"]), ("raw", "app.elf", "esp32s3"))
        self.assertEqual(Path(self.logdir, "coredump.txt").read_text(encoding="utf-8"), decoded)

    def test_an_empty_partition_fails_with_a_plain_message(self):
        dut = self.board_dut(b"\xff" * 64)
        with self.assertRaisesRegex(
            AssertionError, "No core dump in the coredump partition of the board on /dev/ttyACM0"
        ):
            helpers.read_coredump(dut)
        self.assertEqual(FakeCoreDump.calls, [])


if __name__ == "__main__":
    unittest.main()
