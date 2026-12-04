#!/usr/bin/env python3
"""Check the first boot of a release image in QEMU: the chip locks itself the way the guide says.

Builds a release image with a throwaway signing key, boots it in QEMU on a blank eFuse file, waits until the
bootloader has secured the chip, and then checks the result against docs/security_hardening.md, "What the
first boot burns":

  1. the eFuse file holds exactly the eFuses in EXPECTED_EFUSES below, no more and no fewer (and the app's
     own burn, APP_START_EFUSES, where the app starts);
  2. the Secure Boot digest in the chip is the digest of the key the image was signed with;
  3. esptool.py get_security_info reports the flags in EXPECTED_FLAGS, a flash read is refused, and so is
     a plain flash write;
  4. the bootloader, the app and every partition flagged `encrypted` (nvs_keys, coredump) are no longer in
     flash as plain text.

So a change to sdkconfig.release that alters what a release unit burns fails here, and the guide's table has
to change with it.

Not checked, because not every QEMU build can do it: the app's start after the lock. QEMU builds older than
esp-develop-9.2.2-20261109 read three flash pages wrongly while the bootloader encrypts the app, so the
bootloader then rejects the app and the chip resets in a loop (docs/security_hardening.md, "QEMU", has the
details). ESP-IDF v5.5.2's CI image has such a build; the dev container has a newer one, and there the app
starts. What the app does at its first start (the ROM log eFuse, the NVS keys) is therefore only checked on
the spare board. The script reports whether the app started and does not fail when it did not.

Usage:
  ./scripts/check_release_boot_qemu.py [--keep <folder>] [--no-build] [--tcp-port <n>]

  --keep <folder>   Work in this folder and keep it: the project copy, the build, the flash image, the eFuse
                    file and the logs. Default: a temp folder, deleted afterwards.
  --no-build        Reuse the image already built in the --keep folder.
  --tcp-port <n>    TCP port on 127.0.0.1 for QEMU's serial port. Default 5555.

The build runs in a copy of the project, so the throwaway key never sits in the project's keys/ folder and
a real key there is never used or copied. QEMU only: every chip access goes through scripts/qemu_efuse.py,
which takes no serial port.

Needs an ESP-IDF environment with QEMU: the dev container, or ESP-IDF's CI image.
Exit code: 0 when every check passes, 1 when one fails, 2 on a usage or setup error.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import qemu_efuse  # noqa: E402
from qemu_efuse import RunError, SetupError  # noqa: E402

BOARD = "esp32s3-qemu"
KEY_FILE = "keys/secure_boot_signing_key.pem"
FIRST_BOOT_TIMEOUT = 180.0
APP_START_TIMEOUT = 15.0

# Never copied into the build copy: git data, build output, and any key material.
COPY_IGNORE = (".git", "build", "build_*", "keys*", "release", "managed_components", "__pycache__",
               ".pytest_cache", ".ruff_cache", "sdkconfig", "sdkconfig.old", "sdkconfig.chain")

# The eFuses a release unit holds after the bootloader's first boot, and why. This is the table in
# docs/security_hardening.md, "What the first boot burns"; keep the two in step. None means "any value but
# zero" (a key). WAFER_VERSION_MINOR_LO is not a burn: it is the chip revision of QEMU's blank chip.
EXPECTED_EFUSES = {
    "KEY0": None,                          # Secure Boot: digest of the signing key's public key
    "KEY_PURPOSE_0": 9,                    # KEY0 holds SECURE_BOOT_DIGEST0
    "SECURE_BOOT_EN": 1,                   # the ROM only starts a bootloader signed with that key
    "SECURE_BOOT_KEY_REVOKE1": 1,          # the two unused digest slots are revoked
    "SECURE_BOOT_KEY_REVOKE2": 1,
    "KEY1": None,                          # flash encryption key, made on the chip
    "KEY_PURPOSE_1": 4,                    # KEY1 holds XTS_AES_128_KEY
    "RD_DIS": 0x2,                         # KEY1 can no longer be read by software
    "SPI_BOOT_CRYPT_CNT": 0x7,             # flash encryption on, with no plain-text flashes left
    "DIS_DOWNLOAD_MANUAL_ENCRYPT": 1,      # download mode can no longer encrypt for the chip
    "DIS_DOWNLOAD_ICACHE": 1,              # no flash cache in download mode
    "DIS_DOWNLOAD_DCACHE": 1,
    "DIS_PAD_JTAG": 1,                     # JTAG on the pins off for good (also named HARD_DIS_JTAG)
    "DIS_USB_JTAG": 1,                     # JTAG over USB off for good
    "SOFT_DIS_JTAG": 0x7,                  # JTAG off in the "soft" field too
    "DIS_DIRECT_BOOT": 1,                  # no direct boot (legacy SPI boot) around the bootloader
    "ENABLE_SECURITY_DOWNLOAD": 1,         # download mode is secure download mode from now on
    # Write protection: RD_DIS (bit 0), the DIS_ICACHE group (bit 2), the two key purposes (bits 8, 9) and
    # the two key blocks (bits 23, 24).
    "WR_DIS": 0x01800305,
    "WAFER_VERSION_MINOR_LO": 3,
}

# get_security_info flags of that state (bit names: qemu_efuse.SECURITY_FLAGS).
EXPECTED_FLAGS = {
    "SECURE_BOOT_EN", "SECURE_DOWNLOAD_ENABLE", "SECURE_BOOT_KEY_REVOKE1", "SECURE_BOOT_KEY_REVOKE2",
    "SOFT_DIS_JTAG", "HARD_DIS_JTAG", "DIS_DOWNLOAD_DCACHE", "DIS_DOWNLOAD_ICACHE",
}

# What the app adds at its first start (components/efuse/src/esp_efuse_startup.c). Not reached in QEMU.
APP_START_EFUSES = {"UART_PRINT_CONTROL": 3}  # ROM boot log off, CONFIG_BOOT_ROM_LOG_ALWAYS_OFF


def top_level_fields(values):
    """Leaves out the per-bit rows of the table (WR_DIS.RD_DIS and so on): WR_DIS and RD_DIS cover them."""
    return {name: value for name, value in values.items() if "." not in name}


def bootloader_efuses(actual):
    """The decoded eFuses without the ones the app burns at its first start."""
    return {name: value for name, value in actual.items() if name not in APP_START_EFUSES}


def app_started(actual):
    """True when the eFuses the app burns at its first start are in the decoded set."""
    return all(actual.get(name) == value for name, value in APP_START_EFUSES.items())


def final_efuses(actual):
    """What the eFuse file has to hold in the end: the bootloader's burns, and the app's when it started."""
    return {**EXPECTED_EFUSES, **APP_START_EFUSES} if app_started(actual) else EXPECTED_EFUSES


def compare_efuses(actual, expected):
    """Returns a list of differences between decoded eFuses and the expected ones; empty when they match."""
    problems = []
    for name, want in expected.items():
        have = actual.get(name, 0)
        if want is None:
            if not have:
                problems.append(f"{name}: expected a key, found it empty")
        elif have != want:
            problems.append(f"{name}: expected {want:#x}, found {have:#x}")
    for name, have in actual.items():
        if name not in expected:
            problems.append(f"{name}: not expected, found {have:#x}")
    return problems


def copy_project(source, destination):
    """Copies the project without its top-level git data, build folders and keys.

    The patterns apply to the project root only: scripts/build_release.sh or a module folder named keystore
    further down is project code and is copied.
    """
    root = os.path.realpath(source)
    skip_at_root = shutil.ignore_patterns(*COPY_IGNORE)

    def ignore(folder, names):
        return skip_at_root(folder, names) if os.path.realpath(folder) == root else set()

    shutil.copytree(source, destination, ignore=ignore, symlinks=True)


def flash_layout(build_dir):
    """Returns (flash size, [(offset, file)], (app offset, app file)) of a release build.

    The files are the bootloader plus the flash_files of flasher_args.json, sorted by offset.
    """
    build_dir = Path(build_dir)
    config = {}
    for line in (build_dir / "sdkconfig").read_text(encoding="utf-8").splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            name, _, value = line.partition("=")
            config[name] = value.strip('"')
    with open(build_dir / "flasher_args.json", encoding="utf-8") as handle:
        flasher_args = json.load(handle)
    # A Secure Boot build leaves the bootloader out of flasher_args.json; it is flashed on its own.
    files = {int(config["CONFIG_BOOTLOADER_OFFSET_IN_FLASH"], 16): "bootloader/bootloader.bin"}
    for offset, name in flasher_args["flash_files"].items():
        files[int(offset, 16)] = name
    app = (int(flasher_args["app"]["offset"], 16), flasher_args["app"]["file"])
    return config["CONFIG_ESPTOOLPY_FLASHSIZE"], sorted(files.items()), app


def parse_partitions(csv_text):
    """Returns [(name, offset, flags)] from the CSV that gen_esp32part.py prints for a partition table."""
    partitions = []
    for line in csv_text.splitlines():
        columns = [column.strip() for column in line.split(",")]
        if line.startswith("#") or len(columns) < 5:
            continue
        flags = columns[5].split(":") if len(columns) > 5 and columns[5] else []
        partitions.append((columns[0], int(columns[3], 0), flags))
    return partitions


def encrypted_partitions(build):
    """Offsets of the partitions flagged `encrypted` in the build's partition table, by name."""
    tool = Path(os.environ["IDF_PATH"]) / "components" / "partition_table" / "gen_esp32part.py"
    csv_text = run([sys.executable, str(tool), str(Path(build) / "partition_table" / "partition-table.bin")])
    return {name: offset for name, offset, flags in parse_partitions(csv_text) if "encrypted" in flags}


def run(command, log=None, **kwargs):
    """Runs a build-side command (no chip involved). On failure raises RunError with the end of its output."""
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, **kwargs)
    if log is not None:
        Path(log).write_text(result.stdout, encoding="utf-8")
    if result.returncode != 0:
        tail = "\n".join(result.stdout.splitlines()[-30:])
        where = f" Full log: {log}." if log is not None else ""
        raise RunError(f"{' '.join(str(part) for part in command[:3])} ... failed with exit code "
                       f"{result.returncode}.{where}\n{tail}")
    return result.stdout


def build_release(work):
    """Builds the release image for the QEMU board in a copy of the project, with a throwaway signing key."""
    project = work / "project"
    build = work / f"build_release_{BOARD}"
    for folder in (project, build):
        if folder.exists():
            shutil.rmtree(folder)
    copy_project(ROOT, project)
    key = project / KEY_FILE
    key.parent.mkdir()
    run([qemu_efuse.find_tool("espsecure.py"), "generate_signing_key", "--version", "2", str(key)])
    version = (ROOT / "version.txt").read_text(encoding="utf-8").strip()
    # The project builds its own overlay chain; a leftover SDKCONFIG_DEFAULTS or IDF_TARGET would fail it.
    env = {name: value for name, value in os.environ.items() if name not in ("SDKCONFIG_DEFAULTS", "IDF_TARGET")}
    run([qemu_efuse.find_tool("idf.py"), "-C", str(project), "-B", str(build), "-D", f"BOARD={BOARD}",
         "-D", "PROJECT_RELEASE_BUILD=ON", "-D", f"PROJECT_VER={version}", "build"],
        log=work / "build.log", env=env)
    return build


def merge_flash_image(build, image):
    """Writes the whole flash as one image file, the way a blank unit looks after its first flash."""
    flash_size, files, _ = flash_layout(build)
    command = [qemu_efuse.find_tool("esptool.py"), "--chip", qemu_efuse.CHIP, "merge_bin",
               "--fill-flash-size", flash_size, "--flash_size", flash_size, "-o", str(image)]
    for offset, name in files:
        command += [hex(offset), str(build / name)]
    run(command)


def key_digest(build, work):
    """The Secure Boot V2 digest of the public key of the signing key the build used."""
    digest = work / "digest.bin"
    run([qemu_efuse.find_tool("espsecure.py"), "digest_sbv2_public_key", "--keyfile",
         str(work / "project" / KEY_FILE), "--output", str(digest)])
    return digest.read_bytes()


def check(work, build, tcp_port, out=print):
    efuse = work / "qemu_efuse.bin"
    flash = work / "flash.bin"
    plain = work / "flash_plain.bin"
    fields = qemu_efuse.efuse_fields()

    flash_size, files, (app_offset, app_file) = flash_layout(build)
    merge_flash_image(build, plain)
    shutil.copyfile(plain, flash)
    qemu_efuse.create_efuse(efuse, force=True)
    out(f"Flash image: {', '.join(f'{name} at {offset:#x}' for offset, name in files)}.")

    def decoded():
        return top_level_fields(qemu_efuse.decode_efuses(qemu_efuse.read_efuse_file(efuse), fields))

    # The bootloader sets SPI_BOOT_CRYPT_CNT last, after it has encrypted the flash.
    output, reason = qemu_efuse.boot(efuse, flash, FIRST_BOOT_TIMEOUT, echo=False,
                                     done=lambda: decoded().get("SPI_BOOT_CRYPT_CNT") == 7)
    (work / "first_boot_uart.log").write_text(output, encoding="utf-8")
    if reason != "done":
        burned = sorted(name for name in decoded() if EXPECTED_EFUSES.get(name, 0) is not None)
        raise RunError(f"The first boot did not secure the chip in {FIRST_BOOT_TIMEOUT:g} s ({reason}). "
                       f"eFuses burned so far: {', '.join(burned)}\nUART0 said:\n{output[-2000:]}")
    # The chip resets right after the bootloader's last burn. Where QEMU boots the locked image, the app
    # starts at once and burns its own eFuse, which is then often in the file before it is read here. That
    # eFuse is left out of this comparison and checked at the end.
    actual = bootloader_efuses(decoded())
    out("[1/4] First boot done: the bootloader secured the chip. The bootloader's eFuses in the file:")
    for name, value in actual.items():
        shown = "(a key)" if EXPECTED_EFUSES.get(name, 0) is None else f"{value:#x}"
        out(f"    {name} = {shown}")
    problems = compare_efuses(actual, EXPECTED_EFUSES)
    if problems:
        raise RunError("The eFuses after the first boot are not the ones docs/security_hardening.md lists:\n  "
                       + "\n  ".join(problems))
    out("    These are exactly the expected eFuses.")

    image = qemu_efuse.read_efuse_file(efuse)
    key0 = image[4 * sum(qemu_efuse._BLOCK_WORDS[:4]):][:32]
    if key0 != key_digest(build, work):
        raise RunError("KEY0 is not the digest of the signing key's public key.")
    out("[2/4] KEY0 is the Secure Boot digest of the key the image was signed with.")

    code, output = qemu_efuse.run_tool("esptool.py", ["get_security_info"], efuse, flash, tcp_port,
                                       capture=True)
    flags = qemu_efuse.parse_security_flags(output)
    if code != 0 or flags is None:
        raise RunError(f"esptool.py get_security_info failed (exit {code}):\n{output}")
    names = set(qemu_efuse.security_flag_names(flags))
    out(f"[3/4] esptool.py --no-stub get_security_info: Flags {flags:#x}.")
    out(qemu_efuse.indent(output[output.index("Security Information"):]))
    if names != EXPECTED_FLAGS:
        raise RunError(f"get_security_info flags differ: missing {sorted(EXPECTED_FLAGS - names)}, "
                       f"not expected {sorted(names - EXPECTED_FLAGS)}.")
    code, output = qemu_efuse.run_tool("esptool.py", ["read_flash", "0", "0x1000", str(work / "read.bin")],
                                       efuse, flash, tcp_port, capture=True)
    if code == 0 or "not supported in Secure Download Mode" not in output:
        raise RunError(f"read_flash should be refused on the secured chip, but got exit {code}:\n{output}")
    out("    read_flash is refused: not supported in Secure Download Mode.")
    # A plain image written to this chip would brick it; esptool refuses without --force.
    code, output = qemu_efuse.run_tool("esptool.py", ["write_flash", "--flash_size", flash_size,
                                                      hex(app_offset), str(build / app_file)],
                                       efuse, flash, tcp_port, capture=True)
    if code == 0 or "Flashing plaintext binary may brick your device" not in output:
        raise RunError(f"A plain write_flash should be refused on the secured chip, but got exit {code}:\n"
                       f"{output}")
    out("    A plain write_flash is refused: \"Flashing plaintext binary may brick your device!\"")

    flagged = encrypted_partitions(build)
    regions = [(offset, name) for offset, name in files if name.startswith("bootloader/") or name == app_file]
    regions += [(offset, f"partition {name}") for name, offset in flagged.items()]
    with open(flash, "rb") as now, open(plain, "rb") as before:
        for offset, name in regions:
            now.seek(offset)
            before.seek(offset)
            if now.read(4096) == before.read(4096):
                raise RunError(f"{name} at {offset:#x} is still in flash as plain text.")
    out(f"[4/4] Encrypted in flash: the bootloader, the app, and the partitions flagged encrypted "
        f"({', '.join(sorted(flagged))}).")
    for expected in ("nvs_keys", "coredump"):
        if expected not in flagged:
            raise RunError(f"The {expected} partition is not flagged encrypted in the partition table.")

    qemu_efuse.boot(efuse, flash, APP_START_TIMEOUT, echo=False, done=lambda: app_started(decoded()))
    final = decoded()
    problems = compare_efuses(final, final_efuses(final))
    if problems:
        raise RunError("The eFuses after the app had its chance to start are not the ones "
                       "docs/security_hardening.md lists:\n  " + "\n  ".join(problems))
    if app_started(final):
        out("Also: the app started after the lock and burned UART_PRINT_CONTROL (ROM boot log off).")
    else:
        out("NOTE: the app did not start after the lock. That is the known limit of QEMU builds older than "
            "esp-develop-9.2.2-20261109 (they read three flash pages wrongly during encryption), not a "
            "fault of the image: docs/security_hardening.md, \"QEMU\". With a newer build it is a fault to "
            "look into. The app's first start is checked on the spare board.")
    out("check_release_boot_qemu: PASSED")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check the first boot of a release image in QEMU.",
                                     epilog="Full description: the comment at the top of this file.")
    parser.add_argument("--keep", metavar="<folder>", help="work in this folder and keep it")
    parser.add_argument("--no-build", action="store_true", help="reuse the image built in the --keep folder")
    parser.add_argument("--tcp-port", type=int, default=qemu_efuse.DEFAULT_TCP_PORT, metavar="<n>")
    args = parser.parse_args(argv)
    if args.no_build and not args.keep:
        parser.error("--no-build needs --keep <folder> with an earlier build in it")

    temp = None
    try:
        if args.keep:
            work = Path(args.keep).resolve()
            if work == ROOT or ROOT in work.parents:
                raise SetupError(f"--keep {args.keep} is inside the project. Use a folder outside it: the "
                                 "project is copied into that folder.")
            work.mkdir(parents=True, exist_ok=True)
        else:
            temp = tempfile.TemporaryDirectory(prefix="release_boot_qemu.")
            work = Path(temp.name)
        build = work / f"build_release_{BOARD}"
        if args.no_build:
            if not (build / "flasher_args.json").is_file():
                raise SetupError(f"No build in {build}. Run once without --no-build.")
        else:
            print(f"Building the release image for {BOARD} with a throwaway signing key (a few minutes)...")
            build_release(work)
        check(work, build, args.tcp_port)
        return 0
    except SetupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except RunError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    finally:
        if temp is not None:
            temp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
