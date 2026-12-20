"""Tests for scripts/dev/qemu_efuse.py (emulated eFuses in QEMU).

Three groups. The port guard, the eFuse file decoder and the argument handling need nothing but Python. The
tests that read ESP-IDF's own QEMU description are skipped without an ESP-IDF Python environment, and the
tests that start QEMU are skipped without qemu-system-xtensa, espefuse.py and esptool.py. The dev container
and the dev image CI runs in have all of them, so there every test runs.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "dev"))

import qemu_efuse  # noqa: E402

# Tracked files that may name espefuse: the QEMU tool, the release boot check built on it, and their tests.
ESPEFUSE_ALLOWED = {
    "scripts/dev/qemu_efuse.py",
    "scripts/checks/check_release_boot_qemu.py",
    "tests/scripts/test_qemu_efuse.py",
    "tests/scripts/test_check_release_boot_qemu.py",
}

TABLE = """\
# name, block, first bit, bit count, comment
WR_DIS,                    EFUSE_BLK0,   0,  32, [] write protection
RD_DIS,                    EFUSE_BLK0,  32,   7, [] read protection
ENABLE_SECURITY_DOWNLOAD,  EFUSE_BLK0, 133,   1, [] secure download mode
UART_PRINT_CONTROL,        EFUSE_BLK0, 134,   2, [] ROM log {0: "Enable"; 3: "Disable"}
MAC,                       EFUSE_BLK1,  40,   8, [MAC_FACTORY] MAC address
,                          EFUSE_BLK1,  32,   8, [] MAC address
WAFER_VERSION_MINOR_LO,    EFUSE_BLK1, 114,   3, [] minor revision, low bits
KEY0,                      EFUSE_BLK4,   0, 256, [BLOCK_KEY0] key block 0
"""


def idf_available():
    try:
        qemu_efuse.qemu_target()
        qemu_efuse.efuse_fields()
    except qemu_efuse.SetupError:
        return False
    return True


def qemu_available():
    if not idf_available():
        return False
    tools = (qemu_efuse.qemu_target().qemu_prog, "espefuse.py", "esptool.py")
    return all(shutil.which(tool) for tool in tools) and os.path.isfile("/proc/net/tcp")


NEEDS_IDF = unittest.skipUnless(idf_available(), "needs an ESP-IDF Python environment (IDF_PATH)")
NEEDS_QEMU = unittest.skipUnless(qemu_available(), "needs qemu-system-xtensa, espefuse.py and esptool.py")


def free_tcp_port():
    with socket.socket() as probe:
        probe.bind((qemu_efuse.HOST, 0))
        return probe.getsockname()[1]


def run_main(argv):
    """Runs the script's main() and returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = qemu_efuse.main(argv)
        except SystemExit as exit_:  # argparse
            code = exit_.code
    return code, out.getvalue(), err.getvalue()


class PortGuardTest(unittest.TestCase):
    def test_the_port_is_always_the_local_qemu_socket(self):
        self.assertEqual(qemu_efuse.serial_url(5555), "socket://127.0.0.1:5555")

    def test_a_port_that_is_not_a_tcp_port_number_is_refused(self):
        for bad in ("/dev/ttyUSB0", "5555", "COM3", 80, 0, 70000, -1, 5555.0, True, None):
            with self.subTest(port=bad), self.assertRaises(qemu_efuse.SetupError):
                qemu_efuse.serial_url(bad)

    def test_port_arguments_are_refused_in_every_spelling(self):
        refused = [
            ["-p", "/dev/ttyUSB0", "summary"],
            ["-p/dev/ttyUSB0", "summary"],
            ["--port", "/dev/ttyUSB0", "summary"],
            ["--port=/dev/ttyUSB0", "summary"],
            ["--por", "/dev/ttyUSB0", "summary"],
            ["--po=/dev/ttyACM0", "summary"],
            ["--p", "COM3", "summary"],
            ["summary", "/dev/ttyUSB0"],
            ["summary", "COM7"],
            ["summary", "rfc2217://192.168.1.5:4000"],
            ["summary", "socket://192.168.1.5:4000"],
            ["write_flash", "-p", "0x0", "image.bin"],
            # argparse joins short options: -d (espefuse.py) or -t (esptool.py) plus -p <port>.
            ["-dp/dev/ttyUSB0", "burn_efuse", "DIS_USB_JTAG", "1"],
            ["burn_efuse", "DIS_USB_JTAG", "1", "-dp/dev/ttyUSB0"],
            ["-dp", "//dev/ttyUSB0", "summary"],
            ["-dpCOM3", "summary"],
            ["-tp/dev/ttyUSB0", "get_security_info"],
            ["-d", "summary"],
            ["@args.txt"],
            ["write_flash", "@flash_args"],
            ["--path-efuse-file=/dev/ttyUSB0", "summary"],
            ["execute_scripts", "burn.py"],
            # A newline in the value must not hide the option from the check.
            ["--port=\n/../tty", "summary"],
            ["--por=tty\n", "summary"],
            ["--port=x\n", "get_security_info"],
            ["summary\n"],
            # The reset options are this script's.
            ["--after", "hard_reset", "get_security_info"],
            ["--before=default_reset", "summary"],
            # A device behind another spelling of its path.
            ["read_flash", "0", "0x1000", "/./dev/ttyUSB0"],
            ["read_flash", "0", "0x1000", "../../../../../../../../../../dev/ttyUSB0"],
            ["summary", "--file", "/proc/self/root/dev/ttyUSB0"],
            ["--path-efuse-file", "/dev/null", "summary"],
        ]
        for args in refused:
            with self.subTest(args=args):
                self.assertIsNotNone(qemu_efuse.forbidden_argument(args))
                with self.assertRaises(qemu_efuse.SetupError):
                    qemu_efuse.tool_command("espefuse.py", 5555, args)
                with self.assertRaises(qemu_efuse.SetupError):
                    qemu_efuse.tool_command("esptool.py", 5555, args)

    def test_a_link_to_a_device_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            link = os.path.join(folder, "key.bin")
            os.symlink("/dev/null", link)
            self.assertEqual(qemu_efuse.forbidden_argument(["burn_key", "BLOCK_KEY0", link, "USER"]), link)
            plain = os.path.join(folder, "plain.bin")
            Path(plain).write_bytes(b"0")
            self.assertIsNone(qemu_efuse.forbidden_argument(["burn_key", "BLOCK_KEY0", plain, "USER"]))

    def test_a_file_name_with_a_comma_never_reaches_qemu(self):
        with self.assertRaises(qemu_efuse.SetupError):
            qemu_efuse.qemu_command(None, "efuse.bin,readonly=on", None, "file:uart.log", False)

    def test_ordinary_arguments_pass(self):
        allowed = [
            ["summary"],
            ["burn_efuse", "ENABLE_SECURITY_DOWNLOAD", "1"],
            ["get_security_info"],
            ["write_flash", "--flash_size", "16MB", "--no-progress", "0x20000", "build/app.bin"],
            ["burn_key", "BLOCK_KEY0", "keys/digest.bin", "SECURE_BOOT_DIGEST0", "--no-protect-key"],
            ["read_flash", "0", "0x1000", "out.bin"],
            ["--port-filter", "name=USB", "summary"],  # only used when there is no port; harmless
            ["--chip", "esp32s3", "--virt", "summary"],
            ["write_flash", "--flash_mode=dio", "0x1000", "/tmp/build/app.bin"],
        ]
        for args in allowed:
            with self.subTest(args=args):
                self.assertIsNone(qemu_efuse.forbidden_argument(args))

    def test_espefuse_command_line(self):
        command = qemu_efuse.tool_command(
            "espefuse.py", 5555, ["burn_efuse", "ENABLE_SECURITY_DOWNLOAD", "1"]
        )
        self.assertEqual(
            command,
            [
                "espefuse.py",
                "--chip",
                "esp32s3",
                "--port",
                "socket://127.0.0.1:5555",
                "--before",
                "no_reset",
                "--do-not-confirm",
                "burn_efuse",
                "ENABLE_SECURITY_DOWNLOAD",
                "1",
            ],
        )
        self.assertNotIn("--after", command)  # espefuse.py has no --after; passing it is a parse error

    def test_esptool_command_line(self):
        command = qemu_efuse.tool_command("esptool.py", 6000, ["get_security_info"])
        self.assertEqual(
            command,
            [
                "esptool.py",
                "--chip",
                "esp32s3",
                "--port",
                "socket://127.0.0.1:6000",
                "--before",
                "no_reset",
                "--after",
                "no_reset",
                "--no-stub",
                "get_security_info",
            ],
        )

    def test_exactly_one_port_reaches_the_tool(self):
        for tool in ("espefuse.py", "esptool.py"):
            command = qemu_efuse.tool_command(tool, 5555, ["summary"])
            self.assertEqual(command.count("--port"), 1)
            self.assertEqual(command[command.index("--port") + 1], "socket://127.0.0.1:5555")

    def test_port_variables_are_removed_from_the_tool_environment(self):
        env = qemu_efuse.tool_environment(
            {
                "PATH": "/usr/bin",
                "IDF_PATH": "/opt/esp/idf",
                "ESPTOOL_PORT": "/dev/ttyUSB0",
                "ESPTOOL_BEFORE": "default_reset",
                "ESPTOOL_CHIP": "esp32",
                "ESPPORT": "/dev/ttyACM0",
                "ESPBAUD": "921600",
            }
        )
        self.assertEqual(env, {"PATH": "/usr/bin", "IDF_PATH": "/opt/esp/idf"})

    def test_no_command_has_a_port_option(self):
        with tempfile.TemporaryDirectory() as folder:
            efuse = os.path.join(folder, "efuse.bin")
            for command in ("summary", "burn", "start", "reset", "espefuse", "esptool"):
                for option in ("--port", "-p"):
                    with self.subTest(command=command, option=option):
                        with mock.patch.object(subprocess, "Popen") as popen:
                            code, _, _ = run_main([command, "--efuse", efuse, option, "/dev/ttyUSB0"])
                        self.assertEqual(code, 2)
                        popen.assert_not_called()

    def test_a_passed_on_port_is_refused_before_anything_starts(self):
        cases = [
            (["espefuse", "--", "--port", "/dev/ttyUSB0", "burn_efuse", "DIS_USB_JTAG", "1"], "--port"),
            (["esptool", "--", "--port", "/dev/ttyUSB0", "write_flash", "0x0", "a.bin"], "--port"),
            (["espefuse", "--", "-dp/dev/ttyUSB0", "burn_efuse", "DIS_USB_JTAG", "1"], "-dp/dev/ttyUSB0"),
            (["esptool", "--", "@args.txt"], "@args.txt"),
            (["burn", "--", "-dp/dev/ttyUSB0", "-d", "DIS_USB_JTAG", "1"], "-dp/dev/ttyUSB0"),
        ]
        with tempfile.TemporaryDirectory() as folder:
            efuse = os.path.join(folder, "efuse.bin")
            for argv, refused in cases:
                with self.subTest(argv=argv):
                    with (
                        mock.patch.object(subprocess, "Popen") as popen,
                        mock.patch.object(subprocess, "run") as run,
                    ):
                        code, _, err = run_main([argv[0], "--efuse", efuse, *argv[1:]])
                    self.assertEqual(code, 2)
                    self.assertIn(f"Refused argument {refused!r}", err)
                    popen.assert_not_called()
                    run.assert_not_called()


class ListenerOwnerTest(unittest.TestCase):
    """listener_is_ours() against a made-up /proc."""

    HEADER = (
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode"
    )

    def setUp(self):
        self.proc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.proc)
        os.makedirs(os.path.join(self.proc, "net"))

    def tcp_table(self, *rows):
        lines = [self.HEADER]
        for number, (address, state, inode) in enumerate(rows):
            lines.append(
                f"   {number}: {address} 00000000:0000 {state} 00000000:00000000 00:00000000 "
                f"00000000  1000        0 {inode} 1 0000000000000000 100 0 0 10 0"
            )
        with open(os.path.join(self.proc, "net", "tcp"), "w", encoding="ascii") as handle:
            handle.write("\n".join(lines) + "\n")

    def process(self, pid, *inodes):
        fd_dir = os.path.join(self.proc, str(pid), "fd")
        os.makedirs(fd_dir)
        os.symlink("/dev/null", os.path.join(fd_dir, "0"))
        for number, inode in enumerate(inodes, start=3):
            os.symlink(f"socket:[{inode}]", os.path.join(fd_dir, str(number)))

    def test_no_listener_yet(self):
        self.tcp_table(("0100007F:0CEA", "0A", 111))  # another port
        self.process(42, 222)
        self.assertFalse(qemu_efuse.listener_is_ours(42, 5555, self.proc))

    def test_listener_of_our_qemu(self):
        self.tcp_table(("0100007F:15B3", "0A", 222), ("0100007F:15B3", "01", 333))  # 0x15B3 = 5555
        self.process(42, 222)
        self.assertTrue(qemu_efuse.listener_is_ours(42, 5555, self.proc))

    def test_listener_of_another_process_is_refused(self):
        self.tcp_table(("0100007F:15B3", "0A", 999))
        self.process(42, 222)
        with self.assertRaises(qemu_efuse.RunError):
            qemu_efuse.listener_is_ours(42, 5555, self.proc)

    def test_a_second_foreign_listener_is_refused_even_next_to_ours(self):
        self.tcp_table(("0100007F:15B3", "0A", 222), ("00000000:15B3", "0A", 999))
        self.process(42, 222)
        with self.assertRaises(qemu_efuse.RunError):
            qemu_efuse.listener_is_ours(42, 5555, self.proc)

    def test_a_process_that_is_gone_owns_nothing(self):
        self.tcp_table(("0100007F:15B3", "0A", 222))
        with self.assertRaises(qemu_efuse.RunError):
            qemu_efuse.listener_is_ours(42, 5555, self.proc)

    def test_without_proc_the_check_refuses(self):
        with self.assertRaises(qemu_efuse.SetupError):
            qemu_efuse.listener_is_ours(42, 5555, os.path.join(self.proc, "missing"))


class DecodeTest(unittest.TestCase):
    def setUp(self):
        self.fields = qemu_efuse.parse_efuse_table(TABLE)

    def test_table_rows_and_continuation_rows(self):
        self.assertEqual(self.fields["ENABLE_SECURITY_DOWNLOAD"], [(0, 133, 1)])
        self.assertEqual(self.fields["MAC"], [(1, 40, 8), (1, 32, 8)])
        self.assertNotIn("", self.fields)

    def test_fields_are_read_from_their_block_and_bit(self):
        image = bytearray(1024)
        image[16] |= 1 << 5  # block 0, bit 133
        image[16] |= 0b11 << 6  # block 0, bits 134 and 135
        image[24 + 14] = 0x0C  # block 1 starts at byte 24: bits 114 and 115
        image[24 + 5] = 0xAB  # block 1, bits 40 to 47
        image[24 + 4] = 0xCD  # block 1, bits 32 to 39
        image[112:144] = bytes(range(32))  # block 4 starts after 6 + 6 + 8 + 8 words
        values = qemu_efuse.decode_efuses(bytes(image), self.fields)
        self.assertEqual(values["ENABLE_SECURITY_DOWNLOAD"], 1)
        self.assertEqual(values["UART_PRINT_CONTROL"], 3)
        self.assertEqual(values["WAFER_VERSION_MINOR_LO"], 3)
        self.assertEqual(values["MAC"], 0xCDAB)  # the first row holds the lowest bits
        self.assertEqual(values["KEY0"], int.from_bytes(bytes(range(32)), "little"))
        self.assertNotIn("WR_DIS", values)  # zero fields are left out

    def test_named_fields_are_returned_even_when_zero(self):
        values = qemu_efuse.decode_efuses(bytes(1024), self.fields, ["RD_DIS"])
        self.assertEqual(values, {"RD_DIS": 0})

    def test_an_unknown_field_name_is_an_error(self):
        with self.assertRaises(qemu_efuse.SetupError):
            qemu_efuse.decode_efuses(bytes(1024), self.fields, ["NO_SUCH_FUSE"])

    def test_security_flags(self):
        output = "Security Information:\n=====================\nFlags: 0x000006b5 (0b11010110101)\n"
        flags = qemu_efuse.parse_security_flags(output)
        self.assertEqual(flags, 0x6B5)
        self.assertEqual(
            qemu_efuse.security_flag_names(flags),
            [
                "SECURE_BOOT_EN",
                "SECURE_DOWNLOAD_ENABLE",
                "SECURE_BOOT_KEY_REVOKE1",
                "SECURE_BOOT_KEY_REVOKE2",
                "HARD_DIS_JTAG",
                "DIS_DOWNLOAD_DCACHE",
                "DIS_DOWNLOAD_ICACHE",
            ],
        )
        self.assertIsNone(qemu_efuse.parse_security_flags("A fatal error occurred"))


class RepositoryTest(unittest.TestCase):
    def test_only_the_qemu_scripts_use_espefuse(self):
        """No other script, hook or workflow can burn an eFuse: none of them names espefuse at all."""
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, text=True)
        if listed.returncode != 0:
            self.skipTest("not a git checkout")
        offenders = []
        for name in listed.stdout.split("\0"):
            if not name.endswith(
                (".py", ".sh", ".yml", ".yaml", ".cmake", "CMakeLists.txt")
            ) and not name.startswith(".githooks/"):
                continue
            path = REPO_ROOT / name
            if not path.is_file() or name in ESPEFUSE_ALLOWED:
                continue
            if "espefuse" in path.read_text(encoding="utf-8", errors="replace"):
                offenders.append(name)
        self.assertEqual(
            offenders, [], "espefuse belongs only in the QEMU scripts, which take no serial port"
        )


@NEEDS_IDF
class IdfFilesTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)

    def test_create_efuse_writes_the_default_image_of_esp_idf(self):
        path = os.path.join(self.folder, "efuse.bin")
        code, out, _ = run_main(["create-efuse", path])
        self.assertEqual(code, 0, out)
        image = Path(path).read_bytes()
        self.assertEqual(image, qemu_efuse.qemu_target().default_efuse)
        self.assertEqual(len(image), 1024)
        # A blank chip of revision 0.3: nothing else is set.
        self.assertEqual(
            qemu_efuse.decode_efuses(image, qemu_efuse.efuse_fields()), {"WAFER_VERSION_MINOR_LO": 3}
        )

    def test_create_efuse_keeps_an_existing_file_without_force(self):
        path = os.path.join(self.folder, "efuse.bin")
        Path(path).write_bytes(b"burned")
        code, _, err = run_main(["create-efuse", path])
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        self.assertEqual(Path(path).read_bytes(), b"burned")
        self.assertEqual(run_main(["create-efuse", path, "--force"])[0], 0)

    def test_create_flash_writes_an_erased_image(self):
        path = os.path.join(self.folder, "flash.bin")
        self.assertEqual(run_main(["create-flash", path, "--size-mb", "2"])[0], 0)
        self.assertEqual(Path(path).read_bytes(), b"\xff" * (2 * 1024 * 1024))

    def test_a_file_of_the_wrong_size_is_not_an_efuse_file(self):
        path = os.path.join(self.folder, "efuse.bin")
        Path(path).write_bytes(bytes(100))
        code, _, err = run_main(["dump", "--efuse", path])
        self.assertEqual(code, 2)
        self.assertIn("create-efuse", err)

    def test_the_field_table_of_esp_idf_has_the_fields_the_guide_names(self):
        fields = qemu_efuse.efuse_fields()
        self.assertEqual(fields["ENABLE_SECURITY_DOWNLOAD"], [(0, 133, 1)])
        for name in (
            "SPI_BOOT_CRYPT_CNT",
            "SECURE_BOOT_EN",
            "SECURE_BOOT_KEY_REVOKE1",
            "DIS_PAD_JTAG",
            "DIS_USB_JTAG",
            "SOFT_DIS_JTAG",
            "DIS_DIRECT_BOOT",
            "UART_PRINT_CONTROL",
            "DIS_DOWNLOAD_MANUAL_ENCRYPT",
            "DIS_DOWNLOAD_ICACHE",
            "DIS_DOWNLOAD_DCACHE",
        ):
            self.assertIn(name, fields)

    def test_qemu_command_lines(self):
        target = qemu_efuse.qemu_target()
        download = qemu_efuse.qemu_command(target, "e.bin", None, "tcp:127.0.0.1:5555,server,nowait", True)
        self.assertEqual(download[0], target.qemu_prog)
        self.assertIn("file=e.bin,if=none,format=raw,id=efuse", download)
        self.assertIn("driver=esp32s3.gpio,property=strap_mode,value=0x07", download)
        self.assertEqual(download[-2:], ["-serial", "tcp:127.0.0.1:5555,server,nowait"])
        self.assertFalse(any("if=mtd" in part for part in download))
        normal = qemu_efuse.qemu_command(target, "e.bin", "f.bin", "file:uart.log", False)
        self.assertIn("file=f.bin,if=mtd,format=raw", normal)
        self.assertFalse(any("strap_mode" in part for part in normal))


@NEEDS_QEMU
class QemuTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.port = free_tcp_port()

    def test_secure_download_mode_check(self):
        """The whole check: blank eFuses, burn ENABLE_SECURITY_DOWNLOAD, summary refused, security info
        works."""
        lines = []
        qemu_efuse.check_secure_download(self.folder, self.port, out=lines.append)
        text = "\n".join(lines)
        self.assertIn("[4/5] espefuse.py summary after a restart: refused", text)
        self.assertIn(qemu_efuse.SECURE_DOWNLOAD_REFUSAL, text)
        self.assertIn("Flags 0x4 (SECURE_DOWNLOAD_ENABLE)", text)
        self.assertEqual(lines[-1], "check-secure-download: PASSED")
        image = Path(self.folder, "qemu_efuse.bin").read_bytes()
        self.assertEqual(
            qemu_efuse.decode_efuses(image, qemu_efuse.efuse_fields()),
            {"ENABLE_SECURITY_DOWNLOAD": 1, "WAFER_VERSION_MINOR_LO": 3},
        )

    def test_secure_download_mode_refuses_flash_reads_and_takes_flash_writes(self):
        efuse = os.path.join(self.folder, "efuse.bin")
        flash = os.path.join(self.folder, "flash.bin")
        payload = os.path.join(self.folder, "payload.bin")
        qemu_efuse.create_efuse(efuse)
        qemu_efuse.create_flash(flash, 16)
        Path(payload).write_bytes(bytes(range(256)) * 16)
        code, output = qemu_efuse.run_tool(
            "espefuse.py",
            ["burn_efuse", "ENABLE_SECURITY_DOWNLOAD", "1"],
            efuse,
            tcp_port=self.port,
            capture=True,
        )
        self.assertEqual(code, 0, output)

        code, output = qemu_efuse.run_tool(
            "esptool.py",
            ["read_flash", "0", "0x1000", os.path.join(self.folder, "read.bin")],
            efuse,
            flash,
            self.port,
            capture=True,
        )
        self.assertNotEqual(code, 0, output)
        self.assertIn("not supported in Secure Download Mode", output)

        code, output = qemu_efuse.run_tool(
            "esptool.py",
            ["write_flash", "--flash_size", "16MB", "0x20000", payload],
            efuse,
            flash,
            self.port,
            capture=True,
        )
        self.assertEqual(code, 0, output)
        with open(flash, "rb") as handle:
            handle.seek(0x20000)
            self.assertEqual(handle.read(4096), Path(payload).read_bytes())

    def test_a_port_someone_else_listens_on_is_refused(self):
        efuse = os.path.join(self.folder, "efuse.bin")
        qemu_efuse.create_efuse(efuse)
        with socket.socket() as other:
            other.bind((qemu_efuse.HOST, self.port))
            other.listen(1)
            with mock.patch.object(subprocess, "run") as run:
                with self.assertRaises(qemu_efuse.RunError) as raised:
                    qemu_efuse.run_tool(
                        "espefuse.py",
                        ["burn_efuse", "DIS_USB_JTAG", "1"],
                        efuse,
                        tcp_port=self.port,
                        capture=True,
                    )
            run.assert_not_called()
        self.assertIn("in use", str(raised.exception))
        self.assertEqual(Path(efuse).read_bytes(), qemu_efuse.qemu_target().default_efuse)

    def test_a_second_listener_next_to_a_live_qemu_is_refused(self):
        """QEMU runs and owns its port, and another program listens on the same port: no tool is started."""
        efuse = os.path.join(self.folder, "efuse.bin")
        qemu_efuse.create_efuse(efuse)
        with qemu_efuse.Qemu(efuse, tcp_port=self.port) as qemu:
            self.assertTrue(qemu.owns_listener())
            with socket.socket() as other:
                other.bind(("127.0.0.2", self.port))  # another loopback address, same port
                other.listen(1)
                self.assertIsNone(qemu.process.poll())
                with mock.patch.object(subprocess, "run") as run:
                    with self.assertRaises(qemu_efuse.RunError) as raised:
                        qemu.run("espefuse.py", ["burn_efuse", "DIS_USB_JTAG", "1"], capture=True)
                run.assert_not_called()
            self.assertIn("not this script's QEMU", str(raised.exception))

    def test_a_qemu_that_died_is_refused(self):
        efuse = os.path.join(self.folder, "efuse.bin")
        qemu_efuse.create_efuse(efuse)
        with qemu_efuse.Qemu(efuse, tcp_port=self.port) as qemu:
            qemu.process.kill()
            qemu.process.wait()
            with mock.patch.object(subprocess, "run") as run:
                with self.assertRaises(qemu_efuse.RunError):
                    qemu.run("espefuse.py", ["burn_efuse", "DIS_USB_JTAG", "1"], capture=True)
            run.assert_not_called()

    def test_reset_boots_the_flash_image_and_shows_uart0(self):
        efuse = os.path.join(self.folder, "efuse.bin")
        flash = os.path.join(self.folder, "flash.bin")
        qemu_efuse.create_efuse(efuse)
        qemu_efuse.create_flash(flash, 2)
        output, reason = qemu_efuse.boot(efuse, flash, seconds=20, until="invalid header", echo=False)
        self.assertEqual(reason, "until", output)
        self.assertIn("ESP-ROM:esp32s3", output)


if __name__ == "__main__":
    unittest.main()
