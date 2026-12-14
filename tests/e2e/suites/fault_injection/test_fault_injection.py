"""Fault-injection suite: each image forces one failure, and the firmware must recover from it.

The default image is the baseline (the boot counter works). boot_counter_fails replaces the whole module at
link time; nvs_set_fails wraps one ESP-IDF call. In both, App must warn and still reach "Application
running.". See docs/standards/testing-strategy.md, "Fault injection".
"""

import re

import pytest

from e2e_helpers import expect_in_order

pytestmark = pytest.mark.qemu

RECOVERED = ["App: Boot counter unavailable, continuing without it.", "App: Application running."]


def test_boot_counter_counts_without_faults(dut):
    expect_in_order(dut, [re.compile(r"App: Boot count: \d+"), "App: Application running."], timeout=15)


@pytest.mark.image("boot_counter_fails")
def test_recovers_from_a_failing_boot_counter(dut):
    expect_in_order(dut, ["FaultInjection: Boot counter fails on purpose", *RECOVERED], timeout=15)


@pytest.mark.image("nvs_set_fails")
def test_recovers_from_a_failing_nvs_write(dut):
    expect_in_order(
        dut,
        [
            "FaultInjection: nvs_set_u32() fails on purpose",
            "BootCounter: Storing the boot count failed",
            *RECOVERED,
        ],
        timeout=15,
    )
