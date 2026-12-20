"""Tests for scripts/checks/check_sdkconfig.py (the sdkconfig drift check).

The command-line tests run the script with a small stand-in for ESP-IDF's kconfgen, so they need no ESP-IDF.
The stand-in merges the --defaults files in order, drops CONFIG_FAKE_DROP_* keys (an option whose
dependencies are off), writes CONFIG_FAKE_OLD_<X> as CONFIG_FAKE_NEW_<X> with the old name in the
deprecated block (a renamed option), and prints kconfgen's "unknown kconfig symbol" warning for
CONFIG_FAKE_UNKNOWN_* keys (an option that does not exist).

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_sdkconfig.py"
sys.path.insert(0, str(REPO_ROOT / "scripts" / "checks"))

import check_sdkconfig as check  # noqa: E402

FAKE_KCONFGEN = textwrap.dedent(
    """
    import sys

    args = sys.argv[1:]
    defaults, output = [], None
    i = 0
    while i < len(args):
        if args[i] == "--defaults":
            defaults.append(args[i + 1])
            i += 2
        elif args[i] == "--output":
            if args[i + 1] == "config":
                output = args[i + 2]
            i += 3
        elif args[i] in ("--config", "--kconfig"):
            i += 2
        elif args[i] == "--fail":
            sys.exit("generator failed on purpose")
        else:
            i += 1

    values = {}
    for path in defaults:
        for line in open(path):
            line = line.strip()
            if line.startswith("CONFIG_") and "=" in line:
                key, value = line.split("=", 1)
                if key.startswith("CONFIG_FAKE_UNKNOWN_"):
                    print(f"warning: unknown kconfig symbol '{key[7:]}' assigned to '{value}' in {path}")
                    continue
                values[key] = value

    body, deprecated = [], []
    for key, value in values.items():
        if key.startswith("CONFIG_FAKE_DROP_"):
            continue
        if key.startswith("CONFIG_FAKE_OLD_"):
            deprecated.append(f"{key}={value}")
            key = key.replace("CONFIG_FAKE_OLD_", "CONFIG_FAKE_NEW_")
        body.append(f"# {key} is not set" if value == "n" else f"{key}={value}")

    with open(output, "w") as handle:
        handle.write("# Automatically generated file. DO NOT EDIT.\\n")
        handle.write("\\n".join(body) + "\\n")
        if deprecated:
            handle.write("\\n# Deprecated options for backward compatibility\\n")
            handle.write("\\n".join(deprecated) + "\\n")
            handle.write("# End of deprecated options\\n")
    """
)

DEFAULTS = """\
CONFIG_PARTITION_TABLE_OFFSET=0x10000
CONFIG_FREERTOS_HZ=100
CONFIG_LOG_COLORS=y
"""

BOARD = """\
CONFIG_IDF_TARGET="esp32s3"
CONFIG_ESPTOOLPY_FLASHSIZE="16MB"
CONFIG_ESPTOOLPY_FLASHSIZE_16MB=y
"""


class ParseTests(unittest.TestCase):
    def test_assignments_and_not_set_lines(self):
        text = 'CONFIG_A=y\n# CONFIG_B is not set\nCONFIG_C="text"\n# A comment\nCONFIG_D=0x10\n'
        self.assertEqual(
            check.parse_config(text),
            {"CONFIG_A": "y", "CONFIG_B": "n", "CONFIG_C": '"text"', "CONFIG_D": "0x10"},
        )

    def test_later_line_wins(self):
        self.assertEqual(check.parse_config("CONFIG_A=1\nCONFIG_A=2\n"), {"CONFIG_A": "2"})

    def test_stops_at_the_deprecated_block_when_asked(self):
        text = f"CONFIG_A=y\n{check.DEPRECATED_MARKER}\nCONFIG_OLD_A=y\n"
        self.assertEqual(check.parse_config(text, stop_at_deprecated=True), {"CONFIG_A": "y"})
        self.assertEqual(check.parse_config(text), {"CONFIG_A": "y", "CONFIG_OLD_A": "y"})

    def test_numbers_compare_by_value(self):
        self.assertEqual(check.normalize("0x010000"), check.normalize("0x10000"))
        self.assertEqual(check.normalize("08"), check.normalize("8"))
        self.assertNotEqual(check.normalize('"8"'), check.normalize("8"))

    def test_board_keys(self):
        for key in [
            "CONFIG_IDF_TARGET",
            "CONFIG_IDF_TARGET_ESP32S3",
            "CONFIG_ESPTOOLPY_FLASHSIZE",
            "CONFIG_ESPTOOLPY_FLASHSIZE_8MB",
        ]:
            with self.subTest(key=key):
                self.assertTrue(check.BOARD_KEYS.match(key))
        for key in ["CONFIG_SPIRAM", "CONFIG_ESPTOOLPY_FLASHMODE", "CONFIG_ESPTOOLPY_FLASHSIZE_UPDATE"]:
            with self.subTest(key=key):
                self.assertFalse(check.BOARD_KEYS.match(key))


class CompareTests(unittest.TestCase):
    def test_drift_reports_changed_missing_and_extra_keys(self):
        expected = {"CONFIG_A": "1", "CONFIG_B": "y", "CONFIG_SAME": "0x10"}
        actual = {"CONFIG_A": "2", "CONFIG_C": "y", "CONFIG_SAME": "0x010"}
        self.assertEqual(
            check.find_drift(expected, actual),
            [("CONFIG_A", "1", "2"), ("CONFIG_B", "y", None), ("CONFIG_C", None, "y")],
        )

    def test_unresolved(self):
        generated = {"CONFIG_A": "y", "CONFIG_B": "n"}
        overlay = {"CONFIG_A": "y", "CONFIG_B": "y", "CONFIG_TYPO": "y", "CONFIG_HIDDEN_OFF": "n"}
        self.assertEqual(
            check.find_unresolved(overlay, generated), [("CONFIG_B", "y", "n"), ("CONFIG_TYPO", "y", None)]
        )

    def test_split_kconfgen_command(self):
        base, chain = check.split_kconfgen_command(
            ["py", "-m", "kconfgen", "--defaults", "a", "--env-file", "e", "--defaults", "b"]
        )
        self.assertEqual(base, ["py", "-m", "kconfgen", "--env-file", "e"])
        self.assertEqual(chain, ["a", "b"])

    def test_split_kconfgen_command_refuses_config_and_output(self):
        for extra in (["--config", "x"], ["--output", "config", "x"]):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                check.split_kconfgen_command(["kconfgen", "--defaults", "a"] + extra)
        with self.assertRaises(ValueError):
            check.split_kconfgen_command(["kconfgen"])


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="check_sdkconfig_test_"))
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)], check=False))
        self.generator = self.tmp / "fake_kconfgen.py"
        self.generator.write_text(FAKE_KCONFGEN)
        self.chain = [self.write("sdkconfig.defaults", DEFAULTS), self.write("board.defaults", BOARD)]

    def write(self, name, text):
        path = self.tmp / name
        path.write_text(text)
        return path

    def generate(self, chain=None):
        """Writes the clean config of the chain to build/sdkconfig, as ESP-IDF would on a fresh build."""
        out = self.tmp / "build" / "sdkconfig"
        out.parent.mkdir(exist_ok=True)
        command = [sys.executable, str(self.generator)]
        for path in chain or self.chain:
            command += ["--defaults", str(path)]
        subprocess.run(command + ["--output", "config", str(out)], check=True, capture_output=True)
        return out

    def run_check(self, sdkconfig, strict=False, chain=None, extra=(), board_file=None):
        command = [sys.executable, str(SCRIPT), "--sdkconfig", str(sdkconfig)]
        if strict:
            command.append("--strict")
        if board_file is not None:
            command += ["--board-file", str(board_file)]
        command += ["--", sys.executable, str(self.generator), *extra]
        for path in chain or self.chain:
            command += ["--defaults", str(path)]
        return subprocess.run(command, capture_output=True, text=True, cwd=self.tmp)

    def edit(self, sdkconfig, old, new):
        text = sdkconfig.read_text()
        self.assertIn(old, text)
        sdkconfig.write_text(text.replace(old, new))

    def test_clean_config_passes(self):
        result = self.run_check(self.generate(), strict=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("matches its overlay chain (2 files)", result.stdout)

    def test_drift_is_one_warning_line_per_key_in_a_dev_build(self):
        sdkconfig = self.generate()
        self.edit(sdkconfig, "CONFIG_FREERTOS_HZ=100", "CONFIG_FREERTOS_HZ=1000")
        self.edit(sdkconfig, "CONFIG_LOG_COLORS=y", "# CONFIG_LOG_COLORS is not set")
        result = self.run_check(sdkconfig)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        warnings = [line for line in result.stdout.splitlines() if line.startswith("WARNING:")]
        self.assertEqual(
            warnings,
            [
                "WARNING: sdkconfig drift: CONFIG_FREERTOS_HZ is 1000, the overlay chain gives 100",
                "WARNING: sdkconfig drift: CONFIG_LOG_COLORS is n, the overlay chain gives y",
            ],
        )
        self.assertNotIn("ERROR", result.stdout)

    def test_drift_fails_in_strict_mode(self):
        sdkconfig = self.generate()
        self.edit(sdkconfig, "CONFIG_FREERTOS_HZ=100", "CONFIG_FREERTOS_HZ=1000")
        result = self.run_check(sdkconfig, strict=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "ERROR: sdkconfig drift: CONFIG_FREERTOS_HZ is 1000, the overlay chain gives 100", result.stdout
        )

    def test_a_key_the_chain_does_not_have_is_drift(self):
        sdkconfig = self.generate()
        sdkconfig.write_text(sdkconfig.read_text() + "CONFIG_EXTRA=y\n")
        result = self.run_check(sdkconfig, strict=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("CONFIG_EXTRA is y, the overlay chain gives not set", result.stdout)

    def test_flash_size_drift_fails_even_in_a_dev_build(self):
        sdkconfig = self.generate()
        self.edit(sdkconfig, 'CONFIG_ESPTOOLPY_FLASHSIZE="16MB"', 'CONFIG_ESPTOOLPY_FLASHSIZE="8MB"')
        result = self.run_check(sdkconfig)
        self.assertEqual(result.returncode, 1)
        self.assertIn('ERROR: sdkconfig drift: CONFIG_ESPTOOLPY_FLASHSIZE is "8MB"', result.stdout)
        self.assertIn("come only from the board file", result.stdout)

    def test_chip_drift_fails_even_in_a_dev_build(self):
        sdkconfig = self.generate()
        self.edit(sdkconfig, 'CONFIG_IDF_TARGET="esp32s3"', 'CONFIG_IDF_TARGET="esp32c3"')
        self.assertEqual(self.run_check(sdkconfig).returncode, 1)

    def test_a_later_overlay_cannot_change_the_flash_size(self):
        self.chain.append(self.write("sdkconfig.test", 'CONFIG_ESPTOOLPY_FLASHSIZE="4MB"\n'))
        sdkconfig = self.generate()
        # The whole chain agrees with the sdkconfig, so only the board file comparison catches it.
        self.assertEqual(self.run_check(sdkconfig, strict=True).returncode, 0)
        result = self.run_check(sdkconfig, board_file=self.chain[1])
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            'ERROR: sdkconfig drift: CONFIG_ESPTOOLPY_FLASHSIZE is "4MB", the board file gives "16MB"',
            result.stdout,
        )

    def test_board_file_comparison_passes_on_a_clean_config(self):
        result = self.run_check(self.generate(), strict=True, board_file=self.chain[1])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_board_file_not_in_the_chain_is_exit_code_2(self):
        result = self.run_check(self.generate(), board_file=self.tmp / "other.defaults")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not in the overlay chain", result.stderr)

    def test_an_unknown_option_is_unresolved_even_when_pinned_to_n(self):
        self.chain.append(self.write("sdkconfig.release", "CONFIG_FAKE_UNKNOWN_GDBSTUB=n\n"))
        sdkconfig = self.generate()
        result = self.run_check(sdkconfig, strict=True)
        self.assertEqual(result.returncode, 1)
        lines = [line for line in result.stdout.splitlines() if line.startswith("ERROR:")]
        self.assertEqual(
            lines,
            [
                "ERROR: sdkconfig UNRESOLVED: CONFIG_FAKE_UNKNOWN_GDBSTUB=n in "
                "sdkconfig.release does not take effect (no such option)"
            ],
        )

    def test_unresolved_key_warns_in_dev_and_fails_in_strict_mode(self):
        release = "CONFIG_FAKE_DROP_GDBSTUB=n\nCONFIG_FAKE_DROP_X=y\n"
        self.chain.append(self.write("sdkconfig.release", release))
        sdkconfig = self.generate()
        dev = self.run_check(sdkconfig)
        self.assertEqual(dev.returncode, 0, dev.stdout + dev.stderr)
        self.assertIn(
            "WARNING: sdkconfig UNRESOLVED: CONFIG_FAKE_DROP_X=y in sdkconfig.release does not "
            "take effect (the generated config has not set)",
            dev.stdout,
        )
        # Setting an absent option to n is in effect, so it is not reported.
        self.assertNotIn("CONFIG_FAKE_DROP_GDBSTUB", dev.stdout)
        self.assertEqual(self.run_check(sdkconfig, strict=True).returncode, 1)

    def test_a_later_overlay_may_override_an_earlier_key(self):
        self.chain.append(self.write("sdkconfig.test", "CONFIG_FREERTOS_HZ=1000\nCONFIG_LOG_COLORS=n\n"))
        result = self.run_check(self.generate(), strict=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_renamed_option_resolves_through_the_deprecated_block(self):
        self.chain.append(self.write("sdkconfig.test", "CONFIG_FAKE_OLD_TASK_WDT=y\n"))
        sdkconfig = self.generate()
        self.assertIn("CONFIG_FAKE_NEW_TASK_WDT=y", sdkconfig.read_text())
        result = self.run_check(sdkconfig, strict=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_deprecated_block_is_not_compared(self):
        sdkconfig = self.generate()
        sdkconfig.write_text(sdkconfig.read_text() + f"\n{check.DEPRECATED_MARKER}\nCONFIG_OLD_NAME=y\n")
        self.assertEqual(self.run_check(sdkconfig, strict=True).returncode, 0)

    def test_a_stale_sdkconfig_after_an_overlay_edit_is_drift(self):
        sdkconfig = self.generate()
        self.chain[0].write_text(DEFAULTS.replace("CONFIG_FREERTOS_HZ=100", "CONFIG_FREERTOS_HZ=250"))
        result = self.run_check(sdkconfig)
        self.assertIn("CONFIG_FREERTOS_HZ is 100, the overlay chain gives 250", result.stdout)

    def test_generator_failure_is_exit_code_2(self):
        result = self.run_check(self.generate(), extra=["--fail"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("kconfgen failed", result.stderr)

    def test_missing_sdkconfig_is_exit_code_2(self):
        result = self.run_check(self.tmp / "build" / "missing")
        self.assertEqual(result.returncode, 2)
        self.assertIn("file not found", result.stderr)

    def test_usage_without_a_generator_command(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--sdkconfig", "x"], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
