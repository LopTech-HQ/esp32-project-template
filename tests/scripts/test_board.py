"""Tests for scripts/board.py: the parts that need no board.

The port and build folder choice, the sdkconfig comparison, the run-mode choice (here, --device, the RFC 2217
bridge), the image choice, the docker command, the core dump file reading and the monitor log. Nothing here
talks to a board, runs Docker or needs ESP-IDF; the port rule needs pyserial, as the on-target runner does.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import board  # noqa: E402
import dev_image  # noqa: E402

SDKCONFIG = """\
# Espressif IoT Development Framework (ESP-IDF) Project Configuration
CONFIG_IDF_TARGET="esp32s3"
CONFIG_ESPTOOLPY_FLASHSIZE="16MB"
CONFIG_SPIRAM=y
CONFIG_PARTITION_TABLE_OFFSET=0x10000
# CONFIG_SPIRAM_MODE_QUAD is not set
CONFIG_ESP_COREDUMP_DATA_FORMAT_ELF=y
"""

COREDUMP_OFFSET = 0x3000
COREDUMP_SIZE = 0x1000


def partition_entry(kind, subtype, offset, size, label):
    return struct.pack("<2sBBII16sI", b"\xaa\x50", kind, subtype, offset, size, label.encode(), 0)


def partition_table():
    """nvs, factory app and coredump, then the MD5 entry that ends a real table."""
    table = (partition_entry(0x01, 0x02, 0x1000, 0x1000, "nvs")
             + partition_entry(0x00, 0x00, 0x10000, 0x10000, "factory")
             + partition_entry(0x01, 0x03, COREDUMP_OFFSET, COREDUMP_SIZE, "coredump"))
    return table + b"\xeb\xeb" + b"\xff" * 14 + b"\x00" * 16


def make_build(folder, sdkconfig=SDKCONFIG, elf="Project.elf", description=True):
    folder = Path(folder)
    (folder / "partition_table").mkdir(parents=True)
    (folder / "partition_table" / "partition-table.bin").write_bytes(partition_table())
    (folder / "sdkconfig").write_text(sdkconfig)
    if elf:
        (folder / elf).write_bytes(b"\x7fELF")
    if description:
        (folder / "project_description.json").write_text(json.dumps({"app_elf": elf or "missing.elf"}))
    return folder


def port(device, vid, description="USB Single Serial"):
    return SimpleNamespace(device=device, vid=vid, description=description)


CHIP = board.Chip("ESP32-S3", "ESP32-S3 (QFN56) (revision v0.2)", "16MB", "8MB")


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name) / "build"

    def tearDown(self):
        self.temp.cleanup()

    def test_sdkconfig_values_lose_their_quotes_and_unset_options_are_absent(self):
        options = board.parse_sdkconfig(SDKCONFIG)
        self.assertEqual(options["CONFIG_IDF_TARGET"], "esp32s3")
        self.assertEqual(options["CONFIG_SPIRAM"], "y")
        self.assertEqual(options["CONFIG_PARTITION_TABLE_OFFSET"], "0x10000")
        self.assertNotIn("CONFIG_SPIRAM_MODE_QUAD", options)

    def test_the_elf_is_the_one_project_description_names(self):
        make_build(self.folder)
        (self.folder / "other.elf").write_bytes(b"\x7fELF")
        build = board.load_build(self.folder)
        self.assertEqual(build.elf.name, "Project.elf")
        self.assertEqual(build.target, "esp32s3")

    def test_without_project_description_the_only_elf_is_taken(self):
        make_build(self.folder, description=False)
        self.assertEqual(board.load_build(self.folder).elf.name, "Project.elf")

    def test_a_missing_folder_fails_plainly(self):
        with self.assertRaisesRegex(board.SetupError, "No build folder"):
            board.load_build(self.folder)

    def test_a_folder_without_an_elf_fails_plainly(self):
        make_build(self.folder, elf=None, description=False)
        with self.assertRaisesRegex(board.SetupError, "holds no built ELF"):
            board.load_build(self.folder)

    def test_a_folder_without_an_sdkconfig_fails_plainly(self):
        make_build(self.folder)
        (self.folder / "sdkconfig").unlink()
        with self.assertRaisesRegex(board.SetupError, "no sdkconfig"):
            board.load_build(self.folder)

    def test_the_coredump_partition_comes_from_the_built_table(self):
        build = board.load_build(make_build(self.folder))
        self.assertEqual(board.coredump_partition(build), (COREDUMP_OFFSET, COREDUMP_SIZE))

    def test_a_table_without_a_coredump_partition_fails(self):
        table = partition_entry(0x01, 0x02, 0x1000, 0x1000, "nvs") + b"\xff" * 32
        self.assertIsNone(board.find_partition(table, 0x01, 0x03))


class CompareTest(unittest.TestCase):
    def options(self, **changes):
        options = board.parse_sdkconfig(SDKCONFIG)
        options.update(changes)
        return {key: value for key, value in options.items() if value is not None}

    def test_a_matching_board_passes_every_row(self):
        rows = board.compare(CHIP, self.options())
        self.assertEqual([row[0] for row in rows], ["Chip", "Flash", "PSRAM"])
        self.assertTrue(all(row[3] for row in rows))

    def test_another_flash_size_is_a_mismatch(self):
        options = self.options(CONFIG_ESPTOOLPY_FLASHSIZE="8MB")
        rows = dict((row[0], row) for row in board.compare(CHIP, options))
        self.assertFalse(rows["Flash"][3])
        self.assertTrue(rows["Chip"][3])

    def test_another_chip_is_a_mismatch(self):
        rows = dict((row[0], row) for row in board.compare(CHIP, self.options(CONFIG_IDF_TARGET="esp32c3")))
        self.assertFalse(rows["Chip"][3])

    def test_an_unknown_flash_size_is_a_mismatch(self):
        chip = board.Chip("ESP32-S3", "ESP32-S3", None, "8MB")
        rows = dict((row[0], row) for row in board.compare(chip, self.options()))
        self.assertFalse(rows["Flash"][3])
        self.assertEqual(rows["Flash"][1], "unknown")

    def test_in_package_psram_must_be_there_exactly_when_the_build_turns_it_on(self):
        without = board.Chip("ESP32-S3", "ESP32-S3", "16MB", None)
        cases = [(CHIP, "y", True), (without, "y", False), (CHIP, None, False), (without, None, True)]
        for chip, spiram, expected in cases:
            with self.subTest(psram=chip.psram, spiram=spiram):
                rows = dict((row[0], row) for row in board.compare(chip, self.options(CONFIG_SPIRAM=spiram)))
                self.assertEqual(rows["PSRAM"][3], expected)

    def test_the_in_package_psram_size_is_read_from_the_chip_features(self):
        self.assertEqual(board.psram_in_package(["WiFi", "BLE", "Embedded PSRAM 8MB (AP_3v3)"]), "8MB")
        self.assertEqual(board.psram_in_package(["WiFi", "Unknown Embedded PSRAM (AP_3v3)"]), "unknown size")
        self.assertIsNone(board.psram_in_package(["WiFi", "BLE", "Embedded Flash 8MB (GD)"]))

    def test_esptool_chip_names_match_idf_targets(self):
        for name, target in (("ESP32-S3", "esp32s3"), ("ESP32-C3", "esp32c3"), ("ESP32", "esp32")):
            with self.subTest(name=name):
                self.assertEqual(board.target_of(name), target)


class PortTest(unittest.TestCase):
    PORTS = [port("/dev/ttyACM0", 0x1A86), port("/dev/ttyS0", None, "n/a")]

    def test_the_given_port_wins(self):
        self.assertEqual(board.choose_port("/dev/ttyUSB3", {"ESPPORT": "/dev/ttyUSB1"}), "/dev/ttyUSB3")

    def test_espport_comes_next(self):
        self.assertEqual(board.choose_port(None, {"ESPPORT": "/dev/ttyUSB1"}), "/dev/ttyUSB1")

    def test_then_the_only_esp_board_connected(self):
        self.assertEqual(board.choose_port(None, {}, list_ports=lambda: self.PORTS), "/dev/ttyACM0")

    def test_no_board_fails(self):
        with self.assertRaisesRegex(board.SetupError, "No ESP device found"):
            board.choose_port(None, {}, list_ports=lambda: [port("/dev/ttyS0", None)])

    def test_several_boards_fail_outside_a_terminal(self):
        ports = [port("/dev/ttyACM0", 0x1A86), port("/dev/ttyUSB0", 0x10C4)]
        with self.assertRaisesRegex(board.SetupError, "Several ESP devices"):
            board.choose_port(None, {}, list_ports=lambda: ports, interactive=False)

    def test_several_boards_are_asked_about_in_a_terminal(self):
        ports = [port("/dev/ttyACM0", 0x1A86), port("/dev/ttyUSB0", 0x10C4)]
        with contextlib.redirect_stderr(io.StringIO()):
            chosen = board.choose_port(None, {}, list_ports=lambda: ports, interactive=True,
                                       ask=lambda _: "2")
        self.assertEqual(chosen, "/dev/ttyUSB0")


class RunModeTest(unittest.TestCase):
    def test_with_the_tools_here_everything_runs_here(self):
        for system in ("Linux", "Darwin", "Windows"):
            with self.subTest(system=system):
                self.assertEqual(board.run_mode(True, system, False, True), "direct")

    def test_linux_passes_the_port_into_the_container(self):
        self.assertEqual(board.run_mode(False, "Linux", False, True), "device")

    def test_bridge_forces_the_bridge_on_linux(self):
        self.assertEqual(board.run_mode(False, "Linux", True, True), "bridge")

    def test_macos_and_windows_use_the_bridge(self):
        for system in ("Darwin", "Windows"):
            with self.subTest(system=system):
                self.assertEqual(board.run_mode(False, system, False, True), "bridge")

    def test_a_core_dump_file_needs_no_port(self):
        self.assertEqual(board.run_mode(False, "Darwin", True, False), "image")

    def test_the_run_inside_the_container_runs_the_tools_itself(self):
        with mock.patch.object(board.shutil, "which", return_value=None):
            self.assertTrue(board.tools_here({board.DIRECT_ENV: "1"}))
            self.assertFalse(board.tools_here({}))
        with mock.patch.object(board.shutil, "which", return_value="/usr/local/bin/idf.py"):
            self.assertTrue(board.tools_here({}))

    def test_bridge_is_refused_where_the_tools_run_here(self):
        err = io.StringIO()
        with mock.patch.object(board, "tools_here", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=False), contextlib.redirect_stderr(err):
            os.environ.pop(board.DIRECT_ENV, None)
            code = board.main(["info", "--bridge"])
        self.assertEqual(code, 2)
        self.assertIn("--bridge is for the Docker route", err.getvalue())

    def test_erase_takes_no_build_folder(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            board.main(["erase", "--build-dir", "build"])
        self.assertEqual(stop.exception.code, 2)


class ImageTest(unittest.TestCase):
    """The lookup itself is dev_image.find_or_pull (tests/scripts/test_dev_image.py). Here: what the board
    tools make of its answer."""

    def find(self, **patches):
        with mock.patch.object(dev_image, "inputs_are_dirty", return_value=patches.pop("dirty", False)), \
                mock.patch.object(dev_image, "find_or_pull", **patches), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            return board.find_image(Path("/x")), err.getvalue()

    def test_the_image_dev_image_finds_is_used(self):
        self.assertEqual(self.find(return_value="image:tag")[0], "image:tag")

    def test_uncommitted_image_files_are_warned_about(self):
        _, err = self.find(return_value="image:tag", dirty=True)
        self.assertIn("WARNING: .devcontainer/ has uncommitted changes", err)

    def test_none_published_stops_with_the_names_and_what_to_do(self):
        reason = "No dev image is published for this checkout (tag abc). Looked for:\n  ghcr.io/a-dev:abc"
        with self.assertRaises(board.SetupError) as stop:
            self.find(side_effect=dev_image.ImageError("not_published", reason))
        message = str(stop.exception)
        self.assertIn("ghcr.io/a-dev:abc", message)
        self.assertIn("dev_image.py publish", message)
        self.assertIn("dev container", message)

    def test_without_docker_the_other_ways_to_run_the_tools_are_named(self):
        with self.assertRaises(board.SetupError) as stop:
            self.find(side_effect=dev_image.ImageError("docker_missing", "Docker is not installed."))
        self.assertIn("idf.py is not on PATH and Docker is not installed", str(stop.exception))
        self.assertIn("export.sh", str(stop.exception))

    def test_a_failed_pull_says_which_image(self):
        with self.assertRaises(board.SetupError) as stop:
            self.find(side_effect=dev_image.ImageError("pull_failed", "docker pull image:tag failed."))
        self.assertEqual(str(stop.exception), "docker pull image:tag failed.")


class DockerCommandTest(unittest.TestCase):
    ROOT = Path("/home/dev/project")

    def command(self, mode, system="Linux", **kwargs):
        user = (1000, 1000) if system == "Linux" else None
        options = dict(root=self.ROOT, system=system, tty=False, user=user)
        options.update(kwargs)
        return board.docker_command("image:tag", ["info", "--build-dir", "build"], mode, **options)

    def test_the_project_is_mounted_where_the_dev_container_mounts_it(self):
        command = self.command("device", port="/dev/ttyACM0", device_gid=20)
        self.assertIn(f"{self.ROOT}:/workspace/project", command)
        self.assertEqual(command[command.index("-w") + 1], "/workspace/project")
        self.assertIn(f"{board.DIRECT_ENV}=1", command)
        self.assertEqual(command[-6:],
                         ["image:tag", "python3", "scripts/board.py", "info", "--build-dir", "build"])

    def test_linux_passes_the_port_and_its_group_and_runs_as_the_user(self):
        command = self.command("device", port="/dev/ttyACM0", device_gid=20)
        self.assertEqual(command[command.index("--device") + 1], "/dev/ttyACM0:/dev/ttyACM0")
        self.assertEqual(command[command.index("--group-add") + 1], "20")
        self.assertEqual(command[command.index("--user") + 1], "1000:1000")
        self.assertIn("HOME=/tmp", command)
        self.assertNotIn("--network", command)

    def test_a_url_port_on_linux_uses_the_host_network_instead_of_a_device(self):
        command = self.command("device", port="socket://127.0.0.1:5555")
        self.assertNotIn("--device", command)
        self.assertEqual(command[command.index("--network") + 1], "host")

    def test_the_bridge_on_linux_is_reached_on_the_host_network(self):
        command = self.command("bridge")
        self.assertEqual(command[command.index("--network") + 1], "host")
        self.assertNotIn("--device", command)
        self.assertEqual(board.container_port("bridge", "/dev/ttyACM0", "Linux", 4000),
                         "rfc2217://127.0.0.1:4000?ign_set_control")

    def test_the_container_names_the_bridged_port_as_the_host_knows_it(self):
        command = self.command("bridge", port="/dev/ttyACM0")
        self.assertIn(f"{board.PORT_NAME_ENV}=/dev/ttyACM0", command)
        url = "rfc2217://127.0.0.1:4000?ign_set_control"
        self.assertEqual(board.port_name(url, {board.PORT_NAME_ENV: "/dev/ttyACM0"}),
                         f"/dev/ttyACM0 (over {url})")
        self.assertEqual(board.port_name("/dev/ttyACM0", {}), "/dev/ttyACM0")

    def test_the_bridge_on_macos_is_reached_at_host_docker_internal(self):
        command = self.command("bridge", system="Darwin")
        self.assertEqual(command[command.index("--add-host") + 1], "host.docker.internal:host-gateway")
        self.assertNotIn("--user", command)
        self.assertEqual(board.container_port("bridge", "/dev/cu.usbserial-1", "Darwin", 4000),
                         "rfc2217://host.docker.internal:4000?ign_set_control")

    def test_the_container_gets_the_local_utc_offset(self):
        self.assertIn("TZ=LOCAL-01:00", self.command("image", tz="LOCAL-01:00"))
        for gmtoff, expected in ((3600, "LOCAL-01:00"), (-16200, "LOCAL+04:30"), (0, "LOCAL-00:00")):
            now = SimpleNamespace(tm_gmtoff=gmtoff)
            with self.subTest(gmtoff=gmtoff), mock.patch.object(board.time, "localtime", return_value=now):
                self.assertEqual(board.local_timezone(), expected)

    def test_a_terminal_gets_a_tty_in_the_container(self):
        self.assertIn("-t", self.command("image", tty=True))
        self.assertNotIn("-t", self.command("image", tty=False))

    def test_a_file_from_outside_the_project_is_mounted_read_only(self):
        command = self.command("image", mounts=[("/tmp/dump.bin", "/tmp/board-tools-input/dump.bin")])
        self.assertIn("/tmp/dump.bin:/tmp/board-tools-input/dump.bin:ro", command)

    def test_paths_inside_the_project_are_relative(self):
        self.assertEqual(board.inside_project(REPO_ROOT / "build_dev", REPO_ROOT), Path("build_dev"))
        self.assertIsNone(board.inside_project("/somewhere/else", REPO_ROOT))

    def test_erase_in_the_image_gets_no_build_folder(self):
        args = board.build_parser().parse_args(["erase", "--port", "/dev/ttyACM0", "--yes"])
        with mock.patch.object(board, "find_image", return_value="image:tag"), \
                mock.patch.object(board.os.path, "realpath", side_effect=lambda path: path), \
                mock.patch.object(board.os.path, "exists", return_value=True), \
                mock.patch.object(board.os, "stat", return_value=SimpleNamespace(st_gid=20)), \
                mock.patch.object(board.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(board.run_in_image(args, "device"), 0)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("scripts/board.py") + 1:],
                         ["erase", "--yes", "--port", "/dev/ttyACM0"])


class SetupHintTest(unittest.TestCase):
    """A missing tool is named, and the hint points to the README's "Host Tools" section, as check_host.py
    does: a pip command is refused by a Python the system manages (PEP 668)."""

    def test_missing_pyserial_points_to_the_pyserial_section(self):
        with mock.patch.dict(sys.modules, {"serial_runner": None}):
            with self.assertRaises(board.SetupError) as raised:
                board.choose_port(None, {})
        message = str(raised.exception)
        self.assertIn("pyserial is not installed", message)
        self.assertIn("Pass --port", message)
        self.assertIn("README.md > Host Tools > pyserial", message)
        # pyserial comes with esptool on macOS and Windows, and the pyserial section is for Linux only.
        self.assertIn("macOS", message)
        self.assertIn("Windows", message)
        self.assertIn("README.md > Host Tools > esptool", message)
        self.assertNotIn("pip install", message)
        self.assertNotIn("-m pip", message)

    def test_a_bridge_without_esptool_points_to_the_esptool_section(self):
        with mock.patch("importlib.util.find_spec", return_value=None):
            with self.assertRaises(board.SetupError) as raised:
                board.Bridge("/dev/ttyACM0").__enter__()
        message = str(raised.exception)
        self.assertIn(f"The bridge needs esptool for this Python ({sys.executable})", message)
        self.assertIn("README.md > Host Tools > esptool", message)
        # sys.executable is in the message, and a path such as a pipx venv has "pip" in it.
        self.assertNotIn("pip install", message)
        self.assertNotIn("-m pip", message)

    def test_the_hint_does_not_trip_on_a_python_path_that_holds_pip(self):
        with mock.patch("importlib.util.find_spec", return_value=None):
            with mock.patch.object(sys, "executable", "/home/me/.local/pipx/venvs/tool/bin/python"):
                with self.assertRaises(board.SetupError) as raised:
                    board.Bridge("/dev/ttyACM0").__enter__()
        self.assertIn("/home/me/.local/pipx/venvs/tool/bin/python", str(raised.exception))
        self.assertNotIn("-m pip", str(raised.exception))

    def bridge_message(self, system):
        """The error of a bridge on a host where esptool's server cannot be imported."""
        with mock.patch("importlib.util.find_spec", return_value=None):
            with mock.patch("platform.system", return_value=system):
                with self.assertRaises(board.SetupError) as raised:
                    board.Bridge("/dev/ttyACM0").__enter__()
        return str(raised.exception)

    def test_a_linux_bridge_without_esptool_leads_to_a_virtualenv(self):
        """pipx does not do, since its venv is not the Python that runs board.py, and Ubuntu 23.04 and later
        refuse a system pip install: the route the README gives on Linux is a virtualenv."""
        message = self.bridge_message("Linux")
        self.assertIn(f"The bridge needs esptool for this Python ({sys.executable})", message)
        self.assertIn("virtualenv", message)
        self.assertIn("python3", message)
        self.assertIn("README.md > Host Tools > esptool", message)
        self.assertNotIn("pip install", message)
        self.assertNotIn("-m pip", message)

    def test_the_macos_and_windows_bridge_hints_are_unchanged(self):
        for system in ("Darwin", "Windows"):
            with self.subTest(system=system):
                self.assertEqual(self.bridge_message(system),
                                 f"The bridge needs esptool for this Python ({sys.executable}). "
                                 "See README.md > Host Tools > esptool")

    def test_the_usage_text_points_to_the_esptool_section(self):
        self.assertIn("README.md > Host Tools > esptool", board.__doc__)
        self.assertNotIn("pip install", board.__doc__)


class BridgeShimTest(unittest.TestCase):
    """The shim makes esptool's RFC 2217 server listen on one address. A stand-in server binds the way the
    real one does, to every interface, and reports the address it got."""

    def test_the_server_listens_on_the_given_address_only(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "esp_rfc2217_server.py").write_text(
                "import socket\n"
                "def main():\n"
                "    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                "    srv.bind(('', 0))\n"
                "    print(srv.getsockname()[0])\n"
            )
            env = dict(os.environ, PYTHONPATH=folder)
            result = subprocess.run([sys.executable, "-c", board.BRIDGE_SHIM, "127.0.0.1", "-p", "0", "COM1"],
                                    capture_output=True, text=True, env=env, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "127.0.0.1")


class CoreDumpFileTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.build = board.load_build(make_build(Path(self.temp.name) / "build"))

    def tearDown(self):
        self.temp.cleanup()

    def flash_image(self, partition):
        image = bytearray(b"\xff" * (COREDUMP_OFFSET + COREDUMP_SIZE + 0x1000))
        image[COREDUMP_OFFSET:COREDUMP_OFFSET + len(partition)] = partition
        path = Path(self.temp.name) / "flash_image.bin"
        path.write_bytes(bytes(image))
        return path

    def test_a_flash_image_gives_the_dump_in_its_coredump_partition(self):
        dump = struct.pack("<I", 24) + b"\x02\x00\x00\x00" + b"D" * 16
        self.assertEqual(board.read_dump_file(self.flash_image(dump), self.build), (dump, "raw"))

    def test_a_flash_image_without_a_dump_stops(self):
        with self.assertRaisesRegex(board.StopError, "the coredump partition is empty"):
            board.read_dump_file(self.flash_image(b""), self.build)

    def test_a_saved_dump_is_read_as_it_is(self):
        raw = Path(self.temp.name) / "dump.bin"
        raw.write_bytes(struct.pack("<I", 24) + b"\x02\x00\x00\x00" + b"D" * 16)
        self.assertEqual(board.read_dump_file(raw, self.build), (raw.read_bytes(), "raw"))
        elf = Path(self.temp.name) / "core.elf"
        elf.write_bytes(b"\x7fELF" + b"\x00" * 60)
        self.assertEqual(board.read_dump_file(elf, self.build), (elf.read_bytes(), "elf"))

    def test_an_erased_partition_read_from_a_board_stops_plainly(self):
        with self.assertRaisesRegex(board.StopError, "No core dump in the board on /dev/ttyACM0"):
            board.dump_from_partition(b"\xff" * COREDUMP_SIZE, "the board on /dev/ttyACM0")


class MonitorLogTest(unittest.TestCase):
    def test_the_log_is_named_by_its_start_time_in_the_build_folder(self):
        path = board.monitor_log_path("build_dev", datetime(2026, 12, 6, 9, 5, 7))
        self.assertEqual(path, Path("build_dev/monitor/20261206-090507.log"))

    def test_the_log_keeps_the_text_without_colours_and_carriage_returns(self):
        out = io.BytesIO()
        log = board.LogWriter(out)
        log.write(b"\x1b[0;32mI (312) App: Application running.\x1b[0m\r\nBacktrace: 0x4200")
        log.write(b"8a5e:0x3fc9b0e0\r\n--- exit ---")
        log.close()
        self.assertEqual(out.getvalue().decode().splitlines(),
                         ["I (312) App: Application running.", "Backtrace: 0x42008a5e:0x3fc9b0e0",
                          "--- exit ---"])

    def test_only_y_or_yes_erases(self):
        for answer, expected in (("y\n", True), ("YES", True), ("", False), ("n", False), (None, False)):
            with self.subTest(answer=answer):
                self.assertEqual(board.confirmed(answer), expected)


if __name__ == "__main__":
    unittest.main()


class EsptoolReadmeTest(unittest.TestCase):
    """Every esptool hint leads to the README's esptool subsection, so it covers Linux for the bridge."""

    @staticmethod
    def esptool_section():
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        start = readme.index("\n### esptool") + 1
        end = readme.find("\n#", start)
        return " ".join(readme[start:end].split())

    def test_the_section_does_not_exclude_linux(self):
        section = self.esptool_section()
        self.assertNotIn("macOS and Windows only", section)
        self.assertIn("**Linux**", section)
        self.assertIn("--bridge", section)

    def test_the_linux_route_is_a_virtualenv_that_runs_board_py(self):
        section = self.esptool_section()
        self.assertIn("python3 -m venv", section)
        self.assertIn("python3 -m pip install esptool", section)
        self.assertIn("/bin/python3 ./scripts/board.py", section)
        self.assertIn("esp_rfc2217_server", section)

    def test_the_section_says_why_pipx_and_the_apt_package_do_not_do(self):
        section = self.esptool_section()
        self.assertIn("pipx", section)
        self.assertIn("apt install esptool", section)

    def test_the_host_table_marks_esptool_on_linux_as_bridge_only(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        row = next(line for line in readme.splitlines() if line.startswith("| esptool |"))
        self.assertNotIn("not needed", row)
        self.assertIn("--bridge", row)
