#!/usr/bin/env python3
"""Check the first boot of a release ZIP in QEMU: the chip locks itself the way the guide says.

Builds a release image with a throwaway signing key and packs it with scripts/release/create_release.py, which
also checks the ZIP. Then it writes the ZIP with plain esptool to an emulated chip with blank flash and blank
eFuses, as a blank unit is flashed (docs/security_hardening.md, "Flashing a blank unit"): once from the
arguments in flash_args and once as the merged image, each time checking that the flash holds every image byte
for byte (esptool must not touch the signed bootloader). It boots the merged-image flash, waits until the
bootloader has secured the chip, and checks the result against docs/security_hardening.md, "What the first
boot burns":

  1. the eFuse file holds exactly the eFuses in EXPECTED_EFUSES below, no more and no fewer (and the app's
     own burn, APP_START_EFUSES, where the app starts);
  2. the Secure Boot digest in the chip is the digest of the key the image was signed with;
  3. esptool.py get_security_info reports the flags in EXPECTED_FLAGS, and a flash read, a plain flash write
     and erase_flash are refused;
  4. the bootloader, the app and every partition flagged `encrypted` (nvs_keys, coredump) are no longer in
     flash as plain text;
  5. the app starts after the lock: it burns its own eFuse, APP_START_EFUSES.

So a change to sdkconfig.release that alters what a release unit burns fails here, and the guide's table has
to change with it.

Point 5 is required from QEMU build esp-develop-9.2.2-20261109 on, which is the build of the dev container
and of the dev image CI runs in. Older builds read three flash pages wrongly while the bootloader encrypts
the app, so the bootloader then rejects the app and the chip resets in a loop (docs/security_hardening.md,
"QEMU", has the details). ESP-IDF v5.5.2's own tools are such a build. With one of those, or with a QEMU
that does not name its build, the script reports that the app did not start and does not fail. What else
the app does at its first start (the NVS keys, the silence on UART0) is only checked on the spare board.

With --type dev it checks a dev ZIP instead: built and packed the same way, written with plain esptool from
the arguments in the ZIP's flash_args, booted once, and the app must print the version in the ZIP's
release.json. So both ways of flashing a ZIP, the merged image and flash_args, are tested on every run of the
two checks.

Usage:
  ./scripts/checks/check_release_boot_qemu.py [--type release|dev] [--keep <folder>] [--no-build]
                                              [--tcp-port <n>]

  --type <type>     release (the default) or dev.
  --keep <folder>   Work in this folder and keep it: the project copy, the build, the ZIP and its unpacked
                    files, the flash image, the eFuse file and the logs. Default: a temp folder, deleted
                    afterwards.
  --no-build        Reuse the image already built in the --keep folder.
  --tcp-port <n>    TCP port on 127.0.0.1 for QEMU's serial port. Default 5555.

The build runs in a copy of the project, so the throwaway key never sits in the project's keys/ folder and
a real key there is never used or copied. QEMU only: every chip access goes through scripts/dev/qemu_efuse.py,
which takes no serial port. qemu_efuse.py refuses an @file argument, so the dev check passes flash_args'
arguments themselves, read the way esptool reads `@flash_args`, with the images' paths in the unpacked ZIP.

Needs an ESP-IDF environment with QEMU: the dev container, or the dev image (scripts/dev/dev_image.py).
Exit code: 0 when every check passes, 1 when one fails, 2 on a usage or setup error.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "release"))  # create_release: the ZIP
sys.path.insert(0, str(ROOT / "scripts" / "dev"))  # qemu_efuse: the emulated eFuses

import create_release  # noqa: E402
import qemu_efuse  # noqa: E402
from qemu_efuse import RunError, SetupError  # noqa: E402

BOARD = "esp32s3-qemu"
KEY_FILE = "keys/secure_boot_signing_key.pem"
FIRST_BOOT_TIMEOUT = 180.0
APP_START_TIMEOUT = 60.0
# How long a QEMU build that cannot boot the locked image is given before the check moves on.
OLD_QEMU_APP_START_TIMEOUT = 15.0
# The first espressif/qemu build that boots a locked release image (espressif/qemu issue 159). Older builds
# read three flash pages wrongly while the bootloader encrypts the app, so the app never starts in them.
QEMU_FIXED_BUILD = 20261109
DEV_BOOT_TIMEOUT = 60.0

# Never copied into the build copy: git data, build output, and any key material.
COPY_IGNORE = (
    ".git",
    "build",
    "build_*",
    "keys*",
    "release",
    "managed_components",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "sdkconfig",
    "sdkconfig.old",
    "sdkconfig.chain",
)

# The eFuses a release unit holds after the bootloader's first boot, and why. This is the table in
# docs/security_hardening.md, "What the first boot burns"; keep the two in step. None means "any value but
# zero" (a key). WAFER_VERSION_MINOR_LO is not a burn: it is the chip revision of QEMU's blank chip.
EXPECTED_EFUSES = {
    "KEY0": None,  # Secure Boot: digest of the signing key's public key
    "KEY_PURPOSE_0": 9,  # KEY0 holds SECURE_BOOT_DIGEST0
    "SECURE_BOOT_EN": 1,  # the ROM only starts a bootloader signed with that key
    "SECURE_BOOT_KEY_REVOKE1": 1,  # the two unused digest slots are revoked
    "SECURE_BOOT_KEY_REVOKE2": 1,
    "KEY1": None,  # flash encryption key, made on the chip
    "KEY_PURPOSE_1": 4,  # KEY1 holds XTS_AES_128_KEY
    "RD_DIS": 0x2,  # KEY1 can no longer be read by software
    "SPI_BOOT_CRYPT_CNT": 0x7,  # flash encryption on, with no plain-text flashes left
    "DIS_DOWNLOAD_MANUAL_ENCRYPT": 1,  # download mode can no longer encrypt for the chip
    "DIS_DOWNLOAD_ICACHE": 1,  # no flash cache in download mode
    "DIS_DOWNLOAD_DCACHE": 1,
    "DIS_PAD_JTAG": 1,  # JTAG on the pins off for good (also named HARD_DIS_JTAG)
    "DIS_USB_JTAG": 1,  # JTAG over USB off for good
    "SOFT_DIS_JTAG": 0x7,  # JTAG off in the "soft" field too
    "DIS_DIRECT_BOOT": 1,  # no direct boot (legacy SPI boot) around the bootloader
    "ENABLE_SECURITY_DOWNLOAD": 1,  # download mode is secure download mode from now on
    # Write protection: RD_DIS (bit 0), the DIS_ICACHE group (bit 2), the two key purposes (bits 8, 9) and
    # the two key blocks (bits 23, 24).
    "WR_DIS": 0x01800305,
    "WAFER_VERSION_MINOR_LO": 3,
}

# get_security_info flags of that state (bit names: qemu_efuse.SECURITY_FLAGS).
EXPECTED_FLAGS = {
    "SECURE_BOOT_EN",
    "SECURE_DOWNLOAD_ENABLE",
    "SECURE_BOOT_KEY_REVOKE1",
    "SECURE_BOOT_KEY_REVOKE2",
    "SOFT_DIS_JTAG",
    "HARD_DIS_JTAG",
    "DIS_DOWNLOAD_DCACHE",
    "DIS_DOWNLOAD_ICACHE",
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


def qemu_build(version_text):
    """The build date in QEMU's --version output (esp_develop_9.2.2_20261109 gives 20261109), or None."""
    match = re.search(r"esp[_-]develop[_-][0-9.]+[_-](\d{8})\b", version_text)
    return int(match.group(1)) if match else None


def app_must_start(build_date):
    """True for a QEMU build that boots a locked release image: there a missing app start is a fault."""
    return build_date is not None and build_date >= QEMU_FIXED_BUILD


def installed_qemu_build():
    """The build date of the QEMU the check runs, or None when that QEMU does not name its build."""
    program = qemu_efuse.find_tool(qemu_efuse.qemu_target().qemu_prog)
    result = subprocess.run(
        [program, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    return qemu_build(result.stdout)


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

    The patterns apply to the project root only: scripts/release/build_release.sh or a module folder named
    keystore further down is project code and is copied.
    """
    root = os.path.realpath(source)
    skip_at_root = shutil.ignore_patterns(*COPY_IGNORE)

    def ignore(folder, names):
        return skip_at_root(folder, names) if os.path.realpath(folder) == root else set()

    shutil.copytree(source, destination, ignore=ignore, symlinks=True)


def flash_layout(folder):
    """Returns ([(offset, file)], (app offset, app file)) of a build folder or an unpacked ZIP.

    The files are the ones flash_args lists, sorted by offset. A release build lists its bootloader there too
    (CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT in sdkconfig.release).
    """
    folder = Path(folder)
    flash_args = (folder / create_release.FLASH_ARGS).read_text(encoding="utf-8")
    _, files = create_release.parse_flash_args(flash_args)
    with open(folder / create_release.FLASHER_ARGS, encoding="utf-8") as handle:
        flasher_args = json.load(handle)
    app = (int(flasher_args["app"]["offset"], 16), flasher_args["app"]["file"])
    return files, app


def flash_size(build_dir):
    """The flash size the build was made for, such as 16MB, from its sdkconfig.

    Not from flasher_args.json: a Secure Boot build writes `keep` there, so esptool leaves the signed
    bootloader's header as it is. esptool needs the real size in secure download mode.
    """
    return create_release.read_sdkconfig(Path(build_dir) / "sdkconfig")["CONFIG_ESPTOOLPY_FLASHSIZE"]


def flash_args_arguments(folder):
    """flash_args' arguments, read the way esptool reads `@flash_args`, with each image's path made absolute.

    esptool reads the paths in flash_args from its working folder, the unpacked ZIP; the tool here runs from
    elsewhere. Only offset-and-file pairs change.
    """
    folder = Path(folder)
    text = (folder / create_release.FLASH_ARGS).read_text(encoding="utf-8")
    options, files = create_release.parse_flash_args(text)
    arguments = list(options)
    for offset, name in files:
        arguments += [hex(offset), str(folder / name)]
    return arguments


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
    result = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **kwargs,
    )
    if log is not None:
        Path(log).write_text(result.stdout, encoding="utf-8")
    if result.returncode != 0:
        tail = "\n".join(result.stdout.splitlines()[-30:])
        where = f" Full log: {log}." if log is not None else ""
        raise RunError(
            f"{' '.join(str(part) for part in command[:3])} ... failed with exit code "
            f"{result.returncode}.{where}\n{tail}"
        )
    return result.stdout


def build_folder(work, kind):
    return work / f"build_{kind}_{BOARD}"


def project_folder(work, kind):
    """The project copy of one build type. Each type has its own, so a --keep folder can hold both builds."""
    return work / f"project_{kind}"


def build(work, kind):
    """Builds the image for the QEMU board in a copy of the project: a release image with a throwaway signing
    key, or a dev image."""
    project = project_folder(work, kind)
    build_dir = build_folder(work, kind)
    for folder in (project, build_dir):
        if folder.exists():
            shutil.rmtree(folder)
    copy_project(ROOT, project)
    command = [
        qemu_efuse.find_tool("idf.py"),
        "-C",
        str(project),
        "-B",
        str(build_dir),
        "-D",
        f"BOARD={BOARD}",
    ]
    if kind == "release":
        key = project / KEY_FILE
        key.parent.mkdir()
        run([qemu_efuse.find_tool("espsecure.py"), "generate_signing_key", "--version", "2", str(key)])
        version = (ROOT / "version.txt").read_text(encoding="utf-8").strip()
        command += ["-D", "PROJECT_RELEASE_BUILD=ON", "-D", f"PROJECT_VER={version}"]
    # The project builds its own overlay chain; a leftover SDKCONFIG_DEFAULTS or IDF_TARGET would fail it.
    env = {
        name: value for name, value in os.environ.items() if name not in ("SDKCONFIG_DEFAULTS", "IDF_TARGET")
    }
    run(command + ["build"], log=work / "build.log", env=env)
    return build_dir


def pack(work, build_dir, out=print):
    """Packs the build with scripts/release/create_release.py, checks the ZIP, and unpacks it.

    Returns the folder.
    """
    zips = work / "zip"
    unpacked = work / "unpacked"
    for folder in (zips, unpacked):
        if folder.exists():
            shutil.rmtree(folder)
    try:
        zip_path = create_release.package(build_dir, zips)
    except (create_release.SetupError, create_release.CheckError) as error:
        raise RunError(f"Packing the ZIP failed: {error}") from None
    problems = create_release.check_zip(zip_path)
    if problems:
        raise RunError(f"The ZIP fails its check ({zip_path.name}):\n  " + "\n  ".join(problems))
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(unpacked)
    out(f"ZIP: {zip_path.name}, check passed (scripts/release/create_release.py --check).")
    return unpacked


def write_flash(build_dir, efuse, flash, tcp_port, arguments):
    """Writes images to a blank emulated chip with plain esptool, through QEMU's download mode.

    The flash file starts erased (all 0xff) and the eFuse file blank: a blank unit.
    """
    qemu_efuse.create_flash(flash, int(flash_size(build_dir).removesuffix("MB")), force=True)
    qemu_efuse.create_efuse(efuse, force=True)
    code, output = qemu_efuse.run_tool(
        "esptool.py", ["write_flash", *arguments], efuse, flash, tcp_port, capture=True
    )
    if code != 0:
        raise RunError(f"esptool.py write_flash failed (exit {code}):\n{output}")


def check_written(flash, unpacked, files):
    """Fails unless the flash holds each image of the ZIP byte for byte at its offset.

    So esptool wrote the images as they are: in a release build it must not touch the signed bootloader's
    header (flash mode, frequency, size), or the signature no longer matches.
    """
    with open(flash, "rb") as handle:
        for offset, name in files:
            data = (unpacked / name).read_bytes()
            handle.seek(offset)
            if handle.read(len(data)) != data:
                raise RunError(
                    f"After esptool.py write_flash, the flash does not hold {name} at {offset:#x} "
                    "as it is in the ZIP."
                )


def key_digest(build, work):
    """The Secure Boot V2 digest of the public key of the signing key the build used."""
    digest = work / "digest.bin"
    run(
        [
            qemu_efuse.find_tool("espsecure.py"),
            "digest_sbv2_public_key",
            "--keyfile",
            str(project_folder(work, "release") / KEY_FILE),
            "--output",
            str(digest),
        ]
    )
    return digest.read_bytes()


def check(work, build, tcp_port, out=print):
    """The release check: write the ZIP's merged image to a blank chip, boot it, check the lock."""
    efuse = work / "qemu_efuse.bin"
    flash = work / "flash.bin"
    plain = work / "flash_plain.bin"
    fields = qemu_efuse.efuse_fields()

    unpacked = pack(work, build, out)
    files, (app_offset, app_file) = flash_layout(unpacked)
    merged = json.loads((unpacked / create_release.RELEASE_JSON).read_text(encoding="utf-8"))["merged_image"]
    # The other way the README gives, flash_args, on a flash file of its own: the same bytes must land.
    write_flash(
        build,
        work / "qemu_efuse_args.bin",
        work / "flash_args_way.bin",
        tcp_port,
        flash_args_arguments(unpacked),
    )
    check_written(work / "flash_args_way.bin", unpacked, files)
    out(
        f"Written with esptool.py write_flash and the arguments of {create_release.FLASH_ARGS}: every image "
        "in flash as it is in the ZIP."
    )
    write_flash(build, efuse, flash, tcp_port, ["0x0", str(unpacked / merged)])
    check_written(flash, unpacked, files)
    shutil.copyfile(flash, plain)
    out(
        f"Written with esptool.py write_flash 0x0 {merged}: "
        f"{', '.join(f'{name} at {offset:#x}' for offset, name in files)}, each as it is in the ZIP. "
        "This flash is booted."
    )

    def decoded():
        return top_level_fields(qemu_efuse.decode_efuses(qemu_efuse.read_efuse_file(efuse), fields))

    # The bootloader sets SPI_BOOT_CRYPT_CNT last, after it has encrypted the flash.
    output, reason = qemu_efuse.boot(
        efuse, flash, FIRST_BOOT_TIMEOUT, echo=False, done=lambda: decoded().get("SPI_BOOT_CRYPT_CNT") == 7
    )
    (work / "first_boot_uart.log").write_text(output, encoding="utf-8")
    if reason != "done":
        burned = sorted(name for name in decoded() if EXPECTED_EFUSES.get(name, 0) is not None)
        raise RunError(
            f"The first boot did not secure the chip in {FIRST_BOOT_TIMEOUT:g} s ({reason}). "
            f"eFuses burned so far: {', '.join(burned)}\nUART0 said:\n{output[-2000:]}"
        )
    # The chip resets right after the bootloader's last burn. Where QEMU boots the locked image, the app
    # starts at once and burns its own eFuse, which is then often in the file before it is read here. That
    # eFuse is left out of this comparison and checked at the end.
    actual = bootloader_efuses(decoded())
    out("[1/5] First boot done: the bootloader secured the chip. The bootloader's eFuses in the file:")
    for name, value in actual.items():
        shown = "(a key)" if EXPECTED_EFUSES.get(name, 0) is None else f"{value:#x}"
        out(f"    {name} = {shown}")
    problems = compare_efuses(actual, EXPECTED_EFUSES)
    if problems:
        raise RunError(
            "The eFuses after the first boot are not the ones docs/security_hardening.md "
            "lists:\n  " + "\n  ".join(problems)
        )
    out("    These are exactly the expected eFuses.")

    image = qemu_efuse.read_efuse_file(efuse)
    key0 = image[4 * sum(qemu_efuse._BLOCK_WORDS[:4]) :][:32]
    if key0 != key_digest(build, work):
        raise RunError("KEY0 is not the digest of the signing key's public key.")
    out("[2/5] KEY0 is the Secure Boot digest of the key the image was signed with.")

    code, output = qemu_efuse.run_tool(
        "esptool.py", ["get_security_info"], efuse, flash, tcp_port, capture=True
    )
    flags = qemu_efuse.parse_security_flags(output)
    if code != 0 or flags is None:
        raise RunError(f"esptool.py get_security_info failed (exit {code}):\n{output}")
    names = set(qemu_efuse.security_flag_names(flags))
    out(f"[3/5] esptool.py --no-stub get_security_info: Flags {flags:#x}.")
    out(qemu_efuse.indent(output[output.index("Security Information") :]))
    if names != EXPECTED_FLAGS:
        raise RunError(
            f"get_security_info flags differ: missing {sorted(EXPECTED_FLAGS - names)}, "
            f"not expected {sorted(names - EXPECTED_FLAGS)}."
        )
    for line in ("Secure Boot: Enabled", "Flash Encryption: Enabled"):
        if line not in output:
            raise RunError(f'get_security_info does not say "{line}":\n{output}')
    code, output = qemu_efuse.run_tool(
        "esptool.py",
        ["read_flash", "0", "0x1000", str(work / "read.bin")],
        efuse,
        flash,
        tcp_port,
        capture=True,
    )
    if code == 0 or "not supported in Secure Download Mode" not in output:
        raise RunError(f"read_flash should be refused on the secured chip, but got exit {code}:\n{output}")
    out("    read_flash is refused: not supported in Secure Download Mode.")
    # A plain image written to this chip would brick it; esptool refuses without --force.
    code, output = qemu_efuse.run_tool(
        "esptool.py",
        ["write_flash", "--flash_size", flash_size(build), hex(app_offset), str(unpacked / app_file)],
        efuse,
        flash,
        tcp_port,
        capture=True,
    )
    if code == 0 or "Flashing plaintext binary may brick your device" not in output:
        raise RunError(
            f"A plain write_flash should be refused on the secured chip, but got exit {code}:\n{output}"
        )
    out('    A plain write_flash is refused: "Flashing plaintext binary may brick your device!"')
    # The README's first command, run on a unit that is already locked by mistake. esptool runs no stub in
    # secure download mode, and erase_flash needs the stub.
    before = flash.read_bytes()
    code, output = qemu_efuse.run_tool("esptool.py", ["erase_flash"], efuse, flash, tcp_port, capture=True)
    if code == 0 or "does not support function erase_flash" not in output or flash.read_bytes() != before:
        raise RunError(f"erase_flash should be refused on the secured chip, but got exit {code}:\n{output}")
    out('    erase_flash is refused, the flash unchanged: "ROM does not support function erase_flash".')

    flagged = encrypted_partitions(unpacked)
    regions = [(offset, name) for offset, name in files if name.startswith("bootloader/") or name == app_file]
    regions += [(offset, f"partition {name}") for name, offset in flagged.items()]
    with open(flash, "rb") as now, open(plain, "rb") as before:
        for offset, name in regions:
            now.seek(offset)
            before.seek(offset)
            if now.read(4096) == before.read(4096):
                raise RunError(f"{name} at {offset:#x} is still in flash as plain text.")
    out(
        f"[4/5] Encrypted in flash: the bootloader, the app, and the partitions flagged encrypted "
        f"({', '.join(sorted(flagged))})."
    )
    for expected in ("nvs_keys", "coredump"):
        if expected not in flagged:
            raise RunError(f"The {expected} partition is not flagged encrypted in the partition table.")

    build_date = installed_qemu_build()
    must_start = app_must_start(build_date)
    seconds = APP_START_TIMEOUT if must_start else OLD_QEMU_APP_START_TIMEOUT
    qemu_efuse.boot(efuse, flash, seconds, echo=False, done=lambda: app_started(decoded()))
    final = decoded()
    problems = compare_efuses(final, final_efuses(final))
    if problems:
        raise RunError(
            "The eFuses after the app had its chance to start are not the ones "
            "docs/security_hardening.md lists:\n  " + "\n  ".join(problems)
        )
    if app_started(final):
        out("[5/5] The app started after the lock and burned UART_PRINT_CONTROL (ROM boot log off).")
    elif must_start:
        raise RunError(
            f"The app did not start after the lock, in {seconds:g} s. This QEMU build "
            f"({build_date}) boots a locked release image, so this is a fault of the image, not "
            'the limit of older QEMU builds (docs/security_hardening.md, "QEMU").'
        )
    else:
        out(
            "[5/5] NOTE: the app did not start after the lock, and that is not checked here. QEMU builds "
            f"older than esp-develop-9.2.2-{QEMU_FIXED_BUILD} cannot boot a locked image (they read three "
            "flash pages wrongly during encryption), and this QEMU is older or does not name its build: "
            'docs/security_hardening.md, "QEMU".'
        )
    out("check_release_boot_qemu: PASSED")


def app_version(output):
    """The version ESP-IDF's startup log prints ("App version:      <version>"), or None."""
    match = re.search(r"App version:\s+(\S+)", output)
    return match.group(1) if match else None


def check_dev(work, build, tcp_port, out=print):
    """The dev check: write the ZIP with flash_args' arguments to a blank chip, boot it, read the version."""
    efuse = work / "qemu_efuse.bin"
    flash = work / "flash.bin"

    unpacked = pack(work, build, out)
    arguments = flash_args_arguments(unpacked)
    write_flash(build, efuse, flash, tcp_port, arguments)
    check_written(flash, unpacked, flash_layout(unpacked)[0])
    out(
        f"[1/2] Written with esptool.py write_flash and the arguments of {create_release.FLASH_ARGS}: "
        f"{' '.join(arguments).replace(str(unpacked) + os.sep, '')}"
    )

    version = json.loads((unpacked / create_release.RELEASE_JSON).read_text(encoding="utf-8"))["version"]
    # Stops as soon as the version shows up; a wrong version runs into the timeout and is reported below.
    output, _ = qemu_efuse.boot(efuse, flash, DEV_BOOT_TIMEOUT, until=version, echo=False)
    (work / "first_boot_uart.log").write_text(output, encoding="utf-8")
    printed = app_version(output)
    if printed != version:
        raise RunError(
            f"The app should print version {version} ({create_release.RELEASE_JSON}), but printed "
            f"{printed!r} in {DEV_BOOT_TIMEOUT:g} s.\nUART0 said:\n{output[-2000:]}"
        )
    out(f"[2/2] The app booted and printed its version: App version: {printed}")
    out("check_release_boot_qemu --type dev: PASSED")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check the first boot of a release ZIP in QEMU.",
        epilog="Full description: the comment at the top of this file.",
    )
    parser.add_argument(
        "--type",
        choices=create_release.BUILD_TYPES,
        default="release",
        help="the kind of ZIP to check (default: release)",
    )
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
                raise SetupError(
                    f"--keep {args.keep} is inside the project. Use a folder outside it: the "
                    "project is copied into that folder."
                )
            work.mkdir(parents=True, exist_ok=True)
        else:
            temp = tempfile.TemporaryDirectory(prefix="release_boot_qemu.")
            work = Path(temp.name)
        build_dir = build_folder(work, args.type)
        if args.no_build:
            if not (build_dir / "flasher_args.json").is_file():
                raise SetupError(f"No build in {build_dir}. Run once without --no-build.")
        else:
            key = " with a throwaway signing key" if args.type == "release" else ""
            print(f"Building the {args.type} image for {BOARD}{key} (a few minutes)...")
            build(work, args.type)
        (check if args.type == "release" else check_dev)(work, build_dir, args.tcp_port)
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
