#!/usr/bin/env python3
"""Packs an ESP-IDF build into a release ZIP that any Espressif tool can flash.

The ZIP holds ESP-IDF's own outputs, untouched, plus two files of ours that Espressif's tools ignore:

  flash_args, flasher_args.json   ESP-IDF's flashing files, as the build wrote them
  the files those two list        at their paths in the build folder: bootloader, partition table,
                                  otadata, app
  merged-binary.bin               the whole flash as one image, from `idf.py merge-bin`, written at 0x0
  release.json                    what was built: project, version, ESP-IDF and esptool versions, chip, board,
                                  build type, and whether to erase the flash first
  README.md                       how to flash the ZIP, for whoever does it; what each flashing way does
                                  to the data in NVS is read from the partition table and flash_args

A release build lists the bootloader at 0x0 like a dev build, because sdkconfig.release sets
CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT. Nothing in the ZIP burns an eFuse, and it carries no --force and
no --encrypt: a release unit secures itself at its first boot (docs/security_hardening.md). A release ZIP is
written to an erased flash, because NVS encryption needs an empty nvs_keys partition at the first boot.

Every ZIP this script writes is checked (check_zip below), and the script fails when the check finds a
problem. --check runs the same check on a ZIP made earlier.

Usage:
  ./scripts/create_release.py --build-dir <folder> [--output-dir <folder>] [--name <name>]
  ./scripts/create_release.py --check <zip>

  --build-dir <folder>   the ESP-IDF build folder (scripts/build_release.sh passes it)
  --output-dir <folder>  where the ZIP goes. Default: release/ in the project
  --name <name>          the part of the ZIP name after the project name. Default: the build's version

Read from the build: the build type (Secure Boot on means release, so the label follows what the image does)
and the board (the boards/<name>.defaults file in the build's sdkconfig chain).

Needs the ESP-IDF environment (idf.py and esptool) to pack; --check needs only Python.
Exit code: 0 on success, 1 when the ZIP fails its check, 2 on a usage or setup error.
"""

import argparse
import collections
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FLASH_ARGS = "flash_args"
FLASHER_ARGS = "flasher_args.json"
MERGED_IMAGE = "merged-binary.bin"  # the name idf.py merge-bin gives it
RELEASE_JSON = "release.json"
README = "README.md"
# Where the ROM of the ESP32-S3 (and the C and H series) loads the bootloader from; the ESP32 uses 0x1000.
BOOTLOADER = (0x0, "bootloader/bootloader.bin")
PARTITION_TABLE = "partition_table/partition-table.bin"
# The binary partition table as ESP-IDF's components/partition_table/gen_esp32part.py (v5.5.2) reads and
# writes it: one 32-byte entry per partition, packed "<2sBBLL16sL" (magic 0xaa 0x50, type, subtype, offset,
# size, name, flags); then an entry starting 0xeb 0xeb that holds the MD5 of the entries; then 0xff to the
# end, and an entry of 32 0xff bytes ends the table. Type data is 0x01, and its subtype nvs is 0x02.
PARTITION_ENTRY = struct.Struct("<2sBBLL16sL")
PARTITION_MAGIC = b"\xaa\x50"
PARTITION_MD5_MAGIC = b"\xeb\xeb"
NVS_TYPE = (0x01, 0x02)
BUILD_TYPES = ("dev", "release")
RELEASE_FIELDS = (
    "project",
    "version",
    "idf_version",
    "esptool_version",
    "chip",
    "board",
    "build_type",
    "erase_first",
    "merged_image",
)
# Never in a ZIP's flash arguments. --force lets a plain write over a locked unit through, which bricks it.
# --encrypt (and --encrypt-files) writes images the chip cannot boot until SPI_BOOT_CRYPT_CNT is burned; the
# chip encrypts its flash itself at the first boot.
FORBIDDEN_OPTIONS = ("--force", "--encrypt")
# Left out of idf.py's environment: the build folder already has its sdkconfig chain and target, and a
# leftover value would make idf.py configure it again.
BUILD_ENVIRONMENT_DROP = ("SDKCONFIG_DEFAULTS", "IDF_TARGET")
FLASH_DOWNLOAD_TOOL = (
    "https://docs.espressif.com/projects/esp-test-tools/en/latest/{chip}/production_stage/"
    "tools/flash_download_tool.html"
)
FLASHER = "https://github.com/LopTech-HQ/esp32-gui-flasher"
# How long a release unit is left alone after its first reset. Not measured on a board: the first boot
# encrypts the bootloader, the app and the encrypted partitions in place, which takes seconds to tens of
# seconds. The spare-board run times it (docs/security_hardening.md, "Open points").
FIRST_BOOT_WAIT = "2 minutes"


class SetupError(Exception):
    """A usage error, or a missing tool or build file. Exit code 2."""


class CheckError(Exception):
    """The ZIP failed its check. Exit code 1."""


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SetupError(f"{path} not found. Is this an ESP-IDF build folder?") from None


def read_sdkconfig(path):
    config = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            name, _, value = line.partition("=")
            config[name] = value.strip('"')
    return config


def build_type(sdkconfig):
    """release when the image turns on Secure Boot or flash encryption at its first boot, otherwise dev.

    Either one burns eFuses for good, so the ZIP gets the release README, its lock warning, and erase_first.
    """
    secured = any(
        sdkconfig.get(name) == "y" for name in ("CONFIG_SECURE_BOOT", "CONFIG_SECURE_FLASH_ENC_ENABLED")
    )
    return "release" if secured else "dev"


def board_of(description):
    """The board a build was made for: the boards/<name>.defaults file in its sdkconfig chain."""
    boards = [
        Path(path).stem
        for path in description.get("config_defaults", "").split(";")
        if Path(path).parent.name == "boards" and path.endswith(".defaults")
    ]
    if len(boards) != 1:
        raise SetupError(
            f"Cannot tell the board from the build's sdkconfig chain "
            f"({description.get('config_defaults')!r}): expected one boards/<name>.defaults."
        )
    return boards[0]


def _offset(token):
    return int(token, 0) if re.fullmatch(r"0x[0-9a-fA-F]+|0|[1-9][0-9]*", token) else None


def parse_flash_args(text):
    """Returns (options, [(offset, file)] sorted by offset) from the text of a flash_args file.

    Read the way esptool reads an @file argument (expand_file_arguments): each line split as a shell would.
    options is every token that is not part of an offset-and-file pair, so option values are in it too.
    """
    tokens = [token for line in text.splitlines() for token in shlex.split(line)]
    options, files = [], []
    index = 0
    while index < len(tokens):
        offset = _offset(tokens[index])
        if offset is None:
            options.append(tokens[index])
            index += 1
            continue
        if index + 1 >= len(tokens):
            raise CheckError(f"{FLASH_ARGS}: offset {tokens[index]} has no file after it.")
        files.append((offset, tokens[index + 1]))
        index += 2
    return options, sorted(files)


def nvs_partitions(table):
    """Returns [(offset, size)] of the NVS partitions (type data, subtype nvs) in a binary partition table."""
    found = []
    for start in range(0, len(table), PARTITION_ENTRY.size):
        entry = table[start : start + PARTITION_ENTRY.size]
        if len(entry) != PARTITION_ENTRY.size:
            break
        if entry == b"\xff" * PARTITION_ENTRY.size:
            return found
        if entry.startswith(PARTITION_MD5_MAGIC):
            continue
        magic, kind, subtype, offset, size, _, _ = PARTITION_ENTRY.unpack(entry)
        if magic != PARTITION_MAGIC:
            raise CheckError(f"{PARTITION_TABLE}: the entry at byte {start} is not a partition")
        if (kind, subtype) == NVS_TYPE:
            found.append((offset, size))
    raise CheckError(f"{PARTITION_TABLE} has no end-of-table marker")


NvsKept = collections.namedtuple("NvsKept", "separate merged")


def _overlaps(start, size, ranges):
    return any(start < offset + length and offset < start + size for offset, length in ranges)


def nvs_kept(nvs, images, merged_size):
    """Whether each flashing way keeps the data in NVS, as NvsKept(separate, merged), or None when there is no
    NVS partition.

    nvs is nvs_partitions' list; images is [(offset, size)] of the images in flash_args; the merged image is
    written at 0x0 and is merged_size bytes long. A way keeps the data when it writes no byte of any NVS
    partition: the separate images when none of them overlaps one, the merged image when it ends before them.
    """
    if not nvs:
        return None
    return NvsKept(
        separate=not any(_overlaps(offset, size, nvs) for offset, size in images),
        merged=not _overlaps(0, merged_size, nvs),
    )


def flashed_nvs_kept(files, read, merged_size):
    """nvs_kept for a build or a ZIP: files is flash_args' [(offset, name)], read(name) returns a file's
    bytes, and merged_size is the merged image's length."""
    if PARTITION_TABLE not in (name for _, name in files):
        raise CheckError(
            f"{FLASH_ARGS} does not list {PARTITION_TABLE}, which the README's NVS notes are read from"
        )
    images = [(offset, len(read(name))) for offset, name in files]
    return nvs_kept(nvs_partitions(read(PARTITION_TABLE)), images, merged_size)


def merge_image(build_dir, project_dir):
    """Runs idf.py merge-bin: esptool merge_bin @flash_args in the build folder, which keeps the build's flash
    settings, so a signed bootloader keeps the bytes it was signed with. Returns the merged image's path."""
    idf = shutil.which("idf.py")
    if idf is None:
        raise SetupError("idf.py not found: run this in the ESP-IDF environment (the dev container).")
    environment = {name: value for name, value in os.environ.items() if name not in BUILD_ENVIRONMENT_DROP}
    result = subprocess.run(
        [idf, "-C", str(project_dir), "-B", str(build_dir), "merge-bin"],
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    merged = Path(build_dir) / MERGED_IMAGE
    if result.returncode != 0 or not merged.is_file():
        tail = "\n".join(result.stdout.splitlines()[-20:])
        raise SetupError(f"idf.py merge-bin failed (exit {result.returncode}):\n{tail}")
    return merged


def esptool_version():
    """The version of the esptool that idf.py runs: the one in this Python environment."""
    try:
        import esptool
    except ImportError:
        raise SetupError(
            "esptool not found: run this in the ESP-IDF environment (the dev container)."
        ) from None
    return esptool.__version__


def release_info(build_dir, esptool_ver):
    """The content of release.json for a build."""
    description = read_json(build_dir / "project_description.json")
    flasher = read_json(build_dir / FLASHER_ARGS)
    kind = build_type(read_sdkconfig(build_dir / "sdkconfig"))
    return {
        "project": description["project_name"],
        "version": description["project_version"],
        "idf_version": description["git_revision"],
        "esptool_version": esptool_ver,
        "chip": flasher["extra_esptool_args"]["chip"],
        "board": board_of(description),
        "build_type": kind,
        "erase_first": kind == "release",
        "merged_image": MERGED_IMAGE,
    }


def chip_name(chip):
    """esp32s3 to ESP32-S3, esp32 to ESP32."""
    return re.sub(r"^ESP32(?=[A-Z])", "ESP32-", chip.upper())


def esptool_command(chip, *args):
    return " ".join(("python -m esptool --chip", chip, "-p <port>") + args)


def write_options(extra):
    """The esptool options ESP-IDF uses for this build, from flasher_args.json's extra_esptool_args.

    The same as the command `idf.py build` prints. A Secure Boot or flash encryption build has
    `--after no_reset --no-stub`: the unit stays in download mode after the write, and its first boot is a
    step of its own.
    """
    options = f"-b 460800 --before {extra['before']} --after {extra['after']}"
    return options + ("" if extra.get("stub", True) else " --no-stub") + " write_flash"


# What the README says of the data in NVS. table is the merged image's row in the contents table, after
# "written at 0x0."; intro the lines under "Flash it"; separate the line after the esptool command that writes
# the separate images, or None; merged the line before the esptool command that writes the merged image; tool
# the end of the Flash Download Tool's first sentence; flasher the sentence after the LopTech flasher's first
# one, or None. A release README uses only table: every way there erases the whole flash first.
NvsNotes = collections.namedtuple("NvsNotes", "table intro separate merged tool flasher")

# The notes for each answer of nvs_kept. Separate images that write over NVS and a merged image that keeps it
# cannot happen: the merged image holds every separate image.
NVS_NOTES = {
    None: NvsNotes(
        table="It fills the gaps between them too.",
        intro=[
            "Pick one of the three ways. This build's partition table has no NVS partition, so there is",
            "no data in NVS to keep.",
        ],
        separate=None,
        merged="Or write the merged image instead. It fills the gaps between the images too:",
        tool=":",
        flasher=None,
    ),
    NvsKept(separate=True, merged=False): NvsNotes(
        table="It fills the gaps between them too, NVS included.",
        intro=[
            "Pick one of the three ways. To keep the data the firmware has stored in the NVS partition, "
            "use the first",
            "esptool command or the LopTech flasher: they write the separate images. The second esptool "
            "command and",
            "the Flash Download Tool write the merged image, which erases that data.",
        ],
        separate="This writes the separate images and keeps the data in NVS.",
        merged="Or write the merged image instead. It fills the gaps between the images too, so it erases "
        "the data in NVS:",
        tool=", so it erases the data in NVS:",
        flasher="It writes the separate images, so it keeps the data in NVS.",
    ),
    NvsKept(separate=True, merged=True): NvsNotes(
        table="It fills the gaps between them too.",
        intro=[
            "Pick one of the three ways. Each one keeps the data the firmware has stored in the NVS "
            "partition: the separate",
            "images do not reach it, and the merged image keeps it too, because it ends before that "
            "partition.",
        ],
        separate="This writes the separate images and keeps the data in NVS.",
        merged="Or write the merged image instead. It ends before NVS, so it keeps the data in NVS too:",
        tool=", which keeps the data in NVS:",
        flasher="It writes the separate images, so it keeps the data in NVS.",
    ),
    NvsKept(separate=False, merged=False): NvsNotes(
        table="It fills the gaps between them too, NVS included.",
        intro=[
            "Pick one of the three ways. Each one erases the data the firmware has stored in the NVS "
            "partition: the merged",
            "image fills the gaps between the images, and the separate images erase it too, because "
            "`flash_args` writes",
            "an image over it.",
        ],
        separate="This writes the separate images, one of them over NVS, so it erases the data in NVS too.",
        merged="Or write the merged image instead. It erases the data in NVS as well:",
        tool=", so it erases the data in NVS:",
        flasher="It writes the separate images, which erase the data in NVS too.",
    ),
}


def nvs_notes(kept):
    """The NvsNotes for nvs_kept's answer."""
    if kept not in NVS_NOTES:
        raise CheckError(
            f"{MERGED_IMAGE} ends before an NVS partition that an image in {FLASH_ARGS} writes over"
        )
    return NVS_NOTES[kept]


def merged_row(merged, notes):
    return f"| `{merged}` | The images below in one file, written at 0x0. {notes.table} |"


def tool_sentence_end(release, notes):
    return "writes the merged image" + (":" if release else notes.tool)


def readme_nvs_texts(merged, release, notes):
    """The texts in a README that say what each flashing way does to the data in NVS. merged is the merged
    image's name; release is true for a release README."""
    texts = [merged_row(merged, notes)]
    if not release:
        texts += [
            " ".join(notes.intro),
            notes.separate,
            notes.merged,
            tool_sentence_end(release, notes),
            notes.flasher,
        ]
    return [text for text in texts if text is not None]


def readme_text(info, flasher, files, kept):
    """README.md for whoever flashes the ZIP. flasher is the build's flasher_args.json; kept is nvs_kept's
    answer for the ZIP's partition table and images."""
    chip = info["chip"]
    release = info["build_type"] == "release"
    merged = info["merged_image"]
    version = info["esptool_version"]
    settings = flasher["flash_settings"]
    write = write_options(flasher["extra_esptool_args"])
    frequency = settings["flash_freq"]
    frequency = f"{frequency[:-1]}MHz" if frequency.endswith("m") else frequency
    erase = [esptool_command(chip, "erase_flash")] if release else []
    # A dev write keeps the data in NVS or not as nvs_kept found for this build. A release write erases the
    # whole flash first, and then both esptool commands write the same flash.
    notes = nvs_notes(kept)
    if release:
        flash_it_intro = ["Pick one of the three ways. Each one erases the flash first."]
        merged_intro = "Or write the merged image instead, the same flash in one file:"
        flasher_note = (
            " An older version burns eFuses from the PC for a release ZIP: never use one for this ZIP."
        )
    else:
        flash_it_intro = notes.intro
        merged_intro = notes.merged
        flasher_note = "" if notes.flasher is None else " " + notes.flasher
    separate_images_note = [] if release or notes.separate is None else [notes.separate, ""]
    lines = [
        f"# {info['project']} {info['version']}",
        "",
        f"A {info['build_type']} build for the {info['board']} board ({chip_name(chip)}). Built with ESP-IDF "
        f"{info['idf_version']} and esptool {info['esptool_version']}.",
        "",
    ]
    if release:
        lines += [
            "## A release image locks the chip at its first boot",
            "",
            "- The first boot turns on Secure Boot and flash encryption, "
            "with a key the chip makes itself and",
            "  nobody can read, and switches download mode to secure download mode. "
            "None of it can be undone.",
            "- Flash it only to a blank unit, and erase the flash first: "
            "each way below says how. The first boot",
            "  needs an empty `nvs_keys` partition.",
            "- The first boot encrypts the flash in place. "
            "A reset or power cut in the middle of it can leave the",
            "  unit dead for good: follow [The first boot](#the-first-boot) exactly.",
            "- After that the unit takes updates only by signed OTA. "
            "Never write a locked unit over serial again:",
            "  esptool refuses, and `--force` would let a plain image through and brick the unit.",
            "- Never flash it to a development board you want to keep using.",
            "",
        ]
    else:
        lines += [
            "No Secure Boot, no flash encryption: the board can be flashed again at any time.",
            "",
        ]
    lines += [
        "## What is in this ZIP",
        "",
        "| File | What it is |",
        "| --- | --- |",
        merged_row(merged, notes),
        f"| `{FLASH_ARGS}` | The images below with their offsets and the flash settings, for esptool. |",
        f"| `{FLASHER_ARGS}` | The same, for tools that read JSON. |",
    ]
    lines += [f"| `{name}` | Written at {offset:#x}. |" for offset, name in files]
    lines += [
        f"| `{RELEASE_JSON}` | What was built, for tools: versions, chip, board, build type, erase first. |",
        "",
        "## Find the port",
        "",
        "Plug the board in, then:",
        "",
        "- Linux: `ls /dev/ttyACM* /dev/ttyUSB*`. The chip's own USB port shows up as `/dev/ttyACM0`, a",
        "  USB-to-serial chip as `/dev/ttyUSB0`.",
        "- macOS: `ls /dev/cu.usbmodem* /dev/cu.usbserial*`.",
        '- Windows: Device Manager, "Ports (COM & LPT)": the port that appears when the board is plugged in,',
        "  such as `COM5`.",
        "",
        "If no port appears, hold the BOOT button while plugging the board in.",
        "",
        "## Flash it",
        "",
        *flash_it_intro,
        "",
        "### esptool, on Linux, macOS or Windows",
        "",
        f"Needs Python 3 and esptool {version}, the one that built these images. Install it once:",
        "",
        f"- Linux: `pipx install esptool=={version}` (`sudo apt install pipx` first, if you do not have it).",
        "  Ubuntu 23.04 and later refuse `pip install` into the system's Python. With pipx, run `esptool.py`",
        "  where the commands below say `python -m esptool`.",
        f"- macOS: `python3 -m pip install esptool=={version}`.",
        "- Windows: install [Python for Windows](https://www.python.org/downloads/windows/) with its",
        '  "Add python.exe to PATH" option, then run in PowerShell:',
        f"  `py -m pip install esptool=={version}`.",
        "",
        'The project\'s README.md, section "Host Tools", has more on each tool.',
        "",
        "Then, in the folder this ZIP was unpacked to, with the port in place of `<port>`:",
        "",
        "```",
        *erase,
        esptool_command(chip, write, '"@flash_args"'),
        "```",
        "",
        *separate_images_note,
        merged_intro,
        "",
        "```",
        *erase,
        esptool_command(chip, write, f"0x0 {merged}"),
        "```",
        "",
        "These are the commands `idf.py build` prints for this build, with the port added. The quotes around",
        "`@flash_args` are for PowerShell. Use `python3` if `python` is not found. esptool 5 warns that",
        "`write_flash` and the reset names are deprecated; the commands work with esptool 4 and 5.",
        "",
        "### Flash Download Tool, on Windows",
        "",
        f"Espressif's [Flash Download Tool]({FLASH_DOWNLOAD_TOOL.format(chip=chip)}) "
        + tool_sentence_end(release, notes),
        "",
        f"1. Start the tool once and close it: it creates `configure/{chip}/security.conf`. In that file",
        "   `secure_boot_en`, `flash_encryption_en` and `flash_force_write_enable` must be `False`, their"
        " defaults." + (" The chip secures itself." if release else ""),
        f"2. Start the tool with ChipType {chip_name(chip)}, WorkMode Develop, LoadMode UART.",
        f"3. In the SPIDownload tab, tick one row: `{merged}` at `0x0`.",
        "4. Tick DoNotChgBin, so the tool writes the image as it is. Without it the tool rewrites the flash"
        " settings in the image" + (", which breaks the signed bootloader." if release else "."),
        f"   SPI SPEED {frequency} and SPI MODE {settings['flash_mode'].upper()} are the build's values.",
        "5. Pick the COM port, and BAUD 460800.",
    ]
    if release:
        lines += [
            "6. Press ERASE and wait until it is done.",
            "7. Press START and wait until it is done. Then leave the board powered and untouched for "
            f"{FIRST_BOOT_WAIT}:",
            "   the tool may have reset it already, and then its first boot is running. "
            "After that, go on with",
            "   [The first boot](#the-first-boot).",
        ]
    else:
        lines.append("6. Press START.")
    lines += [
        "",
        "### The LopTech flasher",
        "",
        f"[esp32-gui-flasher]({FLASHER}), on Linux, from the command line or in a window. Use a version that",
        f"reads `{RELEASE_JSON}`.{flasher_note}",
    ]
    if release:
        lines += [
            "",
            "## The first boot",
            "",
            "esptool leaves the unit waiting in download mode after the write. Then:",
            "",
            "1. Unplug the board and plug it in again, or press its RESET button, once. "
            "The first boot starts.",
            f"2. Leave it powered for at least {FIRST_BOOT_WAIT}. "
            "No reset, no unplugging, and nothing that opens",
            "   its port: esptool resets the chip when it connects, "
            "and a serial monitor or the flasher can too. A",
            "   release unit prints nothing, so there is no sign that the first boot is done; "
            "only the time tells.",
            "",
            "## Check a unit",
            "",
            "Only after the first boot: this command resets the unit when it connects. "
            "The unit must show Secure",
            "Boot and flash encryption on, and secure download mode:",
            "",
            "```",
            esptool_command(chip, "--no-stub get_security_info"),
            "```",
            "",
            'The project\'s `docs/security_hardening.md`, "Checking a unit", has the full list.',
        ]
    return "\n".join(lines) + "\n"


def zip_name(info, custom_name=None):
    """<project>_<custom name, spaces made underscores>.zip, or <project>_<version without -dirty>.zip."""
    if custom_name:
        suffix = re.sub(r"\s+", "_", custom_name.strip())
    else:
        suffix = re.sub(r"-dirty$", "", info["version"].strip()) or "latest"
    return f"{info['project']}_{suffix}.zip"


def package(build_dir, output_dir, custom_name=None):
    """Writes the release ZIP of a build and returns its path. Does not check it: main() does."""
    build_dir = Path(build_dir).resolve()
    if not build_dir.is_dir():
        raise SetupError(f"Build folder not found: {build_dir}")
    for name in ("project_description.json", "sdkconfig", FLASH_ARGS, FLASHER_ARGS):
        if not (build_dir / name).is_file():
            raise SetupError(f"{build_dir / name} not found. Is the build complete?")
    description = read_json(build_dir / "project_description.json")
    merge_image(build_dir, Path(description["project_path"]))
    info = release_info(build_dir, esptool_version())
    _, files = parse_flash_args((build_dir / FLASH_ARGS).read_text(encoding="utf-8"))
    flasher = read_json(build_dir / FLASHER_ARGS)
    kept = flashed_nvs_kept(
        files, lambda name: (build_dir / name).read_bytes(), (build_dir / MERGED_IMAGE).stat().st_size
    )

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    zip_path = output_dir / zip_name(info, custom_name)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in [FLASH_ARGS, FLASHER_ARGS, *(name for _, name in files), MERGED_IMAGE]:
            archive.write(build_dir / name, name)
        archive.writestr(RELEASE_JSON, json.dumps(info, indent=2) + "\n")
        archive.writestr(README, readme_text(info, flasher, files, kept))
    print(
        f"{zip_path}: {info['build_type']} build of {info['project']} {info['version']} for "
        f"{info['board']}; images: {', '.join(f'{name} at {offset:#x}' for offset, name in files)}."
    )
    return zip_path


def check_zip(zip_path):
    """Returns the problems of a release ZIP, as text; an empty list when it is right.

    Checked: the ZIP holds exactly the files in this script's description; flash_args and flasher_args.json
    list the same images, with the bootloader at 0x0; release.json has every field; nothing forces, encrypts
    or carries the old format's security section; the merged image holds each listed image, byte for byte,
    at its offset; and the README's notes on NVS say what the ZIP's own partition table and images do to it.
    """
    with zipfile.ZipFile(zip_path) as archive:
        names = set(archive.namelist())
        missing = [name for name in (FLASH_ARGS, FLASHER_ARGS, RELEASE_JSON, README) if name not in names]
        if missing:
            return [f"missing: {name}" for name in missing]
        try:
            info = json.loads(archive.read(RELEASE_JSON))
            flasher = json.loads(archive.read(FLASHER_ARGS))
            options, files = parse_flash_args(archive.read(FLASH_ARGS).decode("utf-8"))
        except (ValueError, CheckError) as error:
            return [f"cannot read the flashing files: {error}"]

        problems = [f"{RELEASE_JSON} has no {field}" for field in RELEASE_FIELDS if field not in info]
        kind = info.get("build_type")
        if kind not in BUILD_TYPES:
            problems.append(f"{RELEASE_JSON}: build_type is {kind!r}, not one of {', '.join(BUILD_TYPES)}")
        elif info.get("erase_first") is not (kind == "release"):
            problems.append(
                f"{RELEASE_JSON}: erase_first must be {str(kind == 'release').lower()} for a {kind} build"
            )
        merged_name = info.get("merged_image", MERGED_IMAGE)

        listed = dict(files)
        in_json = {int(offset, 0): name for offset, name in flasher.get("flash_files", {}).items()}
        if listed != in_json:
            problems.append(f"{FLASH_ARGS} and {FLASHER_ARGS} list different images")
        if BOOTLOADER not in files:
            problems.append(
                f"{FLASH_ARGS} does not list {BOOTLOADER[1]} at {BOOTLOADER[0]:#x}. A Secure "
                "Boot build needs CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT=y "
                "(sdkconfig.release)."
            )

        expected = {FLASH_ARGS, FLASHER_ARGS, RELEASE_JSON, README, merged_name} | set(listed.values())
        problems += [f"missing: {name}" for name in sorted(expected - names)]
        problems += [f"not expected: {name}" for name in sorted(names - expected)]

        for token in options + [str(arg) for arg in flasher.get("write_flash_args", [])]:
            if token.startswith(FORBIDDEN_OPTIONS):
                problems.append(f"{token} in the flash arguments")
        for section, value in flasher.items():
            if isinstance(value, dict) and value.get("encrypted") == "true":
                problems.append(f"{FLASHER_ARGS} marks {section} encrypted: the first flash must be plain")
        if "security" in flasher:
            problems.append(f"{FLASHER_ARGS} has a security section, which ESP-IDF never writes")

        if merged_name in names:
            merged = archive.read(merged_name)
            for offset, name in files:
                if name not in names:
                    continue
                data = archive.read(name)
                if merged[offset : offset + len(data)] != data:
                    problems.append(f"{merged_name} does not hold {name} at {offset:#x}")

        # A missing file and an unknown build type are reported above; the NVS notes are checked without them.
        if expected <= names and kind in BUILD_TYPES:
            problems += readme_nvs_problems(archive, merged_name, kind == "release", files)
    return problems


def readme_nvs_problems(archive, merged, release, files):
    """The problems of a ZIP's README notes on NVS: they must say what its own partition table and images
    do."""
    try:
        kept = flashed_nvs_kept(files, archive.read, archive.getinfo(merged).file_size)
        expected = readme_nvs_texts(merged, release, nvs_notes(kept))
    except CheckError as error:
        return [str(error)]
    # What the README would say for another layout: none of it may be in this README.
    others = {text for notes in NVS_NOTES.values() for text in readme_nvs_texts(merged, release, notes)}
    readme = " ".join(archive.read(README).decode("utf-8", errors="replace").split())
    missing = [text for text in expected if " ".join(text.split()) not in readme]
    contradicting = sorted(text for text in others - set(expected) if " ".join(text.split()) in readme)
    if missing:
        detail = f"it lacks {missing[0]!r}"
    elif contradicting:
        detail = f"it also says {contradicting[0]!r}"
    else:
        return []
    return [
        f"{README}: its notes on the data in NVS do not match {PARTITION_TABLE} and {FLASH_ARGS}; {detail}"
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pack an ESP-IDF build into a release ZIP, or check one.",
        epilog="Full description: the comment at the top of this file.",
    )
    parser.add_argument("--build-dir", metavar="<folder>", help="the ESP-IDF build folder")
    parser.add_argument(
        "--output-dir",
        metavar="<folder>",
        default=str(ROOT / "release"),
        help="where the ZIP goes (default: release/)",
    )
    parser.add_argument("--name", metavar="<name>", help="ZIP name after the project name (default: version)")
    parser.add_argument("--check", metavar="<zip>", help="only check a ZIP made earlier")
    args = parser.parse_args(argv)
    if bool(args.build_dir) == bool(args.check):
        parser.error("give --build-dir <folder> to pack, or --check <zip> to check")

    try:
        if args.check:
            zip_path = Path(args.check)
            if not zip_path.is_file():
                raise SetupError(f"ZIP not found: {zip_path}")
        else:
            zip_path = package(args.build_dir, args.output_dir, args.name)
        problems = check_zip(zip_path)
        if problems:
            raise CheckError(f"{zip_path}:\n  " + "\n  ".join(problems))
        print(f"{zip_path}: check PASSED")
        return 0
    except SetupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except CheckError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
