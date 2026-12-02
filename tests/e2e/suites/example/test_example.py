"""Example suite: the firmware boots to App, and a crash leaves a core dump that names the crashing function.

Runs on a board and in QEMU. Copy this folder to start a suite: tests here, sdkconfig.suite for every image,
sdkconfig.<image> for each extra image (see docs/skills/testing-strategy.md, Tier 3).
"""

import pytest

from e2e_helpers import expect_in_order, read_coredump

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
