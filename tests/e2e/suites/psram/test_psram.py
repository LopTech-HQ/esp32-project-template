"""Board-only suite: the firmware finds the board's octal PSRAM at boot.

No qemu marker: QEMU has no octal PSRAM, so in QEMU this suite is skipped and says why.
"""

import re

from e2e_helpers import expect_in_order


def test_finds_psram_at_boot(dut):
    expect_in_order(dut, [re.compile(r"esp_psram: Found \d+MB PSRAM device"), "App: Application running."],
                    timeout=15)
