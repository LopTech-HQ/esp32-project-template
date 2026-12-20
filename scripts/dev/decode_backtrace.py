#!/usr/bin/env python3
"""Decode the backtrace addresses in an ESP-IDF panic log to function names and file:line.

Usage:
    scripts/dev/decode_backtrace.py <elf> [log]      reads the log from stdin when none is given

Works on any saved serial log, not only the on-target runner's. Picks the addr2line that matches the ELF:
Xtensa (ESP32, ESP32-S2, ESP32-S3) or RISC-V (ESP32-C and -H series, ESP32-P4). Needs the ESP-IDF
toolchain on PATH (source export.sh, or use the dev container).

Exit code: 0 when at least one address was decoded, 1 when the log holds no backtrace, 2 on a usage error or
when addr2line fails.
"""

import os
import re
import shutil
import subprocess
import sys

EM_XTENSA = 94
EM_RISCV = 243

ADDR2LINE = {
    EM_XTENSA: [
        "xtensa-esp-elf-addr2line",
        "xtensa-esp32s3-elf-addr2line",
        "xtensa-esp32-elf-addr2line",
        "xtensa-esp32s2-elf-addr2line",
    ],
    EM_RISCV: ["riscv32-esp-elf-addr2line"],
}

# Xtensa and RISC-V with frame unwinding: "Backtrace: 0x42008a5e:0x3fc9b0e0 0x4200...:0x3fc9..."
BACKTRACE_RE = re.compile(r"Backtrace:(.*)")
BACKTRACE_PC_RE = re.compile(r"0x([0-9a-fA-F]{8})(?::0x[0-9a-fA-F]{8})?")
# RISC-V register dump: "MEPC    : 0x42008a5e  RA      : 0x42008a5a ..."
RISCV_REGISTER_RE = re.compile(r"\b(MEPC|RA)\s*:\s*0x([0-9a-fA-F]{8})")


def elf_machine(path):
    with open(path, "rb") as elf:
        header = elf.read(20)
    if len(header) < 20 or header[:4] != b"\x7fELF":
        raise ValueError(f"{path} is not an ELF file")
    byteorder = "little" if header[5] == 1 else "big"
    return int.from_bytes(header[18:20], byteorder)


def find_addr2line(machine):
    for name in ADDR2LINE.get(machine, []):
        path = shutil.which(name)
        if path:
            return path
    return None


def backtrace_groups(lines):
    """Yield (source line, [addresses]) for each line of the log that carries code addresses."""
    for line in lines:
        backtrace = BACKTRACE_RE.search(line)
        if backtrace:
            addresses = ["0x" + pc for pc in BACKTRACE_PC_RE.findall(backtrace.group(1))]
        else:
            addresses = ["0x" + value for _name, value in RISCV_REGISTER_RE.findall(line)]
        if addresses:
            yield line.strip(), addresses


def main(argv):
    if len(argv) not in (2, 3) or argv[1] in ("-h", "--help"):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    elf_path = argv[1]
    try:
        machine = elf_machine(elf_path)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    addr2line = find_addr2line(machine)
    if addr2line is None:
        names = ", ".join(ADDR2LINE.get(machine, [])) or f"a tool for ELF machine {machine}"
        print(f"No addr2line found ({names}). Source ESP-IDF's export.sh first.", file=sys.stderr)
        return 2

    # Serial logs often hold stray bytes from resets, so decode leniently.
    if len(argv) == 3:
        with open(argv[2], encoding="utf-8", errors="replace") as log:
            lines = log.read().splitlines()
    else:
        lines = sys.stdin.buffer.read().decode("utf-8", errors="replace").splitlines()

    decoded = 0
    for source, addresses in backtrace_groups(lines):
        result = subprocess.run(
            [addr2line, "-pfiaC", "-e", elf_path, *addresses], capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            print(f"{os.path.basename(addr2line)} failed: {result.stderr.strip()}", file=sys.stderr)
            return 2
        print(f"\n{source}")
        for frame in result.stdout.splitlines():
            print(f"  {frame}")
        decoded += len(addresses)

    if decoded == 0:
        print("No backtrace found in the log.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
