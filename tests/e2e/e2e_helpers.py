"""Helpers for the e2e suites: serial markers in order, panic detection and core dump reading.

Generic on purpose: nothing here knows a product. Tests import it as `from e2e_helpers import ...`
(tests/e2e is on sys.path through its conftest.py). See docs/standards/testing-strategy.md, Tier 3.
"""

import io
import os
import re
import struct
import tempfile
from contextlib import redirect_stdout

# Lines the ESP-IDF panic handler and asserts print. A test that sees one fails unless it is marked
# expect_crash (conftest.py).
PANIC = re.compile(
    r"Guru Meditation Error|abort\(\) was called|assert failed:|Stack protection fault|CORRUPT HEAP|"
    r"Unhandled debug exception|\*\*\*ERROR\*\*\* A stack overflow"
)

# A core dump partition that holds no dump starts with erased flash.
_NO_DUMP_LENGTHS = (0, 0xFFFFFFFF)


def _find(marker, text, start=0):
    """Returns the position of a marker (exact text, or a compiled regex) in text, or -1."""
    if isinstance(marker, re.Pattern):
        match = marker.search(text, start)
        return match.start() if match else -1
    return text.find(marker, start)


def _name(marker):
    return f'/{marker.pattern}/' if isinstance(marker, re.Pattern) else f'"{marker}"'


def seen_order(markers, text):
    """Returns the markers found in text, ordered by where each first appears."""
    found = [(position, index) for index, marker in enumerate(markers)
             if (position := _find(marker, text)) >= 0]
    return [markers[index] for _, index in sorted(found)]


def order_failure_message(markers, text, waiting_for, timeout, logfile=None):
    """Explains a failed in-order wait: the expected order, the order seen in the log, and what is missing."""
    seen = seen_order(markers, text)
    missing = [marker for marker in markers if marker not in seen]
    lines = [
        f"Serial markers not seen in order (waited {timeout:g} s for {_name(waiting_for)}).",
        "  expected: " + " -> ".join(_name(marker) for marker in markers),
        "  seen:     " + (" -> ".join(_name(marker) for marker in seen) or "(none)"),
    ]
    if missing:
        lines.append("  missing:  " + ", ".join(_name(marker) for marker in missing))
    if logfile:
        lines.append(f"  full log: {logfile}")
    return "\n".join(lines)


def read_log(dut):
    """Returns everything the device printed during this test (pytest-embedded's per-test log file)."""
    try:
        with open(dut.logfile, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def expect_in_order(dut, markers, timeout=10.0):
    """Waits for each marker in turn, each wait with its own deadline of `timeout` seconds.

    A marker is exact text or a compiled regex. A marker that does not come in time, or comes before the one
    expected first, fails the test with the expected and the seen order.
    """
    import pexpect

    for marker in markers:
        try:
            if isinstance(marker, re.Pattern):
                dut.expect(marker, timeout=timeout)
            else:
                dut.expect_exact(marker, timeout=timeout)
        except (pexpect.TIMEOUT, pexpect.EOF):
            message = order_failure_message(markers, read_log(dut), marker, timeout, dut.logfile)
            raise AssertionError(message) from None


def find_panic(text):
    """Returns the first panic line in text, or None."""
    match = PANIC.search(text)
    if not match:
        return None
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    return text[start:] if end < 0 else text[start:end].rstrip("\r")


def coredump_from_partition(data):
    """Returns the core dump bytes at the start of a coredump partition's contents.

    Returns None when the partition holds none. The partition starts with the dump's total length (a
    little-endian uint32), as ESP-IDF writes it.
    """
    if len(data) < 4:
        return None
    length = struct.unpack_from("<I", data, 0)[0]
    if length in _NO_DUMP_LENGTHS or length > len(data):
        return None
    return data[:length]


def coredump_from_flash_image(image, offset, size):
    """Returns the core dump bytes stored in a flash image file, or None when the partition holds none."""
    with open(image, "rb") as handle:
        handle.seek(offset)
        return coredump_from_partition(handle.read(size))


def read_coredump(dut):
    """Reads the core dump from the device's flash, decodes it against the ELF and returns the decoded text.

    In QEMU (the app has a flash image file) it reads the coredump partition from that file. On a board it
    reads the partition through the DUT's own serial connection (pytest-embedded's dump_flash): the test holds
    the port, so a second esptool or esp-coredump process cannot open it. Both are decoded the same way. The
    decoded text is also saved as coredump.txt in the test's log folder.
    """
    from esp_coredump import CoreDump  # comes with ESP-IDF

    app = dut.app
    partition = app.partition_table.get("coredump")
    if partition is None:
        raise AssertionError("The partition table has no coredump partition.")

    image = getattr(app, "image_path", None)
    if image:
        dump = coredump_from_flash_image(image, partition["offset"], partition["size"])
        where = image
    else:
        dump = coredump_from_partition(dut.serial.dump_flash(partition="coredump"))
        where = f"the board on {dut.serial.port}"
    if dump is None:
        raise AssertionError(f"No core dump in the coredump partition of {where}.")

    output = io.StringIO()
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as handle:
        handle.write(dump)
    try:
        with redirect_stdout(output):
            CoreDump(chip=app.target, core=handle.name, core_format="raw", prog=app.elf_file).info_corefile()
    finally:
        os.remove(handle.name)

    decoded = output.getvalue()
    with open(os.path.join(dut.logdir, "coredump.txt"), "w", encoding="utf-8") as handle:
        handle.write(decoded)
    return decoded
