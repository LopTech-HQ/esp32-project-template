"""Tests for scripts/checks/check_release_boot_qemu.py: the parts that need no build and no QEMU.

The check itself (build a release image, boot it in QEMU, compare the eFuses) runs as its own PR check,
"Release boot in QEMU". Here: the eFuse comparison, the project copy that must never carry a key, the flash
layout and esptool arguments read from a ZIP's flash_args, and the version read from the startup log.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "checks"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "dev"))

import check_release_boot_qemu as check  # noqa: E402
import qemu_efuse  # noqa: E402


def expected_state():
    """A decoded eFuse set that matches EXPECTED_EFUSES, with made-up keys."""
    return {name: (0x1234 if value is None else value) for name, value in check.EXPECTED_EFUSES.items()}


class CompareEfusesTest(unittest.TestCase):
    def test_the_expected_state_matches(self):
        self.assertEqual(check.compare_efuses(expected_state(), check.EXPECTED_EFUSES), [])

    def test_a_missing_burn_is_reported(self):
        actual = expected_state()
        del actual["DIS_USB_JTAG"]
        self.assertEqual(
            check.compare_efuses(actual, check.EXPECTED_EFUSES), ["DIS_USB_JTAG: expected 0x1, found 0x0"]
        )

    def test_an_extra_burn_is_reported(self):
        actual = expected_state()
        actual["DIS_DOWNLOAD_MODE"] = 1
        self.assertEqual(
            check.compare_efuses(actual, check.EXPECTED_EFUSES),
            ["DIS_DOWNLOAD_MODE: not expected, found 0x1"],
        )

    def test_a_different_value_is_reported(self):
        actual = expected_state()
        actual["SPI_BOOT_CRYPT_CNT"] = 1
        self.assertEqual(
            check.compare_efuses(actual, check.EXPECTED_EFUSES),
            ["SPI_BOOT_CRYPT_CNT: expected 0x7, found 0x1"],
        )

    def test_an_empty_key_is_reported(self):
        actual = expected_state()
        del actual["KEY1"]
        self.assertEqual(
            check.compare_efuses(actual, check.EXPECTED_EFUSES), ["KEY1: expected a key, found it empty"]
        )

    def test_per_bit_rows_are_left_to_their_parent_field(self):
        values = {"WR_DIS": 0x5, "WR_DIS.RD_DIS": 1, "RD_DIS": 2, "RD_DIS.BLOCK_KEY1": 1, "KEY0": 7}
        self.assertEqual(check.top_level_fields(values), {"WR_DIS": 0x5, "RD_DIS": 2, "KEY0": 7})

    def test_the_expected_flags_are_real_flag_names(self):
        self.assertLessEqual(check.EXPECTED_FLAGS, set(qemu_efuse.SECURITY_FLAGS))

    def test_the_apps_burn_is_left_out_of_the_bootloader_comparison(self):
        # The chip resets after the bootloader's last burn, so the app may have started before the file is
        # read.
        actual = {**expected_state(), **check.APP_START_EFUSES}
        self.assertEqual(check.compare_efuses(check.bootloader_efuses(actual), check.EXPECTED_EFUSES), [])
        self.assertEqual(check.bootloader_efuses(expected_state()), expected_state())

    def test_another_extra_burn_still_fails_the_bootloader_comparison(self):
        actual = {**expected_state(), **check.APP_START_EFUSES, "DIS_DOWNLOAD_MODE": 1}
        self.assertEqual(
            check.compare_efuses(check.bootloader_efuses(actual), check.EXPECTED_EFUSES),
            ["DIS_DOWNLOAD_MODE: not expected, found 0x1"],
        )

    def test_the_app_has_started_when_its_burns_are_in_the_file(self):
        self.assertFalse(check.app_started(expected_state()))
        self.assertFalse(check.app_started({**expected_state(), "UART_PRINT_CONTROL": 1}))
        self.assertTrue(check.app_started({**expected_state(), **check.APP_START_EFUSES}))

    def test_the_final_state_is_the_bootloaders_burns_plus_the_apps_when_the_app_started(self):
        started = {**expected_state(), **check.APP_START_EFUSES}
        self.assertEqual(check.compare_efuses(started, check.final_efuses(started)), [])
        self.assertEqual(check.compare_efuses(expected_state(), check.final_efuses(expected_state())), [])

    def test_a_wrong_value_of_the_apps_efuse_fails_the_final_comparison(self):
        wrong = {**expected_state(), "UART_PRINT_CONTROL": 1}
        self.assertEqual(
            check.compare_efuses(wrong, check.final_efuses(wrong)),
            ["UART_PRINT_CONTROL: not expected, found 0x1"],
        )


class QemuBuildTest(unittest.TestCase):
    """The app's start is required only where QEMU can boot a locked release image."""

    def test_the_build_date_is_read_from_the_version_line(self):
        text = (
            "QEMU emulator version 9.2.2 (esp_develop_9.2.2_20261109)\n"
            "Copyright (c) 2003-2024 Fabrice Bellard"
        )
        self.assertEqual(check.qemu_build(text), 20261109)
        for line, build in (
            ("QEMU emulator version 9.2.2 (esp_develop_9.2.2_20250817)", 20250817),
            ("QEMU emulator version 10.1.0 (esp-develop-10.1.0-20270301)", 20270301),
        ):
            self.assertEqual(check.qemu_build(line), build)

    def test_a_version_without_a_build_date_is_unknown(self):
        # A QEMU somebody built from source prints no build name.
        self.assertIsNone(check.qemu_build("QEMU emulator version 9.2.2"))
        self.assertIsNone(check.qemu_build(""))

    def test_the_app_must_start_from_the_fixed_build_on(self):
        self.assertFalse(check.app_must_start(20250817))
        self.assertFalse(check.app_must_start(20260417))
        self.assertTrue(check.app_must_start(check.QEMU_FIXED_BUILD))
        self.assertTrue(check.app_must_start(20270301))

    def test_an_unknown_build_is_not_held_to_it(self):
        self.assertFalse(check.app_must_start(None))


class GuideTableTest(unittest.TestCase):
    """The guide's tables and the check's expected eFuses hold the same eFuses with the same values."""

    def guide_rows(self):
        """Yields (eFuse names, value cell) for each row of the tables in "What the first boot burns"."""
        guide = (REPO_ROOT / "docs" / "security_hardening.md").read_text(encoding="utf-8")
        start = guide.index("## What the first boot burns")
        section = guide[start : guide.index("\n## ", start + 1)]
        for line in section.splitlines():
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if line.startswith("| `") and len(cells) >= 3:
                yield re.findall(r"`([A-Z][A-Z0-9_]+)`", cells[0]), cells[1]

    def test_the_guide_tables_and_the_expected_efuses_agree(self):
        expected = {**check.EXPECTED_EFUSES, **check.APP_START_EFUSES}
        del expected["WAFER_VERSION_MINOR_LO"]  # the blank chip's revision, not a burn
        in_guide = {}
        bits = {}
        for names, value in self.guide_rows():
            if value.startswith("bit "):  # WR_DIS and RD_DIS rows name the bit they set
                bits[names[0]] = bits.get(names[0], 0) | 1 << int(value.split()[1])
                continue
            parts = [part.strip() for part in value.split(",")]
            for name, part in zip(names, parts if len(parts) == len(names) else parts * len(names)):
                in_guide[name] = int(part) if part.isdigit() else None
        self.assertEqual(
            in_guide, {name: value for name, value in expected.items() if name not in ("WR_DIS", "RD_DIS")}
        )
        # RD_DIS: the one bit of its row. WR_DIS: bits 0 and 2 from their rows, the rest from the key rows.
        self.assertEqual(bits["RD_DIS"], expected["RD_DIS"])
        self.assertEqual(bits["WR_DIS"] | 1 << 8 | 1 << 9 | 1 << 23 | 1 << 24, expected["WR_DIS"])


class GuideOrderTest(unittest.TestCase):
    """In the guide, every step marked Irreversible comes after a "test on a spare board first" step."""

    def setUp(self):
        self.guide = (REPO_ROOT / "docs" / "security_hardening.md").read_text(encoding="utf-8")

    def numbered_lists(self):
        """Yields each numbered list of the guide as a list of its steps (continuation lines joined)."""
        steps = []
        for line in self.guide.splitlines() + [""]:
            if re.match(r"\d+\. ", line):
                steps.append(line)
            elif steps and line.startswith("   "):
                steps[-1] += " " + line.strip()
            elif steps and line.strip():
                yield steps
                steps = []
        if steps:
            yield steps

    def test_the_rule_comes_before_the_first_irreversible_step(self):
        rule = self.guide.index("## Rule one: test on a spare board first")
        marks = [match.start() for match in re.finditer(r"\*\*Irreversible", self.guide)]
        self.assertGreater(len(marks), 5)
        # The first mark is the legend that explains the word; every step comes after the rule.
        self.assertTrue(all(mark > rule for mark in marks[1:]))

    def test_every_procedure_tests_on_a_spare_board_before_its_first_irreversible_step(self):
        procedures = [steps for steps in self.numbered_lists() if any("**Irreversible" in s for s in steps)]
        self.assertGreaterEqual(len(procedures), 4)
        for steps in procedures:
            first_burn = next(i for i, step in enumerate(steps) if "**Irreversible" in step)
            spare = [i for i, step in enumerate(steps) if "spare board first" in step.lower()]
            self.assertTrue(
                spare and spare[0] < first_burn,
                f"No spare-board step before the irreversible step in: {steps[0][:60]}...",
            )


class CopyProjectTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def test_keys_git_data_and_build_folders_are_not_copied(self):
        source = self.folder / "source"
        for name in (
            "main",
            "keys",
            "keys_old",
            ".git",
            "build",
            "build_release",
            "release",
            "scripts/release",
            "components/app_core/keystore",
        ):
            (source / name).mkdir(parents=True)
        # Further down, the same names are project code and are copied.
        (source / "scripts" / "release" / "build_release.sh").write_text("#!/bin/bash")
        (source / "components" / "app_core" / "keystore" / "keystore.cpp").write_text("int y;")
        (source / "keys" / "secure_boot_signing_key.pem").write_text("the real key")
        (source / "keys_old" / "old.pem").write_text("an old key")
        (source / "main" / "main.cpp").write_text("int x;")
        (source / "build_release" / "sdkconfig").write_text("CONFIG_X=y")
        (source / "sdkconfig.release").write_text("CONFIG_SECURE_BOOT=y")
        (source / "sdkconfig").write_text("generated")

        check.copy_project(source, self.folder / "copy")

        copied = sorted(
            path.relative_to(self.folder / "copy").as_posix() for path in (self.folder / "copy").rglob("*")
        )
        self.assertEqual(
            copied,
            [
                "components",
                "components/app_core",
                "components/app_core/keystore",
                "components/app_core/keystore/keystore.cpp",
                "main",
                "main/main.cpp",
                "scripts",
                "scripts/release",
                "scripts/release/build_release.sh",
                "sdkconfig.release",
            ],
        )

    def test_a_keep_folder_inside_the_project_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(check.main(["--keep", str(REPO_ROOT / "docs" / "rb"), "--no-build"]), 2)
        self.assertIn("inside the project", err.getvalue())
        self.assertFalse((REPO_ROOT / "docs" / "rb").exists())


class PartitionTableTest(unittest.TestCase):
    def test_flags_and_offsets_are_read_from_the_tool_output(self):
        text = (
            "# ESP-IDF Partition Table\n# Name, Type, SubType, Offset, Size, Flags\n"
            "nvs,data,nvs,0x11000,24K,\nnvs_keys,data,nvs_keys,0x1a000,4K,encrypted\n"
            "ota_0,app,ota_0,0x20000,4M,\ncoredump,data,coredump,0xf20000,64K,encrypted\n"
        )
        self.assertEqual(
            check.parse_partitions(text),
            [
                ("nvs", 0x11000, []),
                ("nvs_keys", 0x1A000, ["encrypted"]),
                ("ota_0", 0x20000, []),
                ("coredump", 0xF20000, ["encrypted"]),
            ],
        )

    def test_the_partitions_that_hold_private_data_are_flagged_encrypted(self):
        rows = {}
        for line in (REPO_ROOT / "custom_partitions.csv").read_text(encoding="utf-8").splitlines():
            columns = [column.strip() for column in line.split(",")]
            if not line.startswith("#") and len(columns) >= 5:
                rows[columns[0]] = columns[5] if len(columns) > 5 else ""
        self.assertEqual(rows["nvs_keys"], "encrypted")
        self.assertEqual(rows["coredump"], "encrypted")
        self.assertEqual(rows["nvs"], "")  # NVS encrypts itself; the flag would break it


class FlashLayoutTest(unittest.TestCase):
    """The layout comes from the ZIP's flash_args as ESP-IDF wrote it: nothing is added by hand."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        # ESP-IDF's order: the app before the partition table.
        (self.folder / "flash_args").write_text(
            "--flash_mode dio --flash_freq 80m --flash_size 16MB\n0x0 bootloader/bootloader.bin\n"
            "0x20000 Project.bin\n0x10000 partition_table/partition-table.bin\n0x17000 ota_data_initial.bin\n"
            "0x820000 storage.bin\n"
        )
        (self.folder / "flasher_args.json").write_text(
            json.dumps(
                {
                    "flash_settings": {"flash_mode": "dio", "flash_size": "16MB", "flash_freq": "80m"},
                    "app": {"offset": "0x20000", "file": "Project.bin", "encrypted": "false"},
                }
            )
        )

    def test_the_files_are_the_ones_flash_args_lists(self):
        files, app = check.flash_layout(self.folder)
        self.assertEqual(
            files,
            [
                (0x0, "bootloader/bootloader.bin"),
                (0x10000, "partition_table/partition-table.bin"),
                (0x17000, "ota_data_initial.bin"),
                (0x20000, "Project.bin"),
                (0x820000, "storage.bin"),
            ],
        )
        self.assertEqual(app, (0x20000, "Project.bin"))  # the app, not the highest offset

    def test_a_flash_args_without_the_bootloader_gives_no_bootloader(self):
        text = (self.folder / "flash_args").read_text().replace("0x0 bootloader/bootloader.bin\n", "")
        (self.folder / "flash_args").write_text(text)
        files, _ = check.flash_layout(self.folder)
        self.assertNotIn(0x0, dict(files))

    def test_the_flash_size_comes_from_the_sdkconfig_not_from_keep(self):
        # A Secure Boot build writes --flash_size keep into flash_args and flasher_args.json.
        (self.folder / "sdkconfig").write_text('# comment\nCONFIG_ESPTOOLPY_FLASHSIZE="16MB"\n')
        self.assertEqual(check.flash_size(self.folder), "16MB")

    def test_flash_args_arguments_keep_the_options_and_make_the_paths_absolute(self):
        arguments = check.flash_args_arguments(self.folder)
        self.assertEqual(
            arguments[:6], ["--flash_mode", "dio", "--flash_freq", "80m", "--flash_size", "16MB"]
        )
        self.assertEqual(
            arguments[6:10],
            [
                "0x0",
                str(self.folder / "bootloader/bootloader.bin"),
                "0x10000",
                str(self.folder / "partition_table/partition-table.bin"),
            ],
        )
        self.assertEqual(len(arguments), 6 + 2 * 5)
        # What qemu_efuse.py passes on: no @file, no short option, no port.
        self.assertIsNone(qemu_efuse.forbidden_argument(["write_flash", *arguments]))


class CheckWrittenTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        (self.folder / "a.bin").write_bytes(b"\x01" * 16)
        (self.folder / "b.bin").write_bytes(b"\x02" * 8)
        self.files = [(0x0, "a.bin"), (0x20, "b.bin")]

    def test_images_in_place_pass(self):
        (self.folder / "flash.bin").write_bytes(b"\x01" * 16 + b"\xff" * 16 + b"\x02" * 8 + b"\xff" * 8)
        check.check_written(self.folder / "flash.bin", self.folder, self.files)

    def test_a_changed_byte_fails(self):
        # Such as a flash size byte that esptool rewrote in a bootloader header.
        flash = b"\x01\x01\x01\x09" + b"\x01" * 12 + b"\xff" * 16 + b"\x02" * 8
        (self.folder / "flash.bin").write_bytes(flash)
        with self.assertRaisesRegex(qemu_efuse.RunError, "does not hold a.bin at 0x0"):
            check.check_written(self.folder / "flash.bin", self.folder, self.files)


class AppVersionTest(unittest.TestCase):
    def test_the_version_is_read_from_the_startup_log(self):
        log = (
            "I (31) app_init: Project name:     Project\r\n"
            "I (31) app_init: App version:      0.0.0-dev+357c6fa\r\nI (32) app_init: Compile time: x\r\n"
        )
        self.assertEqual(check.app_version(log), "0.0.0-dev+357c6fa")

    def test_no_version_line_gives_none(self):
        self.assertIsNone(check.app_version("ESP-ROM:esp32s3-20210327\r\nrst:0x1 (POWERON)\r\n"))


if __name__ == "__main__":
    unittest.main()
