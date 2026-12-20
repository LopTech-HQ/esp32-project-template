#!/usr/bin/env python3
"""Work with emulated eFuses: an ESP32-S3 in Espressif's QEMU, with its eFuses kept in a file.

For rehearsing eFuse and secure download mode work with no board at risk (docs/security_hardening.md,
"QEMU"). Every command that talks to the chip starts its own QEMU, runs one tool against it and stops it
again: an eFuse change only takes effect after a QEMU restart, and after one tool session the next connection
to the same QEMU fails.

Usage:
  ./scripts/dev/qemu_efuse.py create-efuse <file>                      the default eFuse file: a blank chip
  ./scripts/dev/qemu_efuse.py create-flash <file> [--size-mb 16]       an erased flash image
  ./scripts/dev/qemu_efuse.py summary  --efuse <file>                  espefuse.py summary
  ./scripts/dev/qemu_efuse.py burn     --efuse <file> <NAME> <VALUE> [<NAME> <VALUE> ...]
  ./scripts/dev/qemu_efuse.py espefuse --efuse <file> -- <espefuse.py command and arguments>
  ./scripts/dev/qemu_efuse.py esptool  --efuse <file> [--flash <file>] -- <esptool.py command and arguments>
  ./scripts/dev/qemu_efuse.py dump     --efuse <file> [<NAME> ...]     decode the file itself, without QEMU
  ./scripts/dev/qemu_efuse.py reset    --efuse <file> --flash <file> [--seconds 10] [--until <text>]
  ./scripts/dev/qemu_efuse.py start    --efuse <file> [--flash <file>] QEMU in download mode until Ctrl-C
  ./scripts/dev/qemu_efuse.py check-secure-download [--keep <folder>]

  summary, burn, espefuse, esptool and start run the chip in download mode. reset boots the flash image
  normally and prints what UART0 says. dump works on any eFuse file, also one whose chip is in secure
  download mode, where espefuse.py can no longer read. check-secure-download is the whole secure download
  mode check in one command: it creates an eFuse file, burns ENABLE_SECURITY_DOWNLOAD, and shows that
  espefuse.py summary is refused and get_security_info still works.

  --tcp-port <n>   TCP port on 127.0.0.1 for QEMU's serial port. Default 5555.

QEMU only. This script cannot reach a real board:
  - It takes no serial port. The port is always socket://127.0.0.1:<tcp port> of the QEMU it started itself.
  - Before a tool runs, it checks in /proc that the listener on that TCP port is its own QEMU process, and
    refuses otherwise (also where there is no /proc to check).
  - Among the passed-on arguments, every short option (-p, and clusters such as -dp<port>), every spelling
    of --port, --before and --after, an @file (esptool reads more arguments from it), a control character,
    a URL, a path that leads to a device, and espefuse.py's execute_scripts are refused. Write options in
    their long form. ESPTOOL_* and ESPPORT are removed from the tool's environment.
  One gap is left and is only theory: if QEMU died between that check and the tool's connect, and another
  program took the same TCP port in that moment, the tool would talk to that program.

Needs an ESP-IDF environment with QEMU (the dev container): IDF_PATH, espefuse.py, esptool.py and
qemu-system-xtensa. The default eFuse image, the machine arguments and the download mode strap come from
$IDF_PATH/tools/idf_py_actions/qemu_ext.py, and dump reads the field table from
$IDF_PATH/components/efuse/esp32s3/esp_efuse_table.csv.

Exit code: 0 on success, 1 when a tool, QEMU or a check fails, 2 on a usage or setup error.
"""

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CHIP = "esp32s3"
HOST = "127.0.0.1"
DEFAULT_TCP_PORT = 5555
QEMU_START_TIMEOUT = 15.0
TOOL_TIMEOUT = 180.0
FLASH_SIZES_MB = (2, 4, 8, 16)

# get_security_info flag bits (esptool 4.14.0, esptool/loader.py, get_security_info()).
SECURITY_FLAGS = (
    "SECURE_BOOT_EN",
    "SECURE_BOOT_AGGRESSIVE_REVOKE",
    "SECURE_DOWNLOAD_ENABLE",
    "SECURE_BOOT_KEY_REVOKE0",
    "SECURE_BOOT_KEY_REVOKE1",
    "SECURE_BOOT_KEY_REVOKE2",
    "SOFT_DIS_JTAG",
    "HARD_DIS_JTAG",
    "DIS_USB",
    "DIS_DOWNLOAD_DCACHE",
    "DIS_DOWNLOAD_ICACHE",
)
SECURE_DOWNLOAD_REFUSAL = "Secure Download Mode is enabled. The tool can not read eFuses."

# The eFuse file holds the chip's eFuse blocks one after another, as 32-bit little-endian words: block 0 and
# block 1 have 6 words each, every later block 8.
_BLOCK_WORDS = (6, 6, 8, 8, 8, 8, 8, 8, 8, 8, 8)


class SetupError(Exception):
    """Something this script needs is missing or wrong on this machine (exit code 2)."""


class RunError(Exception):
    """QEMU, a tool or a check failed (exit code 1)."""


# --- The port guard ---


def serial_url(tcp_port):
    """The only serial port this script ever hands to a tool: its own QEMU's socket."""
    if isinstance(tcp_port, bool) or not isinstance(tcp_port, int) or not 1024 <= tcp_port <= 65535:
        raise SetupError(f"--tcp-port {tcp_port!r}: use a TCP port number from 1024 to 65535.")
    return f"socket://{HOST}:{tcp_port}"


# Passed-on tool commands that run code of their own, outside this script's guard.
REFUSED_COMMANDS = ("execute_scripts",)


def forbidden_argument(args):
    """Returns the first passed-on argument that could point the tool away from this script's QEMU, or None.

    esptool.py and espefuse.py take the port as -p or --port, anywhere on the command line, and the last one
    wins. Refused, anywhere in the arguments:
      - a control character (a newline inside a value hides it from a pattern).
      - every short option. argparse joins them (-dp/dev/ttyUSB0 is -d plus -p /dev/ttyUSB0), so no pattern
        for -p alone is safe. Every option has a long form; use it.
      - --port and every prefix argparse accepts for it (--por, --po, --p), whatever the value.
      - --before and --after: this script sets both (no reset), and esptool.py's reset code can run a
        sequence from an esptool.cfg in the working directory.
      - @file: esptool.py replaces it with arguments read from the file.
      - a COM port or a URL, and a path that leads to a device: anything under /dev, and any character or
        block device behind a link or a relative path.
      - espefuse.py execute_scripts, which runs Python files of its own.
    """
    for arg in args:
        if any(ord(character) < 32 or ord(character) == 127 for character in arg):
            return arg
        if arg.startswith("-") and not arg.startswith("--"):
            return arg
        if arg.startswith("@") or arg in REFUSED_COMMANDS:
            return arg
        name, _, value = arg.partition("=")
        if name.startswith("--"):
            if len(name) > 2 and "--port".startswith(name):
                return arg
            if name in ("--before", "--after"):
                return arg
        for text in (arg, value):
            if text and (re.match(r"(?i)(com\d+$|[a-z0-9+]+://)", text) or _is_device_path(text)):
                return arg
    return None


def _is_device_path(text):
    """True when text, read as a path, leads into /dev or to a character or block device."""
    real = os.path.realpath(text)
    if real == "/dev" or real.startswith("/dev/") or re.match(r"/+dev(/|$)", text):
        return True
    try:
        mode = os.stat(real).st_mode
    except (OSError, ValueError):
        return False
    return stat.S_ISCHR(mode) or stat.S_ISBLK(mode)


def tool_environment(environ=None):
    """The tool's environment, without the variables esptool.py, espefuse.py and idf.py read a port from."""
    source = os.environ if environ is None else environ
    return {
        name: value
        for name, value in source.items()
        if not name.startswith("ESPTOOL_") and name not in ("ESPPORT", "ESPBAUD")
    }


def tool_command(tool, tcp_port, args):
    """The full command line for esptool.py or espefuse.py against this script's QEMU."""
    bad = forbidden_argument(args)
    if bad is not None:
        raise SetupError(
            f"Refused argument {bad!r}: this script only talks to its own QEMU ({serial_url(tcp_port)}). It "
            "takes no serial port, device, URL, @file or short option (write options in their long form)."
        )
    command = [tool, "--chip", CHIP, "--port", serial_url(tcp_port), "--before", "no_reset"]
    if tool == "esptool.py":
        # QEMU has no reset lines, and the ROM in secure download mode does not run the flasher stub.
        command += ["--after", "no_reset", "--no-stub"]
    else:
        # espefuse.py has no --after option. Nothing here is a real chip, so burns need no typed confirmation.
        command += ["--do-not-confirm"]
    return command + list(args)


def listening_inodes(tcp_port, proc_root="/proc"):
    """Socket inodes of every listener on <tcp_port>, as (inode, address) pairs, from /proc/net/tcp*."""
    found = []
    for name in ("tcp", "tcp6"):
        try:
            with open(os.path.join(proc_root, "net", name), encoding="ascii") as handle:
                lines = handle.read().splitlines()[1:]
        except OSError:
            if name == "tcp":
                raise SetupError(
                    f"Cannot read {proc_root}/net/tcp, so the QEMU listener cannot be checked. This script "
                    "runs on Linux only (the dev container)."
                ) from None
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 10 or fields[3] != "0A":  # 0A: TCP_LISTEN
                continue
            address, _, port = fields[1].rpartition(":")
            if int(port, 16) == tcp_port:
                found.append((fields[9], address))
    return found


def process_socket_inodes(pid, proc_root="/proc"):
    """Socket inodes the process holds open."""
    inodes = set()
    fd_dir = os.path.join(proc_root, str(pid), "fd")
    try:
        names = os.listdir(fd_dir)
    except OSError:
        return inodes
    for name in names:
        try:
            target = os.readlink(os.path.join(fd_dir, name))
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            inodes.add(target[len("socket:[") : -1])
    return inodes


def listener_is_ours(pid, tcp_port, proc_root="/proc"):
    """True only when <tcp_port> has a listener and every listener on it belongs to process <pid>.

    Raises RunError when another process listens on the port: a tool pointed there could reach anything.
    """
    listeners = listening_inodes(tcp_port, proc_root)
    if not listeners:
        return False
    ours = process_socket_inodes(pid, proc_root)
    foreign = [address for inode, address in listeners if inode not in ours]
    if foreign:
        raise RunError(
            f"TCP port {tcp_port} has a listener that is not this script's QEMU. Refusing to run a tool "
            "against it. Stop the other program or pick another port with --tcp-port."
        )
    return True


# --- ESP-IDF pieces ---


def qemu_target():
    """ESP-IDF's own QEMU description of the chip: default eFuse image, machine arguments, download strap."""
    idf_path = os.environ.get("IDF_PATH")
    if not idf_path:
        raise SetupError("IDF_PATH is not set. Source ESP-IDF's export.sh or run inside the dev container.")
    tools = os.path.join(idf_path, "tools")
    sys.path.insert(0, tools)
    try:
        from idf_py_actions.qemu_ext import QEMU_TARGETS
    except Exception as error:
        raise SetupError(
            f"Cannot load {tools}/idf_py_actions/qemu_ext.py ({error}). Run this script with the ESP-IDF "
            "Python environment: source export.sh or use the dev container."
        ) from None
    finally:
        sys.path.remove(tools)
    return QEMU_TARGETS[CHIP]


def find_tool(name):
    path = shutil.which(name)
    if path is None:
        raise SetupError(f"{name} not found. Source ESP-IDF's export.sh or run inside the dev container.")
    return path


def efuse_fields():
    """Field name -> list of (block, first bit, bit count), from ESP-IDF's eFuse table for the chip."""
    idf_path = os.environ.get("IDF_PATH")
    if not idf_path:
        raise SetupError("IDF_PATH is not set. Source ESP-IDF's export.sh or run inside the dev container.")
    table = Path(idf_path) / "components" / "efuse" / CHIP / "esp_efuse_table.csv"
    try:
        text = table.read_text(encoding="utf-8")
    except OSError as error:
        raise SetupError(f"Cannot read {table}: {error}") from None
    return parse_efuse_table(text)


def parse_efuse_table(text):
    """Parses esp_efuse_table.csv. A row with an empty name continues the field above it."""
    fields = {}
    current = None
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        columns = [column.strip() for column in line.split(",")]
        if len(columns) < 4 or not columns[1].startswith("EFUSE_BLK"):
            continue
        name = columns[0] or current
        if name is None:
            continue
        current = name
        block = int(columns[1][len("EFUSE_BLK") :])
        fields.setdefault(name, []).append((block, int(columns[2]), int(columns[3])))
    return fields


def read_field(image, parts):
    """Value of one eFuse field in an eFuse file image. The first part holds the lowest bits."""
    value = 0
    shift = 0
    for block, first_bit, count in parts:
        offset = 4 * sum(_BLOCK_WORDS[:block])
        size = 4 * _BLOCK_WORDS[block]
        block_value = int.from_bytes(image[offset : offset + size], "little")
        value |= ((block_value >> first_bit) & ((1 << count) - 1)) << shift
        shift += count
    return value


def decode_efuses(image, fields, names=None):
    """Returns {field: value}: the named fields, or without names every field that is not zero."""
    if names:
        unknown = [name for name in names if name not in fields]
        if unknown:
            raise SetupError(f"Unknown eFuse field(s): {', '.join(unknown)}. Names: esp_efuse_table.csv.")
        return {name: read_field(image, fields[name]) for name in names}
    values = {name: read_field(image, parts) for name, parts in fields.items()}
    return {name: value for name, value in values.items() if value}


def security_flag_names(flags):
    return [name for bit, name in enumerate(SECURITY_FLAGS) if flags & (1 << bit)]


def parse_security_flags(output):
    """The Flags value from esptool.py get_security_info output, or None."""
    match = re.search(r"Flags:\s*(0x[0-9a-fA-F]+)", output)
    return int(match.group(1), 16) if match else None


# --- Files ---


def read_efuse_file(path):
    expected = len(qemu_target().default_efuse)
    try:
        image = Path(path).read_bytes()
    except OSError as error:
        raise SetupError(f"Cannot read the eFuse file {path}: {error}") from None
    if len(image) != expected:
        raise SetupError(
            f"{path} is {len(image)} bytes; an {CHIP} eFuse file is {expected}. "
            "Create one with: qemu_efuse.py create-efuse <file>"
        )
    return image


def create_file(path, content, force):
    path = Path(path)
    if path.exists() and not force:
        raise SetupError(f"{path} exists. Pass --force to overwrite it.")
    path.write_bytes(content)


def create_efuse(path, force=False):
    create_file(path, qemu_target().default_efuse, force)


def create_flash(path, size_mb=16, force=False):
    if size_mb not in FLASH_SIZES_MB:
        raise SetupError(f"--size-mb {size_mb}: QEMU takes a flash image of 2, 4, 8 or 16 MB.")
    create_file(path, b"\xff" * (size_mb * 1024 * 1024), force)


# --- QEMU ---


def qemu_command(target, efuse, flash, serial, download):
    """QEMU's command line. serial is a -serial value: the TCP listener, or a file for a normal boot."""
    for path in (efuse, flash):
        # QEMU reads a comma in a -drive value as the start of another drive option.
        if path is not None and "," in str(path):
            raise SetupError(f"{path}: QEMU cannot take a file name with a comma in it.")
    command = [target.qemu_prog, *target.qemu_args.split(), "-display", "none", "-monitor", "none"]
    if flash is not None:
        command += ["-drive", f"file={flash},if=mtd,format=raw"]
    command += [
        "-drive",
        f"file={efuse},if=none,format=raw,id=efuse",
        "-global",
        f"driver=nvram.{CHIP}.efuse,property=drive,value=efuse",
        "-global",
        f"driver=timer.{CHIP}.timg,property=wdt_disable,value=true",
    ]
    if download:
        command += target.boot_mode_arg.split()
    return command + ["-serial", serial]


class Qemu:
    """One QEMU run in download mode, serial on 127.0.0.1:<tcp_port>. Use as a context manager."""

    def __init__(self, efuse, flash=None, tcp_port=DEFAULT_TCP_PORT):
        self.efuse = str(efuse)
        self.flash = None if flash is None else str(flash)
        self.tcp_port = tcp_port
        self.process = None
        self._log = None

    def __enter__(self):
        serial_url(self.tcp_port)
        read_efuse_file(self.efuse)
        if self.flash is not None and not os.path.isfile(self.flash):
            raise SetupError(f"Flash image not found: {self.flash}")
        target = qemu_target()
        find_tool(target.qemu_prog)
        # A listener already there would make QEMU fail a moment later; say it now and plainly.
        if listening_inodes(self.tcp_port):
            raise RunError(
                f"TCP port {self.tcp_port} is in use. Stop the program that holds it (an older "
                "QEMU?) or pick another port with --tcp-port."
            )
        command = qemu_command(
            target, self.efuse, self.flash, f"tcp:{HOST}:{self.tcp_port},server,nowait", download=True
        )
        self._log = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=self._log, stderr=subprocess.STDOUT
        )
        try:
            deadline = time.monotonic() + QEMU_START_TIMEOUT
            while not self.owns_listener():
                if time.monotonic() > deadline:
                    raise RunError(
                        f"QEMU did not open TCP port {self.tcp_port} in "
                        f"{QEMU_START_TIMEOUT:g} s.\n{self.output()}"
                    )
                time.sleep(0.05)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self._log is not None:
            self._log.close()
            self._log = None
        return False

    def output(self):
        if self._log is None:
            return ""
        self._log.seek(0)
        return self._log.read().decode("utf-8", errors="replace")

    def owns_listener(self):
        """True when the TCP port's listener is this QEMU. Raises when QEMU died or the listener is
        foreign."""
        if self.process.poll() is not None:
            raise RunError(f"QEMU exited with code {self.process.returncode}.\n{self.output()}")
        return listener_is_ours(self.process.pid, self.tcp_port)

    def run(self, tool, args, capture=False):
        """Runs esptool.py or espefuse.py against this QEMU. Returns (exit code, output or None)."""
        command = tool_command(tool, self.tcp_port, args)
        command[0] = find_tool(tool)
        if not self.owns_listener():
            raise RunError(f"QEMU no longer listens on TCP port {self.tcp_port}.")
        try:
            result = subprocess.run(
                command,
                env=tool_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture else None,
                stderr=subprocess.STDOUT if capture else None,
                text=True,
                timeout=TOOL_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            raise RunError(f"{tool} did not finish in {TOOL_TIMEOUT:g} s.") from None
        return result.returncode, result.stdout


def run_tool(tool, args, efuse, flash=None, tcp_port=DEFAULT_TCP_PORT, capture=False):
    """One tool run in a QEMU of its own."""
    # Refuse a port argument before anything starts.
    tool_command(tool, tcp_port, args)
    with Qemu(efuse, flash, tcp_port) as qemu:
        return qemu.run(tool, args, capture=capture)


def boot(efuse, flash, seconds=10.0, until=None, echo=True, done=None):
    """Resets the chip into a normal boot of the flash image and collects what UART0 prints.

    Stops after `seconds`, or earlier when `until` shows up in the output or `done()` returns true (checked
    about four times a second). Returns (output, reason), reason being "until", "done", "exit" (QEMU ended
    by itself) or "timeout".
    """
    read_efuse_file(efuse)
    if not os.path.isfile(flash):
        raise SetupError(f"Flash image not found: {flash}")
    target = qemu_target()
    find_tool(target.qemu_prog)
    output = b""
    reason = "timeout"
    with tempfile.TemporaryDirectory(prefix="qemu_efuse.") as folder:
        # UART0 goes to a file: with stdin closed, QEMU's stdio serial port prints nothing.
        uart_log = os.path.join(folder, "uart0.log")
        command = qemu_command(target, efuse, flash, f"file:{uart_log}", download=False)
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )

        def collect():
            nonlocal output
            try:
                with open(uart_log, "rb") as handle:
                    handle.seek(len(output))
                    data = handle.read()
            except OSError:
                return
            output += data
            if echo and data:
                sys.stdout.write(data.decode("utf-8", errors="replace"))
                sys.stdout.flush()

        deadline = time.monotonic() + seconds
        try:
            while time.monotonic() < deadline:
                collect()
                if until is not None and until.encode() in output:
                    reason = "until"
                    break
                if done is not None and done():
                    reason = "done"
                    break
                if process.poll() is not None:
                    reason = "exit"
                    break
                time.sleep(0.25)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            collect()
    return output.decode("utf-8", errors="replace"), reason


# --- Commands ---


def indent(text):
    return "\n".join("    " + line for line in text.strip().splitlines())


def check_secure_download(folder, tcp_port=DEFAULT_TCP_PORT, out=print):
    """Creates an eFuse file in `folder`, burns ENABLE_SECURITY_DOWNLOAD and checks what still works.

    Raises RunError on the first step that does not behave as secure download mode should.
    """
    efuse = Path(folder) / "qemu_efuse.bin"
    create_efuse(efuse, force=True)
    out(f"[1/5] Created the eFuse file {efuse}: a blank {CHIP}, {efuse.stat().st_size} bytes.")

    code, output = run_tool("espefuse.py", ["summary"], efuse, tcp_port=tcp_port, capture=True)
    line = next((line for line in output.splitlines() if "ENABLE_SECURITY_DOWNLOAD" in line), None)
    if code != 0 or line is None or "= False" not in line:
        raise RunError(f"espefuse.py summary on the blank chip failed (exit {code}):\n{output}")
    out("[2/5] espefuse.py summary on the blank chip: works.")
    out(indent(line))

    code, output = run_tool(
        "espefuse.py", ["burn_efuse", "ENABLE_SECURITY_DOWNLOAD", "1"], efuse, tcp_port=tcp_port, capture=True
    )
    if code != 0:
        raise RunError(f"Burning ENABLE_SECURITY_DOWNLOAD failed (exit {code}):\n{output}")
    value = decode_efuses(read_efuse_file(efuse), efuse_fields(), ["ENABLE_SECURITY_DOWNLOAD"])
    if value["ENABLE_SECURITY_DOWNLOAD"] != 1:
        raise RunError(f"The burn reported success, but the eFuse file does not hold the bit:\n{output}")
    out("[3/5] Burned ENABLE_SECURITY_DOWNLOAD = 1 (espefuse.py burn_efuse; the bit is set in the file).")

    code, output = run_tool("espefuse.py", ["summary"], efuse, tcp_port=tcp_port, capture=True)
    if code == 0 or SECURE_DOWNLOAD_REFUSAL not in output:
        raise RunError(
            f"espefuse.py summary should be refused in secure download mode, but got exit {code}:\n{output}"
        )
    out(f"[4/5] espefuse.py summary after a restart: refused, exit {code}.")
    out(indent(next(line for line in output.splitlines() if SECURE_DOWNLOAD_REFUSAL in line)))

    code, output = run_tool("esptool.py", ["get_security_info"], efuse, tcp_port=tcp_port, capture=True)
    flags = parse_security_flags(output)
    if code != 0 or flags is None:
        raise RunError(f"esptool.py get_security_info failed (exit {code}):\n{output}")
    names = security_flag_names(flags)
    if "SECURE_DOWNLOAD_ENABLE" not in names:
        raise RunError(
            f"get_security_info does not report secure download mode (Flags {flags:#x}):\n{output}"
        )
    out(f"[5/5] esptool.py --no-stub get_security_info: works, Flags {flags:#x} ({', '.join(names)}).")
    out(
        indent(output[output.index("Security Information") :] if "Security Information" in output else output)
    )
    out("check-secure-download: PASSED")


def cmd_create_efuse(args):
    create_efuse(args.file, args.force)
    print(f"Created {args.file}: the default {CHIP} eFuse file (a blank chip).")
    return 0


def cmd_create_flash(args):
    create_flash(args.file, args.size_mb, args.force)
    print(f"Created {args.file}: an erased {args.size_mb} MB flash image.")
    return 0


def cmd_summary(args):
    return run_tool("espefuse.py", ["summary"], args.efuse, args.flash, args.tcp_port)[0]


def cmd_burn(args):
    if not args.pairs or len(args.pairs) % 2:
        raise SetupError("burn takes pairs: <NAME> <VALUE> [<NAME> <VALUE> ...]")
    code = run_tool("espefuse.py", ["burn_efuse", *args.pairs], args.efuse, args.flash, args.tcp_port)[0]
    if code == 0:
        print("Burned in the eFuse file. The next command starts a new QEMU, which reads it.")
    return code


def passed_on(args):
    rest = args.args[1:] if args.args[:1] == ["--"] else args.args
    if not rest:
        raise SetupError(
            f"{args.command} needs a command to pass on: {args.command} --efuse <file> -- <args>"
        )
    return rest


def cmd_espefuse(args):
    return run_tool("espefuse.py", passed_on(args), args.efuse, args.flash, args.tcp_port)[0]


def cmd_esptool(args):
    return run_tool("esptool.py", passed_on(args), args.efuse, args.flash, args.tcp_port)[0]


def cmd_dump(args):
    values = decode_efuses(read_efuse_file(args.efuse), efuse_fields(), args.names)
    if not values:
        print("Every eFuse field is zero.")
    for name, value in values.items():
        print(f"{name} = {value:#x}")
    return 0


def cmd_reset(args):
    _, reason = boot(args.efuse, args.flash, args.seconds, args.until)
    print(f"\nStopped QEMU: {reason}.")
    if args.until is not None and reason != "until":
        print(f"'{args.until}' was not seen in {args.seconds:g} s.", file=sys.stderr)
        return 1
    return 0


def cmd_start(args):
    with Qemu(args.efuse, args.flash, args.tcp_port) as qemu:
        print(f"QEMU ({CHIP}) is in download mode on {serial_url(args.tcp_port)}. Ctrl-C stops it.")
        print("Restart it after each tool run: the next connection to the same QEMU fails.")
        try:
            qemu.process.wait()
        except KeyboardInterrupt:
            print("\nStopping QEMU.")
            return 0
        print(qemu.output(), file=sys.stderr)
        return 1


def cmd_check_secure_download(args):
    if args.keep:
        os.makedirs(args.keep, exist_ok=True)
        check_secure_download(args.keep, args.tcp_port)
        return 0
    with tempfile.TemporaryDirectory(prefix="qemu_efuse.") as folder:
        check_secure_download(folder, args.tcp_port)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description="Work with emulated eFuses in QEMU. QEMU only: this script takes no serial port.",
        epilog="Full description: the comment at the top of this file, and docs/security_hardening.md.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    def chip_command(name, handler, help_text, flash_required=False):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--efuse", required=True, metavar="<file>", help="eFuse file (see create-efuse)")
        sub.add_argument(
            "--flash",
            required=flash_required,
            metavar="<file>",
            help="flash image, 2, 4, 8 or 16 MB (see create-flash)",
        )
        sub.add_argument(
            "--tcp-port",
            type=int,
            default=DEFAULT_TCP_PORT,
            metavar="<n>",
            help=f"TCP port on {HOST} for QEMU's serial port (default {DEFAULT_TCP_PORT})",
        )
        sub.set_defaults(handler=handler)
        return sub

    sub = commands.add_parser("create-efuse", help="write the default eFuse file: a blank chip")
    sub.add_argument("file")
    sub.add_argument("--force", action="store_true", help="overwrite an existing file")
    sub.set_defaults(handler=cmd_create_efuse)

    sub = commands.add_parser("create-flash", help="write an erased flash image")
    sub.add_argument("file")
    sub.add_argument("--size-mb", type=int, default=16, choices=FLASH_SIZES_MB)
    sub.add_argument("--force", action="store_true", help="overwrite an existing file")
    sub.set_defaults(handler=cmd_create_flash)

    chip_command("summary", cmd_summary, "espefuse.py summary")
    sub = chip_command("burn", cmd_burn, "espefuse.py burn_efuse <NAME> <VALUE> ...")
    sub.add_argument("pairs", nargs="*", metavar="<NAME> <VALUE>")
    sub = chip_command("espefuse", cmd_espefuse, "any espefuse.py command, after --")
    sub.add_argument("args", nargs=argparse.REMAINDER)
    sub = chip_command("esptool", cmd_esptool, "any esptool.py command, after --")
    sub.add_argument("args", nargs=argparse.REMAINDER)

    sub = commands.add_parser("dump", help="decode the eFuse file itself, without QEMU")
    sub.add_argument("--efuse", required=True, metavar="<file>")
    sub.add_argument("names", nargs="*", metavar="<NAME>", help="fields to print (default: all not zero)")
    sub.set_defaults(handler=cmd_dump)

    sub = chip_command("reset", cmd_reset, "reset into a normal boot and print UART0", flash_required=True)
    sub.add_argument("--seconds", type=float, default=10.0, help="how long to run (default 10)")
    sub.add_argument("--until", metavar="<text>", help="stop when this text shows up; fail if it does not")

    chip_command("start", cmd_start, "run QEMU in download mode until Ctrl-C")

    sub = commands.add_parser(
        "check-secure-download", help="create an eFuse file, burn ENABLE_SECURITY_DOWNLOAD, check what works"
    )
    sub.add_argument("--keep", metavar="<folder>", help="keep the eFuse file in this folder")
    sub.add_argument("--tcp-port", type=int, default=DEFAULT_TCP_PORT, metavar="<n>")
    sub.set_defaults(handler=cmd_check_secure_download)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except SetupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except RunError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
