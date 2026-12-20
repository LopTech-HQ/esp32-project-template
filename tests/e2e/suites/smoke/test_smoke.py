"""Smoke suite: the firmware boots to App, and a crash leaves a core dump that names the crashing function.

Runs on a board and in QEMU. Copy this folder to start a suite: tests here, sdkconfig.suite for every image,
sdkconfig.<image> for each extra image (see docs/standards/testing-strategy.md, Tier 3).
"""

import subprocess
import sys
from pathlib import Path

import pytest

from e2e_helpers import expect_in_order, read_coredump

BOARD_TOOLS = Path(__file__).resolve().parents[4] / "scripts" / "dev" / "board.py"

pytestmark = pytest.mark.qemu

BOOT_MARKERS = [
    "cpu_start: Pro cpu start user code",
    "main_task: Calling app_main()",
    "App: Application initialised.",
    "App: Application running.",
    "main_task: Returned from app_main()",
]


def test_boots_to_application_running(dut):
    expect_in_order(dut, BOOT_MARKERS, timeout=15)


@pytest.mark.image("crash")
@pytest.mark.expect_crash
def test_crash_at_boot_leaves_a_core_dump(dut):
    expect_in_order(
        dut,
        ["App: Application initialised.", "abort() was called", "Core dump has been saved to flash."],
        timeout=15,
    )
    decoded = read_coredump(dut)
    assert "testHookCrashAtBoot" in decoded, f"The core dump does not name the crashing function:\n{decoded}"

    # In QEMU the board tools read the same core dump from QEMU's flash image (on a board the test holds the
    # serial port, so this part is QEMU only).
    image = getattr(dut.app, "image_path", None)
    if image:
        command = [
            sys.executable,
            str(BOARD_TOOLS),
            "coredump",
            "--file",
            str(image),
            "--build-dir",
            dut.app.binary_path,
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        assert result.returncode == 0, f"board.py coredump --file failed:\n{result.stdout}\n{result.stderr}"
        assert "testHookCrashAtBoot" in result.stdout, f"board.py did not name the function:\n{result.stdout}"
