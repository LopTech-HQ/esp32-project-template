"""Tests for scripts/release/create_release.py: the release ZIP and its check, on made-up build folders.

The build and `idf.py merge-bin` are stood in for here; the "Release boot in QEMU" and "Dev ZIP in QEMU" PR
checks pack real builds with this script and flash the ZIPs with esptool.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import hashlib
import io
import json
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "release"))

import create_release  # noqa: E402

# Offsets and files as ESP-IDF lists them for the template's partition table, in ESP-IDF's order.
IMAGES = {
    0x0: "bootloader/bootloader.bin",
    0x20000: "Project.bin",
    0x10000: "partition_table/partition-table.bin",
    0x17000: "ota_data_initial.bin",
}
ESPTOOL_VERSION = "4.14.0"

# The template's custom_partitions.csv as ESP-IDF places it with the table at 0x10000:
# (name, type, subtype, offset, size, flags). Type 0 is app, 1 is data; subtype 2 of data is nvs, 4 nvs_keys.
TEMPLATE_PARTITIONS = (
    ("nvs", 0x01, 0x02, 0x11000, 0x6000, 0),
    ("otadata", 0x01, 0x00, 0x17000, 0x2000, 0),
    ("phy_init", 0x01, 0x01, 0x19000, 0x1000, 0),
    ("nvs_keys", 0x01, 0x04, 0x1A000, 0x1000, 1),
    ("ota_0", 0x00, 0x10, 0x20000, 0x400000, 0),
    ("ota_1", 0x00, 0x11, 0x420000, 0x400000, 0),
    ("storage", 0x01, 0x82, 0x820000, 0x700000, 0),
    ("coredump", 0x01, 0x03, 0xF20000, 0x10000, 1),
)


def partition_table(partitions):
    """A binary partition table the way ESP-IDF's gen_esp32part.py writes one: a 32-byte entry per partition,
    the MD5 entry, then 0xff to 0xC00 bytes. For TEMPLATE_PARTITIONS it gives the same bytes as
    `gen_esp32part.py --offset 0x10000 custom_partitions.csv` in ESP-IDF v5.5.2."""
    entries = b"".join(
        struct.pack("<2sBBLL16sL", b"\xaa\x50", kind, subtype, offset, size, name.encode(), flags)
        for name, kind, subtype, offset, size, flags in partitions
    )
    table = entries + b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(entries).digest()
    return table + b"\xff" * (0xC00 - len(table))


def make_build(folder, kind, bootloader_listed=True, partitions=TEMPLATE_PARTITIONS, extra_images=None):
    """A build folder as ESP-IDF 5.5 leaves it, with made-up images and a real partition table. extra_images
    ({offset: (name, data)}) are more images in the flashing files, as an NVS image flashed with the app.
    Returns the folder."""
    folder.mkdir(parents=True)
    extra_images = extra_images or {}
    images = {offset: name for offset, name in IMAGES.items() if bootloader_listed or offset != 0x0}
    images.update({offset: name for offset, (name, _) in extra_images.items()})
    for index, name in enumerate(IMAGES.values()):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(bytes([index + 1]) * (0x800 + 0x100 * index))
    (folder / "partition_table/partition-table.bin").write_bytes(partition_table(partitions))
    for name, data in extra_images.values():
        (folder / name).write_bytes(data)
    chain = ["/p/sdkconfig.defaults", "/p/boards/esp32s3-qemu.defaults"]
    if kind == "release":
        chain.append("/p/sdkconfig.release")
    (folder / "project_description.json").write_text(
        json.dumps(
            {
                "project_name": "Project",
                "project_version": "1.2.3" if kind == "release" else "1.2.3-dev+abc1234",
                "project_path": "/p",
                "git_revision": "v5.5.2",
                "target": "esp32s3",
                "config_defaults": ";".join(chain),
            }
        )
    )
    (folder / "sdkconfig").write_text(
        "CONFIG_SECURE_BOOT=y\n" if kind == "release" else "# CONFIG_SECURE_BOOT is not set\n"
    )
    # What ESP-IDF 5.5.2 writes: a Secure Boot build keeps the signed bootloader's flash size, does not reset
    # the chip after the write and runs no stub.
    size = "keep" if kind == "release" else "16MB"
    (folder / "flash_args").write_text(
        f"--flash_mode dio --flash_freq 80m --flash_size {size}\n"
        + "".join(f"{offset:#x} {name}\n" for offset, name in images.items())
    )
    flasher = {
        "write_flash_args": ["--flash_mode", "dio", "--flash_size", size, "--flash_freq", "80m"],
        "flash_settings": {"flash_mode": "dio", "flash_size": size, "flash_freq": "80m"},
        "flash_files": {f"{offset:#x}": name for offset, name in images.items()},
        "app": {"offset": "0x20000", "file": "Project.bin", "encrypted": "false"},
        "extra_esptool_args": {
            "after": "no_reset" if kind == "release" else "hard_reset",
            "before": "default_reset",
            "stub": kind != "release",
            "chip": "esp32s3",
        },
    }
    if bootloader_listed:
        flasher["bootloader"] = {"offset": "0x0", "file": "bootloader/bootloader.bin", "encrypted": "false"}
    (folder / "flasher_args.json").write_text(json.dumps(flasher, indent=4))
    return folder


def fake_merge(build_dir, project_dir):
    """What idf.py merge-bin does: the images of flash_args at their offsets, 0xff in the gaps."""
    _, files = create_release.parse_flash_args((build_dir / "flash_args").read_text())
    merged = bytearray()
    for offset, name in files:
        data = (build_dir / name).read_bytes()
        merged += b"\xff" * (offset - len(merged)) + data
    (build_dir / create_release.MERGED_IMAGE).write_bytes(bytes(merged))
    return build_dir / create_release.MERGED_IMAGE


def readme_section(readme, heading):
    """The part of a README from the line that starts with heading to the next line that starts with #."""
    start = readme.index("\n" + heading) + 1
    end = readme.find("\n#", start)
    return readme[start:] if end == -1 else readme[start:end]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        for name, value in (("merge_image", fake_merge), ("esptool_version", lambda: ESPTOOL_VERSION)):
            patcher = mock.patch.object(create_release, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def pack(self, kind, **build_options):
        build = make_build(
            self.folder / f"build_{kind}_{len(list(self.folder.iterdir()))}", kind, **build_options
        )
        with contextlib.redirect_stdout(io.StringIO()):
            return build, create_release.package(build, self.folder / "out")

    def rewrite(self, zip_path, replace=None, add=None, drop=()):
        """A copy of a ZIP with some entries replaced, added or dropped. Returns its path."""
        copy = zip_path.with_name("changed.zip")
        with zipfile.ZipFile(zip_path) as source, zipfile.ZipFile(copy, "w") as target:
            for name in source.namelist():
                if name in drop:
                    continue
                target.writestr(name, (replace or {}).get(name, source.read(name)))
            for name, data in (add or {}).items():
                target.writestr(name, data)
        return copy


class ZipContentsTest(Fixture):
    def check_contents(self, kind):
        build, zip_path = self.pack(kind)
        self.assertEqual(create_release.check_zip(zip_path), [])
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(
                sorted(archive.namelist()),
                sorted(
                    [
                        "flash_args",
                        "flasher_args.json",
                        *IMAGES.values(),
                        "merged-binary.bin",
                        "release.json",
                        "README.md",
                    ]
                ),
            )
            # ESP-IDF's files are in the ZIP as the build wrote them.
            for name in ("flash_args", "flasher_args.json", *IMAGES.values()):
                self.assertEqual(archive.read(name), (build / name).read_bytes(), name)
            return json.loads(archive.read("release.json")), archive.read("README.md").decode()

    def test_a_dev_zip(self):
        info, readme = self.check_contents("dev")
        self.assertEqual(
            info,
            {
                "project": "Project",
                "version": "1.2.3-dev+abc1234",
                "idf_version": "v5.5.2",
                "esptool_version": ESPTOOL_VERSION,
                "chip": "esp32s3",
                "board": "esp32s3-qemu",
                "build_type": "dev",
                "erase_first": False,
                "merged_image": "merged-binary.bin",
            },
        )
        self.assertNotIn("erase_flash", readme)
        self.assertNotIn("locks the chip", readme)

    def test_a_release_zip(self):
        info, readme = self.check_contents("release")
        self.assertEqual(info["build_type"], "release")
        self.assertTrue(info["erase_first"])
        self.assertEqual(info["version"], "1.2.3")
        self.assertIn("A release image locks the chip at its first boot", readme)
        self.assertIn("signed OTA", readme)
        self.assertIn("6. Press ERASE", readme)
        self.assertIn("get_security_info", readme)
        # Both esptool blocks start with the erase, so either one copied alone still erases.
        self.assertEqual(readme.count("python -m esptool --chip esp32s3 -p <port> erase_flash\n"), 2)

    def test_a_release_readme_makes_the_first_boot_a_step_of_its_own(self):
        _, readme = self.check_contents("release")
        self.assertIn("## The first boot", readme)
        self.assertIn(f"Leave it powered for at least {create_release.FIRST_BOOT_WAIT}", readme)
        self.assertIn("Only after the first boot: this command resets the unit", readme)
        self.assertLess(readme.index("## The first boot"), readme.index("## Check a unit"))

    def test_the_contents_table_says_the_merged_image_fills_the_gaps(self):
        _, readme = self.check_contents("dev")
        self.assertIn(
            "| `merged-binary.bin` | The images below in one file, written at 0x0. It fills the "
            "gaps between them too, NVS included. |",
            readme,
        )
        self.assertNotIn("The whole flash", readme)

    def test_a_dev_readme_says_which_ways_keep_nvs_before_the_ways(self):
        _, readme = self.check_contents("dev")
        intro = " ".join(readme_section(readme, "## Flash it").split())
        self.assertIn(
            "To keep the data the firmware has stored in the NVS partition, use the first esptool "
            "command or the LopTech flasher: they write the separate images. The second esptool "
            "command and the Flash Download Tool write the merged image, which erases that "
            "data.",
            intro,
        )

    def test_a_dev_readme_says_which_esptool_command_keeps_nvs(self):
        _, readme = self.check_contents("dev")
        esptool = readme_section(readme, "### esptool")
        keeps = esptool.index("This writes the separate images and keeps the data in NVS.")
        erases = esptool.index(
            "Or write the merged image instead. It fills the gaps between the images too, "
            "so it erases the data in NVS:"
        )
        self.assertLess(esptool.index('write_flash "@flash_args"'), keeps)
        self.assertLess(keeps, erases)
        self.assertLess(erases, esptool.index("write_flash 0x0 merged-binary.bin"))
        self.assertNotIn("the same flash in one file", readme)

    def test_the_readme_installs_esptool_on_each_os_without_pip_into_the_system_python(self):
        """The person flashing may have only the ZIP. Ubuntu 23.04 and later refuse a system pip install
        (PEP 668), so Linux gets pipx; macOS and Windows get the pip line of the project README."""
        for kind in ("dev", "release"):
            with self.subTest(kind=kind):
                _, readme = self.check_contents(kind)
                esptool = " ".join(readme_section(readme, "### esptool").split())
                self.assertIn("Needs Python 3 and esptool", esptool)
                self.assertIn(f"Linux: `pipx install esptool=={ESPTOOL_VERSION}`", esptool)
                self.assertIn(f"macOS: `python3 -m pip install esptool=={ESPTOOL_VERSION}`", esptool)
                self.assertIn('"Add python.exe to PATH"', esptool)
                self.assertIn(f"`py -m pip install esptool=={ESPTOOL_VERSION}`", esptool)
                self.assertIn('section "Host Tools"', esptool)
                self.assertNotIn("\npip install", readme)
                self.assertNotIn("```\npip install", readme)

    def test_the_install_lines_are_pinned_to_the_esptool_the_build_used(self):
        """esptool 4 and 5 differ, so the flashing esptool is the one that built the images."""
        with mock.patch.object(create_release, "esptool_version", lambda: "5.1.0"):
            _, readme = self.check_contents("dev")
        esptool = " ".join(readme_section(readme, "### esptool").split())
        self.assertEqual(esptool.count("esptool==5.1.0"), 3)
        self.assertNotIn(f"esptool=={ESPTOOL_VERSION}", esptool)
        self.assertNotRegex(esptool, r"install esptool[^=]")

    def test_the_readme_says_how_to_run_the_commands_when_esptool_came_from_pipx(self):
        """pipx puts esptool in a venv of its own, where python -m esptool does not find it. Every esptool
        version installs the esptool.py command there; only esptool 5 installs esptool too."""
        _, readme = self.check_contents("dev")
        esptool = " ".join(readme_section(readme, "### esptool").split())
        self.assertIn("With pipx, run `esptool.py` where the commands below say `python -m esptool`", esptool)

    def test_a_dev_readme_says_the_flash_download_tool_erases_nvs(self):
        _, readme = self.check_contents("dev")
        tool = readme_section(readme, "### Flash Download Tool")
        self.assertIn(") writes the merged image, so it erases the data in NVS:\n", tool)

    def test_a_dev_readme_says_the_flasher_keeps_nvs(self):
        _, readme = self.check_contents("dev")
        flasher = readme_section(readme, "### The LopTech flasher")
        self.assertIn("It writes the separate images, so it keeps the data in NVS.", flasher)

    def test_a_release_readme_says_nothing_of_keeping_nvs(self):
        # Every way erases the whole flash first, and after the erase both esptool commands write the same
        # flash.
        _, readme = self.check_contents("release")
        self.assertNotIn("the data in NVS", readme)
        self.assertIn("Or write the merged image instead, the same flash in one file:", readme)

    def readme(self, kind="dev", **build_options):
        """The README of a ZIP packed from a build made with build_options; the ZIP passes its check."""
        _, zip_path = self.pack(kind, **build_options)
        self.assertEqual(create_release.check_zip(zip_path), [])
        with zipfile.ZipFile(zip_path) as archive:
            return archive.read("README.md").decode()

    def test_a_dev_readme_with_an_nvs_image_says_the_separate_images_erase_it_too(self):
        readme = self.readme(extra_images={0x11000: ("nvs.bin", b"\x00" * 0x6000)})
        intro = " ".join(readme_section(readme, "## Flash it").split())
        self.assertIn(
            "Pick one of the three ways. Each one erases the data the firmware has stored in the "
            "NVS partition: the merged image fills the gaps between the images, and the separate "
            "images erase it too, because `flash_args` writes an image over it.",
            intro,
        )
        esptool = readme_section(readme, "### esptool")
        self.assertIn(
            "This writes the separate images, one of them over NVS, so it erases the data in NVS too.",
            esptool,
        )
        self.assertIn("Or write the merged image instead. It erases the data in NVS as well:", esptool)
        self.assertIn(
            ") writes the merged image, so it erases the data in NVS:\n",
            readme_section(readme, "### Flash Download Tool"),
        )
        self.assertIn(
            "It writes the separate images, which erase the data in NVS too.",
            readme_section(readme, "### The LopTech flasher"),
        )
        self.assertIn("written at 0x0. It fills the gaps between them too, NVS included. |", readme)
        self.assertNotIn("keeps", readme)

    def test_a_dev_readme_with_nvs_after_the_merged_image_says_the_merged_image_keeps_it(self):
        moved = TEMPLATE_PARTITIONS[1:] + (("nvs", 0x01, 0x02, 0xF30000, 0x6000, 0),)
        readme = self.readme(partitions=moved)
        intro = " ".join(readme_section(readme, "## Flash it").split())
        self.assertIn(
            "Pick one of the three ways. Each one keeps the data the firmware has stored in the "
            "NVS partition: the separate images do not reach it, and the merged image keeps it "
            "too, because it ends before that partition.",
            intro,
        )
        esptool = readme_section(readme, "### esptool")
        self.assertIn("This writes the separate images and keeps the data in NVS.", esptool)
        self.assertIn(
            "Or write the merged image instead. It ends before NVS, so it keeps the data in NVS too:", esptool
        )
        self.assertIn(
            ") writes the merged image, which keeps the data in NVS:\n",
            readme_section(readme, "### Flash Download Tool"),
        )
        self.assertIn(
            "It writes the separate images, so it keeps the data in NVS.",
            readme_section(readme, "### The LopTech flasher"),
        )
        self.assertIn("written at 0x0. It fills the gaps between them too. |", readme)
        self.assertNotIn("erases", readme)

    def test_a_dev_readme_with_no_nvs_partition_says_there_is_none(self):
        readme = self.readme(partitions=TEMPLATE_PARTITIONS[1:])
        intro = " ".join(readme_section(readme, "## Flash it").split())
        self.assertIn(
            "Pick one of the three ways. This build's partition table has no NVS partition, so "
            "there is no data in NVS to keep.",
            intro,
        )
        esptool = readme_section(readme, "### esptool")
        self.assertIn("Or write the merged image instead. It fills the gaps between the images too:", esptool)
        self.assertNotIn("This writes the separate images", esptool)
        self.assertIn(") writes the merged image:\n", readme_section(readme, "### Flash Download Tool"))
        self.assertNotIn("separate images", readme_section(readme, "### The LopTech flasher"))
        self.assertIn("written at 0x0. It fills the gaps between them too. |", readme)
        self.assertNotIn("the data in NVS", readme)

    def test_a_release_readme_says_nvs_is_in_the_merged_image_only_when_it_is(self):
        self.assertIn("It fills the gaps between them too, NVS included. |", self.readme("release"))
        readme = self.readme("release", partitions=TEMPLATE_PARTITIONS[1:])
        self.assertIn("written at 0x0. It fills the gaps between them too. |", readme)
        self.assertIn("Or write the merged image instead, the same flash in one file:", readme)

    def test_the_readme_gives_espressifs_own_esptool_commands(self):
        # The commands `idf.py build` prints, with the port added; the quotes keep @ from PowerShell.
        _, readme = self.check_contents("release")
        self.assertIn(
            "python -m esptool --chip esp32s3 -p <port> -b 460800 --before default_reset "
            '--after no_reset --no-stub write_flash "@flash_args"',
            readme,
        )
        self.assertIn("--after no_reset --no-stub write_flash 0x0 merged-binary.bin", readme)
        self.assertIn("SPI SPEED 80MHz and SPI MODE DIO", readme)
        self.assertIn("Tick DoNotChgBin", readme)
        self.assertIn("ChipType ESP32-S3", readme)
        shutil.rmtree(self.folder / "out")
        _, readme = self.check_contents("dev")
        self.assertIn('-b 460800 --before default_reset --after hard_reset write_flash "@flash_args"', readme)
        self.assertNotIn("--no-stub write_flash", readme)

    def test_nothing_of_the_old_format_is_left(self):
        for kind in ("dev", "release"):
            _, zip_path = self.pack(kind)
            with zipfile.ZipFile(zip_path) as archive:
                self.assertFalse({"flash.sh", "digest.bin"} & set(archive.namelist()))
                for name in ("flash_args", "flasher_args.json"):
                    text = archive.read(name).decode()
                    self.assertNotIn("--force", text)
                    self.assertNotIn("--encrypt", text)
                self.assertNotIn("security", json.loads(archive.read("flasher_args.json")))
            shutil.rmtree(self.folder / "out")

    def test_the_merged_image_holds_every_image_at_its_offset(self):
        build, zip_path = self.pack("release")
        with zipfile.ZipFile(zip_path) as archive:
            merged = archive.read("merged-binary.bin")
        for offset, name in IMAGES.items():
            data = (build / name).read_bytes()
            self.assertEqual(merged[offset : offset + len(data)], data, name)

    def test_the_zip_name(self):
        _, zip_path = self.pack("dev")
        self.assertEqual(zip_path.name, "Project_1.2.3-dev+abc1234.zip")
        info = {"project": "Project", "version": "1.2.3-dev+abc-dirty"}
        self.assertEqual(create_release.zip_name(info), "Project_1.2.3-dev+abc.zip")
        self.assertEqual(create_release.zip_name(info, " my test build "), "Project_my_test_build.zip")


class CheckZipTest(Fixture):
    def setUp(self):
        super().setUp()
        _, self.zip_path = self.pack("release")
        with zipfile.ZipFile(self.zip_path) as archive:
            self.release_json = json.loads(archive.read("release.json"))
            self.flasher = json.loads(archive.read("flasher_args.json"))
            self.flash_args = archive.read("flash_args").decode()

    def problems(self, **changes):
        return create_release.check_zip(self.rewrite(self.zip_path, **changes))

    def test_an_old_flash_script_is_reported(self):
        self.assertEqual(self.problems(add={"flash.sh": "#!/bin/bash"}), ["not expected: flash.sh"])

    def test_a_missing_image_is_reported(self):
        self.assertEqual(self.problems(drop=("ota_data_initial.bin",)), ["missing: ota_data_initial.bin"])

    def test_force_and_encrypt_are_reported(self):
        flash_args = self.flash_args.replace("--flash_mode", "--force --encrypt --flash_mode")
        self.assertEqual(
            self.problems(replace={"flash_args": flash_args}),
            ["--force in the flash arguments", "--encrypt in the flash arguments"],
        )
        self.flasher["write_flash_args"].insert(0, "--force")
        self.assertEqual(
            self.problems(replace={"flasher_args.json": json.dumps(self.flasher)}),
            ["--force in the flash arguments"],
        )

    def test_an_encrypted_image_and_a_security_section_are_reported(self):
        self.flasher["app"]["encrypted"] = "true"
        self.flasher["security"] = {"secure_boot": True}
        self.assertEqual(
            self.problems(replace={"flasher_args.json": json.dumps(self.flasher)}),
            [
                "flasher_args.json marks app encrypted: the first flash must be plain",
                "flasher_args.json has a security section, which ESP-IDF never writes",
            ],
        )

    def test_a_release_build_without_the_bootloader_option_is_reported(self):
        # What ESP-IDF writes for a Secure Boot build without CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT.
        shutil.rmtree(self.folder / "out")
        _, zip_path = self.pack("release", bootloader_listed=False)
        problems = create_release.check_zip(zip_path)
        self.assertEqual(len(problems), 1)
        self.assertIn("does not list bootloader/bootloader.bin at 0x0", problems[0])
        self.assertIn("CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT", problems[0])

    def test_flash_args_and_flasher_args_must_list_the_same_images(self):
        del self.flasher["flash_files"]["0x17000"]
        self.assertEqual(
            self.problems(replace={"flasher_args.json": json.dumps(self.flasher)}),
            ["flash_args and flasher_args.json list different images"],
        )

    def test_a_merged_image_that_differs_is_reported(self):
        with zipfile.ZipFile(self.zip_path) as archive:
            merged = bytearray(archive.read("merged-binary.bin"))
        merged[0x20000] ^= 0xFF
        self.assertEqual(
            self.problems(replace={"merged-binary.bin": bytes(merged)}),
            ["merged-binary.bin does not hold Project.bin at 0x20000"],
        )

    def zip_with_readme_for(self, kept, **build_options):
        """A dev ZIP whose README is the one for another NVS layout than its own."""
        build, zip_path = self.pack("dev", **build_options)
        with zipfile.ZipFile(zip_path) as archive:
            info = json.loads(archive.read("release.json"))
        flasher = json.loads((build / "flasher_args.json").read_text())
        _, files = create_release.parse_flash_args((build / "flash_args").read_text())
        readme = create_release.readme_text(info, flasher, files, kept)
        return self.rewrite(zip_path, replace={"README.md": readme})

    def test_a_readme_whose_nvs_notes_disagree_with_the_zip_is_reported(self):
        # The template's text in a ZIP whose flash_args writes an NVS image, and the reverse.
        wrong = [
            self.zip_with_readme_for(
                create_release.NvsKept(True, False), extra_images={0x11000: ("nvs.bin", b"\x00" * 0x6000)}
            ),
            self.zip_with_readme_for(create_release.NvsKept(True, True)),
        ]
        for zip_path in wrong:
            problems = create_release.check_zip(zip_path)
            self.assertEqual(len(problems), 1, problems)
            self.assertIn(
                "README.md: its notes on the data in NVS do not match "
                "partition_table/partition-table.bin and flash_args",
                problems[0],
            )

    def test_a_readme_that_also_says_the_opposite_is_reported(self):
        _, zip_path = self.pack("dev", extra_images={0x11000: ("nvs.bin", b"\x00" * 0x6000)})
        with zipfile.ZipFile(zip_path) as archive:
            readme = archive.read("README.md").decode()
        added = readme + "\nIt writes the separate images, so it keeps the data in NVS.\n"
        problems = create_release.check_zip(self.rewrite(zip_path, replace={"README.md": added}))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("its notes on the data in NVS do not match", problems[0])
        self.assertIn("so it keeps the data in NVS.", problems[0])

    def test_a_release_readme_that_says_the_merged_image_holds_missing_nvs_is_reported(self):
        shutil.rmtree(self.folder / "out")
        build, zip_path = self.pack("release", partitions=TEMPLATE_PARTITIONS[1:])
        with zipfile.ZipFile(zip_path) as archive:
            readme = archive.read("README.md").decode()
        stale = readme.replace("between them too. |", "between them too, NVS included. |")
        self.assertNotEqual(stale, readme)
        problems = create_release.check_zip(self.rewrite(zip_path, replace={"README.md": stale}))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("its notes on the data in NVS do not match", problems[0])

    def test_a_release_json_without_its_types_or_a_readme_that_is_not_text_still_gets_a_report(self):
        del self.release_json["merged_image"]
        self.release_json["build_type"] = "other"
        self.assertEqual(
            self.problems(replace={"release.json": json.dumps(self.release_json)}),
            [
                "release.json has no merged_image",
                "release.json: build_type is 'other', not one of dev, release",
            ],
        )
        problems = self.problems(replace={"README.md": b"\xff\xfe"})
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("its notes on the data in NVS do not match", problems[0])

    def test_flash_args_without_the_partition_table_is_reported(self):
        drop = "partition_table/partition-table.bin"
        del self.flasher["flash_files"]["0x10000"]
        flash_args = "".join(line + "\n" for line in self.flash_args.splitlines() if drop not in line)
        replace = {"flash_args": flash_args, "flasher_args.json": json.dumps(self.flasher)}
        self.assertEqual(
            self.problems(replace=replace, drop=(drop,)),
            [
                "flash_args does not list partition_table/partition-table.bin, which the README's "
                "NVS notes are read from"
            ],
        )

    def test_release_json_fields_are_checked(self):
        del self.release_json["esptool_version"]
        self.release_json["erase_first"] = False
        self.assertEqual(
            self.problems(replace={"release.json": json.dumps(self.release_json)}),
            [
                "release.json has no esptool_version",
                "release.json: erase_first must be true for a release build",
            ],
        )


class ReadTest(unittest.TestCase):
    def test_flash_args_is_read_the_way_esptool_reads_an_at_file(self):
        options, files = create_release.parse_flash_args(
            "--flash_mode dio --flash_size 16MB\n0x20000 'my app.bin'\n0x0 bootloader/bootloader.bin\n"
        )
        self.assertEqual(options, ["--flash_mode", "dio", "--flash_size", "16MB"])
        self.assertEqual(files, [(0x0, "bootloader/bootloader.bin"), (0x20000, "my app.bin")])

    def test_an_offset_without_a_file_is_an_error(self):
        with self.assertRaises(create_release.CheckError):
            create_release.parse_flash_args("--flash_size 16MB\n0x0\n")

    def test_the_board_is_the_boards_file_in_the_sdkconfig_chain(self):
        description = {
            "config_defaults": "/p/sdkconfig.defaults;/p/boards/esp32s3-n16r8.defaults;/p/sdkconfig.release"
        }
        self.assertEqual(create_release.board_of(description), "esp32s3-n16r8")
        with self.assertRaises(create_release.SetupError):
            create_release.board_of({"config_defaults": "/p/sdkconfig.defaults"})

    def test_the_build_type_follows_secure_boot_and_flash_encryption(self):
        self.assertEqual(create_release.build_type({"CONFIG_SECURE_BOOT": "y"}), "release")
        # Flash encryption alone also burns a key for good: the release README and erase_first.
        self.assertEqual(create_release.build_type({"CONFIG_SECURE_FLASH_ENC_ENABLED": "y"}), "release")
        self.assertEqual(create_release.build_type({}), "dev")

    def test_a_number_with_a_leading_zero_is_not_an_offset(self):
        options, files = create_release.parse_flash_args("--flash_freq 08 0x0 bootloader/bootloader.bin\n")
        self.assertEqual(options, ["--flash_freq", "08"])
        self.assertEqual(files, [(0x0, "bootloader/bootloader.bin")])

    def test_the_chip_name(self):
        self.assertEqual(create_release.chip_name("esp32s3"), "ESP32-S3")
        self.assertEqual(create_release.chip_name("esp32"), "ESP32")

    def test_the_release_overlay_lists_the_bootloader_in_espressifs_files(self):
        overlay = (REPO_ROOT / "sdkconfig.release").read_text(encoding="utf-8").splitlines()
        self.assertIn("CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT=y", overlay)


class NvsTest(unittest.TestCase):
    def test_the_nvs_partitions_are_read_from_the_binary_table(self):
        # nvs_keys is data too, with another subtype; the MD5 entry and the 0xff end are not partitions.
        self.assertEqual(
            create_release.nvs_partitions(partition_table(TEMPLATE_PARTITIONS)), [(0x11000, 0x6000)]
        )
        second = ("nvs2", 0x01, 0x02, 0xF30000, 0x4000, 0)
        self.assertEqual(
            create_release.nvs_partitions(partition_table(TEMPLATE_PARTITIONS + (second,))),
            [(0x11000, 0x6000), (0xF30000, 0x4000)],
        )
        self.assertEqual(create_release.nvs_partitions(partition_table(TEMPLATE_PARTITIONS[1:])), [])

    TEMPLATE_FLASH_ARGS = (
        "--flash_mode dio --flash_freq 80m --flash_size 16MB\n"
        "0x0 bootloader/bootloader.bin\n0x20000 Project.bin\n"
        "0x10000 partition_table/partition-table.bin\n"
        "0x17000 ota_data_initial.bin\n"
    )
    SIZES = {
        "bootloader/bootloader.bin": 0x5000,
        "partition_table/partition-table.bin": 0xC00,
        "ota_data_initial.bin": 0x2000,
        "Project.bin": 0x40000,
        "nvs.bin": 0x6000,
    }

    def kept(self, flash_args, nvs=((0x11000, 0x6000),)):
        """What nvs_kept says for a flash_args text, with the merged image ending where its last image
        ends."""
        _, files = create_release.parse_flash_args(flash_args)
        images = [(offset, self.SIZES[name]) for offset, name in files]
        return create_release.nvs_kept(list(nvs), images, max(offset + size for offset, size in images))

    def test_the_template_layout_keeps_nvs_with_the_separate_images_only(self):
        self.assertEqual(self.kept(self.TEMPLATE_FLASH_ARGS), (True, False))

    def test_an_nvs_image_in_flash_args_erases_nvs_both_ways(self):
        # nvs_create_partition_image(nvs ... FLASH_IN_PROJECT) lists the NVS image with the app.
        self.assertEqual(self.kept(self.TEMPLATE_FLASH_ARGS + "0x11000 nvs.bin\n"), (False, False))

    def test_nvs_after_the_merged_image_keeps_nvs_both_ways(self):
        self.assertEqual(self.kept(self.TEMPLATE_FLASH_ARGS, nvs=[(0xF30000, 0x6000)]), (True, True))

    def test_an_image_that_ends_where_nvs_starts_keeps_it(self):
        # The partition table, padded to a whole sector, ends at 0x11000, the first byte of NVS.
        self.SIZES = dict(self.SIZES, **{"partition_table/partition-table.bin": 0x1000})
        self.assertEqual(self.kept(self.TEMPLATE_FLASH_ARGS), (True, False))
        self.assertEqual(
            self.kept("0x0 bootloader/bootloader.bin\n0x10000 partition_table/partition-table.bin\n"),
            (True, True),
        )

    def test_with_no_nvs_partition_there_is_nothing_to_keep(self):
        self.assertIsNone(self.kept(self.TEMPLATE_FLASH_ARGS, nvs=[]))

    def test_a_table_that_is_not_a_partition_table_is_an_error(self):
        for table in (b"\x01" * 0xC00, partition_table(TEMPLATE_PARTITIONS)[:0x40]):
            with self.assertRaises(create_release.CheckError):
                create_release.nvs_partitions(table)


class MainTest(Fixture):
    def run_main(self, *argv):
        with (
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            code = create_release.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_pack_and_check(self):
        build = make_build(self.folder / "build", "release")
        code, output = self.run_main("--build-dir", str(build), "--output-dir", str(self.folder / "out"))
        self.assertEqual(code, 0, output)
        self.assertIn("check PASSED", output)
        code, output = self.run_main("--check", str(self.folder / "out" / "Project_1.2.3.zip"))
        self.assertEqual(code, 0, output)

    def test_a_bad_zip_fails_the_check(self):
        _, zip_path = self.pack("dev")
        code, output = self.run_main("--check", str(self.rewrite(zip_path, add={"digest.bin": b"x"})))
        self.assertEqual(code, 1)
        self.assertIn("not expected: digest.bin", output)

    def test_setup_errors(self):
        self.assertEqual(self.run_main("--check", str(self.folder / "none.zip"))[0], 2)
        self.assertEqual(self.run_main("--build-dir", str(self.folder / "none"))[0], 2)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            create_release.main([])


if __name__ == "__main__":
    unittest.main()
