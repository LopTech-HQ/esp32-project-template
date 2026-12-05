#!/usr/bin/env python3
"""Board tools: check the chip, read the core dump, watch the serial log and erase the flash of an ESP board.

Usage:
  ./scripts/board.py info      [--port <port>] [--build-dir <folder>] [--bridge]
  ./scripts/board.py coredump  [--port <port>] [--build-dir <folder>] [--bridge] [--file <file>]
  ./scripts/board.py monitor   [--port <port>] [--build-dir <folder>] [--bridge]
  ./scripts/board.py erase     [--port <port>] [--bridge] [--yes]

  info      Reads the chip type, the flash size and the in-package PSRAM with esptool and compares them with
            the build's sdkconfig. Exits 1 on any mismatch, so a script can stop before flashing.
  coredump  Reads the core dump from the board's coredump partition and prints the crashed task's registers
            and call stack, decoded against the build's ELF. --file reads a saved dump instead (the
            partition's bytes, or an ELF core file) or a QEMU flash image.
  monitor   idf.py monitor, with backtraces decoded against the build's ELF. Every session is also saved to
            <build dir>/monitor/<time>.log, for scripts/decode_backtrace.py or a bug report. Ctrl+] quits.
  erase     Erases the whole flash after showing the port and the chip and asking y/N. --yes does not ask.

  --port <port>        The serial port, or a pyserial URL. Default: $ESPPORT, else the only ESP board
                       connected. With several it asks in a terminal and fails otherwise (the on-target
                       runner's rule, tests/esp32/serial_runner.py).
  --build-dir <folder> The build to compare with and decode against (not for erase). Default: build/.
                       Others: build_dev/, build_release/, build_test/ and so on. It must hold a built ELF.
  --bridge             Serve the port to the container over esptool's RFC 2217 server, as on macOS and
                       Windows, also on Linux. Only for the Docker route below.

Where the tools run:
  - With idf.py on PATH (the dev container, or a host with ESP-IDF's export.sh sourced), right here.
  - Otherwise in the dev image: the published ready build scripts/dev_image.py finds for this checkout,
    pulled on first use. It is never built here; with none published, the tool stops and says what to do.
    The project is mounted where the dev container mounts it, so build folders made there work as they are.
    On Linux the port is passed into the container (docker run --device). Docker on macOS and Windows cannot
    pass a USB serial port into a container, so there, and on Linux with --bridge, the tool starts esptool's
    RFC 2217 server (esp_rfc2217_server) for the port on this machine, listening on 127.0.0.1 only, and
    points the container at it. That needs esptool for the Python that runs this script: pip install esptool.

A unit that booted a release image is in secure download mode: its flash cannot be read over serial. info,
coredump and erase stop with a plain message there instead of an esptool error.

Exit code: 0 on success; 1 on a mismatch, a locked unit, no core dump, an answer other than y, or a failed
tool; 2 on a usage or setup error.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))  # dev_image: the image to run in
sys.path.insert(0, str(ROOT / "tests" / "esp32"))  # serial_runner: the port rule
sys.path.insert(0, str(ROOT / "tests" / "e2e"))  # e2e_helpers: the core dump in a flash image

# Where the dev container mounts the project (.devcontainer/devcontainer.json). The CMake cache of a build
# folder names the project's path, and idf.py refuses a build folder made for another path.
CONTAINER_PROJECT = "/workspace/project"
# Set for the run inside the container, so it runs the tools itself and never starts another container.
DIRECT_ENV = "BOARD_TOOLS_DIRECT"
# The port's name on the host, for what the container prints, when the container reaches it another way.
PORT_NAME_ENV = "BOARD_TOOLS_PORT_NAME"
BAUD = 115200
BRIDGE_HOST = "127.0.0.1"
BRIDGE_START_TIMEOUT = 15.0

# Partition table entries (ESP-IDF's gen_esp32part.py): 32 bytes each, starting with this magic.
PARTITION_MAGIC = b"\xaa\x50"
PARTITION_ENTRY = struct.Struct("<2sBBII16sI")
PARTITION_TYPE_DATA = 0x01
PARTITION_SUBTYPE_COREDUMP = 0x03

LOCKED = ("Locked release unit: it is in secure download mode, so its flash cannot be read or erased over "
          "serial.")
LOCKED_COREDUMP = f"{LOCKED} Get the core dump through the app."

# esptool's RFC 2217 server binds to every network interface and has no option to change that. This runs it
# with its listening socket bound to one address instead, so the serial port is not offered to the network.
BRIDGE_SHIM = """
import socket
import sys

host = sys.argv.pop(1)


class OneAddressSocket(socket.socket):
    def bind(self, address):
        if isinstance(address, tuple) and address[0] in ("", "0.0.0.0"):
            address = (host,) + tuple(address[1:])
        super().bind(address)


socket.socket = OneAddressSocket
sys.argv[0] = "esp_rfc2217_server"
import esp_rfc2217_server  # noqa: E402

esp_rfc2217_server.main()
"""


class SetupError(Exception):
    """The command, the build or the machine is not ready: exit code 2."""


class StopError(Exception):
    """The board or the build says no: exit code 1."""


# --- The build ---


@dataclass
class Build:
    folder: Path
    elf: Path
    sdkconfig: dict

    @property
    def target(self):
        return self.sdkconfig.get("CONFIG_IDF_TARGET", "")


def parse_sdkconfig(text):
    """Returns the options set in an sdkconfig: {"CONFIG_X": "value"}, strings without their quotes."""
    options = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("CONFIG_") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        options[key] = value
    return options


def find_elf(folder):
    """The app ELF of a build folder: the one project_description.json names, else the only one there."""
    description = folder / "project_description.json"
    if description.is_file():
        try:
            name = json.loads(description.read_text(encoding="utf-8")).get("app_elf")
        except (OSError, ValueError):
            name = None
        if name and (folder / name).is_file():
            return folder / name
    elves = sorted(folder.glob("*.elf"))
    return elves[0] if len(elves) == 1 else None


def load_build(folder):
    folder = Path(folder)
    shown = display_path(folder)
    if not folder.is_dir():
        raise SetupError(f"No build folder {shown}. Build first, for example: idf.py -B {shown} build")
    elf = find_elf(folder)
    if elf is None:
        raise SetupError(f"{shown} holds no built ELF. Build first, for example: idf.py -B {shown} build")
    sdkconfig = folder / "sdkconfig"
    if not sdkconfig.is_file():
        raise SetupError(f"{shown} has no sdkconfig. Build again: idf.py -B {shown} build")
    return Build(folder, elf, parse_sdkconfig(sdkconfig.read_text(encoding="utf-8")))


def display_path(path):
    """A path as the user would type it: relative to the current folder when it is below it."""
    try:
        return f"{Path(path).resolve().relative_to(Path.cwd().resolve())}/"
    except ValueError:
        return str(path)


def find_partition(table, type_, subtype):
    """Returns (offset, size) of the first partition of that type and subtype in a partition table binary."""
    for start in range(0, len(table) - PARTITION_ENTRY.size + 1, PARTITION_ENTRY.size):
        magic, kind, sub, offset, size, _label, _flags = PARTITION_ENTRY.unpack_from(table, start)
        if magic != PARTITION_MAGIC:
            break
        if kind == type_ and sub == subtype:
            return offset, size
    return None


def coredump_partition(build):
    """(offset, size) of the build's coredump partition, from the partition table it built."""
    table = build.folder / "partition_table" / "partition-table.bin"
    if not table.is_file():
        raise SetupError(f"{display_path(build.folder)} has no partition_table/partition-table.bin. "
                         "Build again.")
    found = find_partition(table.read_bytes(), PARTITION_TYPE_DATA, PARTITION_SUBTYPE_COREDUMP)
    if found is None:
        raise SetupError("The build's partition table has no coredump partition.")
    return found


# --- The chip against the build ---


@dataclass
class Chip:
    name: str  # esptool's chip name, "ESP32-S3"
    description: str  # "ESP32-S3 (QFN56) (revision v0.2)"
    flash: str | None  # detected flash size, "16MB"; None when esptool cannot tell
    psram: str | None  # in-package PSRAM, "8MB"; None when the package has none


def psram_in_package(features):
    """The in-package PSRAM size from esptool's chip features ("Embedded PSRAM 8MB (AP_3v3)"), or None."""
    for feature in features:
        match = re.match(r"(?:Unknown )?Embedded PSRAM(?: (\d+[KMG]B))?", feature)
        if match:
            return match.group(1) or "unknown size"
    return None


def target_of(chip_name):
    """esptool's chip name as ESP-IDF names the target: ESP32-S3 is esp32s3."""
    return chip_name.lower().replace("-", "")


def compare(chip, sdkconfig):
    """Rows of (what, the chip, the build, matches) for the chip, the flash size and the in-package PSRAM."""
    target = sdkconfig.get("CONFIG_IDF_TARGET", "")
    flash = sdkconfig.get("CONFIG_ESPTOOLPY_FLASHSIZE", "")
    psram_on = sdkconfig.get("CONFIG_SPIRAM") == "y"
    return [
        ("Chip", chip.name, target or "(not set)", target_of(chip.name) == target),
        ("Flash", chip.flash or "unknown", flash or "(not set)",
         chip.flash is not None and chip.flash == flash),
        ("PSRAM", f"{chip.psram} in package" if chip.psram else "none in package",
         "on" if psram_on else "off", (chip.psram is not None) == psram_on),
    ]


def format_rows(rows):
    lines = [f"  {'':<6} {'Board':<22} {'Build':<12}"]
    for what, board, build, ok in rows:
        lines.append(f"  {what:<6} {board:<22} {build:<12} {'OK' if ok else 'MISMATCH'}")
    return "\n".join(lines)


# --- The port ---


def choose_port(given, environ, list_ports=None, interactive=False, ask=input):
    """--port, else $ESPPORT, else the only ESP board connected (tests/esp32/serial_runner.py)."""
    if given:
        return given
    if environ.get("ESPPORT"):
        return environ["ESPPORT"]
    try:
        import serial_runner
    except ImportError:
        raise SetupError("pyserial is not installed, so the board cannot be found. Pass --port, or install "
                         "esptool, which brings pyserial: pip install esptool") from None
    if list_ports is None:
        import serial.tools.list_ports

        list_ports = serial.tools.list_ports.comports
    try:
        return serial_runner.select_port(list_ports(), interactive, ask=ask)
    except serial_runner.PortError as error:
        raise SetupError(str(error)) from None


def is_url(port):
    return "://" in port


def port_name(port, environ=None):
    """The port as the user knows it: the host's name for a port served over the bridge."""
    environ = os.environ if environ is None else environ
    host_name = environ.get(PORT_NAME_ENV)
    return f"{host_name} (over {port})" if host_name else port


# --- Where the tools run ---


def run_mode(direct, system, bridge, needs_port):
    """direct: the tools run here. device: in the dev image, the port passed in. bridge: in the dev image,
    the port served over RFC 2217. image: in the dev image, no port needed."""
    if direct:
        return "direct"
    if not needs_port:
        return "image"
    if system == "Linux" and not bridge:
        return "device"
    return "bridge"


def tools_here(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get(DIRECT_ENV) == "1" or shutil.which("idf.py") is not None


def choose_image(candidates, tag, local_has, registry_has):
    """Returns (image reference, needs a pull): this checkout's tag under the first candidate that has it,
    looking on this machine first and then in the registry."""
    for name in candidates:
        if local_has(f"{name}:{tag}"):
            return f"{name}:{tag}", False
    for name in candidates:
        if registry_has(f"{name}:{tag}"):
            return f"{name}:{tag}", True
    looked = "\n".join(f"  {name}:{tag}" for name in candidates)
    raise SetupError(
        f"No dev image is published for this checkout (tag {tag}). Looked for:\n{looked}\n"
        "Run the board tools inside the dev container, or publish the image for this commit: "
        "./scripts/dev_image.py publish (CONTRIBUTING.md, \"Dev Image\")."
    )


def docker_has_image(reference):
    result = subprocess.run(["docker", "image", "inspect", reference], stdin=subprocess.DEVNULL,
                            capture_output=True, check=False)
    return result.returncode == 0


def find_image(root):
    """The dev image for this checkout, pulled when it is not on this machine yet."""
    import dev_image

    if shutil.which("docker") is None:
        raise SetupError("idf.py is not on PATH and Docker is not installed. Run the board tools in the dev "
                         "container, source ESP-IDF's export.sh, or install Docker.")
    try:
        tag = dev_image.image_tag(dev_image.inputs_hash(root))
        candidates = dev_image.candidates(dev_image.repository(root))
        if dev_image.inputs_are_dirty(root):
            print("WARNING: .devcontainer/ has uncommitted changes. The dev image is the one for the "
                  "committed files.", file=sys.stderr)
    except dev_image.SetupError as error:
        raise SetupError(str(error)) from None
    reference, pull = choose_image(candidates, tag, docker_has_image, dev_image.image_exists)
    if pull:
        print(f"Pulling the dev image {reference} (once) ...", file=sys.stderr, flush=True)
        if subprocess.run(["docker", "pull", reference], stdin=subprocess.DEVNULL, check=False).returncode:
            raise SetupError(f"docker pull {reference} failed.")
    return reference


def inside_project(path, root):
    """The path relative to the project, or None when it is outside it."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return None


def container_port(mode, port, system, tcp_port=None):
    """The port as the board tools in the container see it."""
    if mode == "device":
        return port
    if mode == "bridge":
        host = BRIDGE_HOST if system == "Linux" else "host.docker.internal"
        return f"rfc2217://{host}:{tcp_port}?ign_set_control"
    return None


def local_timezone():
    """This machine's UTC offset as a POSIX TZ value. The dev image runs on UTC; with this its clock shows
    local time (monitor log names), and a fixed offset needs no time zone data in the image."""
    offset = time.localtime().tm_gmtoff // 60
    hours, minutes = divmod(abs(offset), 60)
    return f"LOCAL{'-' if offset >= 0 else '+'}{hours:02d}:{minutes:02d}"


def docker_command(image, inner_args, mode, *, root, system, tty, port=None, user=None, device_gid=None,
                   mounts=(), tz=None):
    """The docker run command that runs this script again inside the dev image.

    user is (uid, gid) on Linux, so files the tools write (monitor logs) belong to whoever ran the script.
    On Linux the bridge is reached through the host's network, where it listens on 127.0.0.1; Docker on
    macOS and Windows reaches the host's 127.0.0.1 at host.docker.internal.
    """
    command = ["docker", "run", "--rm", "--init", "-i"]
    if tty:
        command.append("-t")
    command += ["-v", f"{root}:{CONTAINER_PROJECT}", "-w", CONTAINER_PROJECT, "-e", f"{DIRECT_ENV}=1"]
    if tz:
        command += ["-e", f"TZ={tz}"]
    if user is not None:
        command += ["--user", f"{user[0]}:{user[1]}", "-e", "HOME=/tmp"]
    if mode == "device":
        if is_url(port):
            command += ["--network", "host"]
        else:
            command += ["--device", f"{port}:{port}"]
            if device_gid is not None:
                command += ["--group-add", str(device_gid)]
    elif mode == "bridge":
        command += ["--network", "host"] if system == "Linux" else [
            "--add-host", "host.docker.internal:host-gateway"]
        command += ["-e", f"{PORT_NAME_ENV}={port}"]
    for source, target in mounts:
        command += ["-v", f"{source}:{target}:ro"]
    return command + [image, "python3", "scripts/board.py", *inner_args]


# --- The RFC 2217 bridge ---


def free_tcp_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((BRIDGE_HOST, 0))
        return probe.getsockname()[1]


class Bridge:
    """esptool's RFC 2217 server for one serial port, on 127.0.0.1, for as long as the with block runs."""

    def __init__(self, port):
        self.port = port
        self.tcp_port = None
        self.process = None
        self.lines = []

    def __enter__(self):
        import importlib.util

        if importlib.util.find_spec("esp_rfc2217_server") is None:
            raise SetupError(f"The bridge needs esptool for this Python ({sys.executable}): "
                             f"{Path(sys.executable).name} -m pip install esptool")
        self.tcp_port = free_tcp_port()
        command = [sys.executable, "-c", BRIDGE_SHIM, BRIDGE_HOST, "-p", str(self.tcp_port), self.port]
        # esptool 4 reports on stderr, esptool 5 on stdout: read both as one stream.
        self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True)
        ready = threading.Event()

        def read():
            for line in self.process.stdout:
                self.lines.append(line.rstrip())
                if "Waiting for connection" in line:
                    ready.set()

        threading.Thread(target=read, daemon=True).start()
        deadline = time.monotonic() + BRIDGE_START_TIMEOUT
        while not ready.wait(0.1):
            if self.process.poll() is not None or time.monotonic() > deadline:
                self.stop()
                said = "\n".join(f"  {line}" for line in self.lines) or "  (nothing)"
                raise SetupError(f"The RFC 2217 server for {self.port} did not start. It said:\n{said}")
        print(f"Serving {self.port} on rfc2217://{BRIDGE_HOST}:{self.tcp_port} (esp_rfc2217_server).",
              file=sys.stderr, flush=True)
        return self

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()

    def __exit__(self, *_exc):
        self.stop()


def run_in_image(args, mode):
    """Runs this script again inside the dev image and returns its exit code."""
    system = platform.system()
    inner = [args.command]
    if args.command in NEEDS_BUILD:
        build_rel = inside_project(args.build_dir, ROOT)
        if build_rel is None:
            raise SetupError(f"The build folder {args.build_dir} is outside the project, so the dev image "
                             "cannot see it. Use a build folder inside the project.")
        load_build(args.build_dir)  # fails here, before any container starts, when the build is missing
        inner += ["--build-dir", build_rel.as_posix() or "."]
    mounts = []
    if getattr(args, "file", None):
        file_rel = inside_project(args.file, ROOT)
        if file_rel is None:
            target = f"/tmp/board-tools-input/{Path(args.file).name}"
            mounts.append((str(Path(args.file).resolve()), target))
            inner += ["--file", target]
        else:
            inner += ["--file", file_rel.as_posix()]
    if getattr(args, "yes", False):
        inner.append("--yes")

    port = None
    device_gid = None
    if mode in ("device", "bridge"):
        port = choose_port(args.port, os.environ, interactive=sys.stdin.isatty() and sys.stderr.isatty(),
                           ask=ask_on_stderr)
        if mode == "device" and not is_url(port):
            port = os.path.realpath(port)
            if not os.path.exists(port):
                raise SetupError(f"No such port: {port}")
            device_gid = os.stat(port).st_gid

    image = find_image(ROOT)
    user = (os.getuid(), os.getgid()) if system == "Linux" else None

    def run(container_port_):
        command = docker_command(image, inner + (["--port", container_port_] if container_port_ else []),
                                 mode, root=ROOT, system=system, tty=sys.stdin.isatty(), port=port, user=user,
                                 device_gid=device_gid, mounts=mounts, tz=local_timezone())
        # Ctrl-C belongs to the tools in the container: docker passes it on, and this process waits until
        # they have stopped (and saved the monitor log) instead of killing the docker client.
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            return subprocess.run(command, check=False).returncode
        finally:
            signal.signal(signal.SIGINT, previous)

    if mode == "bridge":
        with Bridge(port) as bridge:
            return run(container_port(mode, port, system, bridge.tcp_port))
    return run(container_port(mode, port, system))


def ask_on_stderr(prompt):
    print(prompt, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline()


# --- The commands, run where the tools are ---


def connect(port):
    """esptool's loader for the chip on the port, in download mode. A socket (QEMU) has no reset lines."""
    from esptool.cmds import detect_chip

    mode = "no_reset" if port.startswith("socket://") else "default_reset"
    return detect_chip(port=port, baud=BAUD, connect_mode=mode)


def disconnect(esp, reset=True):
    """Leaves download mode with a hard reset, so the board runs its app again, and frees the port."""
    try:
        if reset:
            esp.hard_reset()
    finally:
        port = getattr(esp, "_port", None)
        if port is not None:
            port.close()


def read_chip(esp):
    from esptool.cmds import detect_flash_size

    esp.flash_spi_attach(0)  # the ROM reads the flash ID only with the SPI flash attached, as esptool does
    return Chip(esp.CHIP_NAME, esp.get_chip_description(), detect_flash_size(esp),
                psram_in_package(esp.get_chip_features()))


def cmd_info(args, build):
    port = choose_port(args.port, os.environ, interactive=sys.stdin.isatty(), ask=ask_on_stderr)
    esp = connect(port)
    if esp.secure_download_mode:
        disconnect(esp, reset=False)
        raise StopError(f"{LOCKED} Chip, flash size and PSRAM cannot be checked.")
    try:
        chip = read_chip(esp)
    finally:
        disconnect(esp)
    rows = compare(chip, build.sdkconfig)
    print(f"\nBoard on {port_name(port)}: {chip.description}")
    print(f"Build {display_path(build.folder)}: {build.elf.name}")
    print(format_rows(rows))
    if not all(ok for *_rest, ok in rows):
        raise StopError("The board does not match the build. Pick the build for this board (--build-dir), or "
                        "the board file for it (boards/, -D BOARD=<name>).")
    print("The board matches the build.")
    return 0


def decode(build, **source):
    """Runs esp-coredump's info_corefile on a core dump and returns 0, or 1 when it fails."""
    from esp_coredump import CoreDump

    try:
        CoreDump(chip=build.target, prog=str(build.elf), **source).info_corefile()
    except SystemExit as stop:  # esp-coredump ends with sys.exit() on a dump it cannot read
        return 1 if stop.code else 0
    return 0


def dump_from_partition(data, where):
    """The core dump in a coredump partition's bytes, or StopError when the partition holds none."""
    from e2e_helpers import coredump_from_flash_image

    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as handle:
        handle.write(data)
    try:
        dump = coredump_from_flash_image(handle.name, 0, len(data))
    finally:
        os.remove(handle.name)
    if dump is None:
        raise StopError(f"No core dump in {where}: the coredump partition is empty. The app has not crashed "
                        "since the partition was last erased.")
    return dump


def read_dump_file(path, build):
    """Returns (core dump bytes, their format) for --file: a flash image's coredump partition, or the file."""
    data = Path(path).read_bytes()
    offset, size = coredump_partition(build)
    if len(data) >= offset + size:  # a whole flash image: QEMU's, or a read_flash of the chip
        return dump_from_partition(data[offset:offset + size], f"{path} (offset {offset:#x})"), "raw"
    return data, "elf" if data.startswith(b"\x7fELF") else "raw"


def read_board_partition(port, offset, size):
    """The coredump partition's bytes, read from the board with esptool read_flash."""
    before = "no_reset" if port.startswith("socket://") else "default_reset"
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "coredump.bin"
        command = [sys.executable, "-m", "esptool", "--port", port, "--before", before,
                   "--after", "hard_reset", "read_flash", hex(offset), hex(size), str(out)]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode != 0 or not out.is_file():
            raise StopError(f"esptool read_flash failed (exit {result.returncode}):\n"
                            f"{result.stdout}{result.stderr}")
        return out.read_bytes()


def decode_bytes(build, dump, core_format):
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as handle:
        handle.write(dump)
    try:
        return decode(build, core=handle.name, core_format=core_format)
    finally:
        os.remove(handle.name)


def cmd_coredump(args, build):
    source = f"{display_path(build.folder)}{build.elf.name}"
    if args.file:
        if not Path(args.file).is_file():
            raise SetupError(f"No such file: {args.file}")
        dump, core_format = read_dump_file(args.file, build)
        print(f"Core dump from {args.file}, decoded against {source}\n", flush=True)
        return decode_bytes(build, dump, core_format)

    port = choose_port(args.port, os.environ, interactive=sys.stdin.isatty(), ask=ask_on_stderr)
    offset, size = coredump_partition(build)
    esp = connect(port)
    locked = esp.secure_download_mode
    disconnect(esp, reset=False)
    if locked:
        raise StopError(LOCKED_COREDUMP)
    print(f"Reading the coredump partition ({offset:#x}, {size // 1024} KB) ...", flush=True)
    dump = dump_from_partition(read_board_partition(port, offset, size), f"the board on {port_name(port)}")
    print(f"Core dump from {port_name(port)}, decoded against {source}\n", flush=True)
    return decode_bytes(build, dump, "raw")


def monitor_log_path(build_folder, now):
    return Path(build_folder) / "monitor" / f"{now.strftime('%Y%m%d-%H%M%S')}.log"


_ANSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]")


class LogWriter:
    """Writes what the monitor shows to the log, line by line, without colour codes and carriage returns."""

    def __init__(self, handle):
        self.handle = handle
        self.pending = b""

    def write(self, data):
        self.pending += data
        *lines, self.pending = self.pending.split(b"\n")
        for line in lines:
            self.handle.write(_ANSI.sub(b"", line).replace(b"\r", b"") + b"\n")
        self.handle.flush()

    def close(self):
        if self.pending:
            self.handle.write(_ANSI.sub(b"", self.pending).replace(b"\r", b"") + b"\n")
            self.pending = b""
        self.handle.flush()


def cmd_monitor(args, build):
    port = choose_port(args.port, os.environ, interactive=sys.stdin.isatty(), ask=ask_on_stderr)
    idf_py = shutil.which("idf.py")
    if idf_py is None:
        raise SetupError("idf.py is not on PATH.")
    command = [idf_py, "-C", str(ROOT), "-B", str(build.folder), "-p", port, "monitor"]
    try:
        import pty
    except ImportError:  # Windows with ESP-IDF installed there: no pseudo-terminal to copy the session from
        print("This session is not saved: saving needs a pseudo-terminal, which Windows lacks. Run the board "
              "tools in Docker to save it.", file=sys.stderr)
        return subprocess.run(command, check=False).returncode

    log_path = monitor_log_path(build.folder, datetime.now())
    log_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Saving this session to {display_path(log_path.parent)}{log_path.name}", flush=True)
    with open(log_path, "wb") as handle:
        log = LogWriter(handle)

        def copy(fd):
            data = os.read(fd, 4096)
            log.write(data)
            return data

        try:
            status = pty.spawn(command, copy)
        finally:
            log.close()
            print(f"\nSaved: {display_path(log_path.parent)}{log_path.name}", flush=True)
    return os.waitstatus_to_exitcode(status)


def confirmed(answer):
    return answer is not None and answer.strip().lower() in ("y", "yes")


def cmd_erase(args, _build):
    port = choose_port(args.port, os.environ, interactive=sys.stdin.isatty(), ask=ask_on_stderr)
    esp = connect(port)
    if esp.secure_download_mode:
        disconnect(esp, reset=False)
        raise StopError(f"{LOCKED} Not erased.")
    try:
        description = esp.get_chip_description()
        if esp.get_flash_encryption_enabled() or esp.get_secure_boot_enabled():
            raise StopError("Flash encryption or Secure Boot is on in this chip: erasing it leaves a unit "
                            "that only takes images signed and encrypted for it. Not erased.")
        print(f"\nPort: {port_name(port)}\nChip: {description}")
        if not args.yes:
            try:
                answer = input("Erase the whole flash? [y/N] ")
            except EOFError:
                answer = None
            if not confirmed(answer):
                raise StopError("Not erased." + (" No answer: pass --yes to erase without asking."
                                                 if answer is None else ""))
        esp = esp.run_stub()
        print("Erasing the whole flash (this takes a while) ...", flush=True)
        esp.erase_flash()
        print("Flash erased.")
    finally:
        disconnect(esp)
    return 0


COMMANDS = {"info": cmd_info, "coredump": cmd_coredump, "monitor": cmd_monitor, "erase": cmd_erase}
NEEDS_BUILD = ("info", "coredump", "monitor")


def build_parser():
    parser = argparse.ArgumentParser(description="Board tools: info, coredump, monitor and erase.",
                                     epilog="Full description: the comment at the top of this file.")
    board = argparse.ArgumentParser(add_help=False)
    board.add_argument("--port", help="serial port or pyserial URL (default: $ESPPORT, else the only board)")
    board.add_argument("--bridge", action="store_true",
                       help="serve the port to the dev image over RFC 2217, also on Linux")
    build = argparse.ArgumentParser(add_help=False)
    build.add_argument("--build-dir", default=str(ROOT / "build"), metavar="<folder>",
                       help="the build to compare with and decode against (default: build/)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("info", parents=[board, build], help="chip, flash size and PSRAM against the build")
    coredump = commands.add_parser("coredump", parents=[board, build], help="decode the core dump")
    coredump.add_argument("--file", metavar="<file>", help="a saved core dump or a QEMU flash image")
    commands.add_parser("monitor", parents=[board, build],
                        help="serial monitor, saved to <build dir>/monitor/")
    erase = commands.add_parser("erase", parents=[board], help="erase the whole flash")
    erase.add_argument("--yes", action="store_true", help="do not ask")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        direct = tools_here()
        if direct and args.bridge and os.environ.get(DIRECT_ENV) != "1":
            raise SetupError("--bridge is for the Docker route. idf.py is on PATH here, so the tools run "
                             "here and use the port directly.")
        needs_port = not getattr(args, "file", None)
        mode = run_mode(direct, platform.system(), args.bridge, needs_port)
        if mode != "direct":
            return run_in_image(args, mode)
        build = load_build(args.build_dir) if args.command in NEEDS_BUILD else None
        return COMMANDS[args.command](args, build)
    except SetupError as error:
        sys.stdout.flush()  # what the command printed comes first, also when stdout is a pipe
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except StopError as error:
        sys.stdout.flush()
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        sys.stdout.flush()
        print("\nStopped.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
