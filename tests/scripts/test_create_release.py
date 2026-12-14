"""Tests for scripts/create_release.py: the release ZIP and its check, on made-up build folders.

The build and `idf.py merge-bin` are stood in for here; the "Release boot in QEMU" and "Dev ZIP in QEMU" PR
checks pack real builds with this script and flash the ZIPs with esptool.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import create_release  # noqa: E402

# Offsets and files as ESP-IDF lists them for the template's partition table, in ESP-IDF's order.
IMAGES = {
    0x0: "bootloader/bootloader.bin",
    0x20000: "Project.bin",
    0x10000: "partition_table/partition-table.bin",
    0x17000: "ota_data_initial.bin",
}
ESPTOOL_VERSION = "4.14.0"


def make_build(folder, kind, bootloader_listed=True):
    """A build folder as ESP-IDF 5.5 leaves it, with made-up images. Returns the folder."""
    folder.mkdir(parents=True)
    images = {offset: name for offset, name in IMAGES.items() if bootloader_listed or offset != 0x0}
    for index, name in enumerate(IMAGES.values()):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(bytes([index + 1]) * (0x800 + 0x100 * index))
    chain = ["/p/sdkconfig.defaults", "/p/boards/esp32s3-qemu.defaults"]
    if kind == "release":
        chain.append("/p/sdkconfig.release")
    (folder / "project_description.json").write_text(json.dumps({
        "project_name": "Project",
        "project_version": "1.2.3" if kind == "release" else "1.2.3-dev+abc1234",
        "project_path": "/p",
        "git_revision": "v5.5.2",
        "target": "esp32s3",
        "config_defaults": ";".join(chain),
    }))
    (folder / "sdkconfig").write_text("CONFIG_SECURE_BOOT=y\n" if kind == "release"
                                      else "# CONFIG_SECURE_BOOT is not set\n")
    # What ESP-IDF 5.5.2 writes: a Secure Boot build keeps the signed bootloader's flash size, does not reset
    # the chip after the write and runs no stub.
    size = "keep" if kind == "release" else "16MB"
    (folder / "flash_args").write_text(
        f"--flash_mode dio --flash_freq 80m --flash_size {size}\n"
        + "".join(f"{offset:#x} {name}\n" for offset, name in images.items()))
    flasher = {
        "write_flash_args": ["--flash_mode", "dio", "--flash_size", size, "--flash_freq", "80m"],
        "flash_settings": {"flash_mode": "dio", "flash_size": size, "flash_freq": "80m"},
        "flash_files": {f"{offset:#x}": name for offset, name in images.items()},
        "app": {"offset": "0x20000", "file": "Project.bin", "encrypted": "false"},
        "extra_esptool_args": {"after": "no_reset" if kind == "release" else "hard_reset",
                               "before": "default_reset", "stub": kind != "release", "chip": "esp32s3"},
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
        build = make_build(self.folder / f"build_{kind}_{len(list(self.folder.iterdir()))}", kind,
                           **build_options)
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
            self.assertEqual(sorted(archive.namelist()), sorted([
                "flash_args", "flasher_args.json", *IMAGES.values(), "merged-binary.bin", "release.json",
                "README.md"]))
            # ESP-IDF's files are in the ZIP as the build wrote them.
            for name in ("flash_args", "flasher_args.json", *IMAGES.values()):
                self.assertEqual(archive.read(name), (build / name).read_bytes(), name)
            return json.loads(archive.read("release.json")), archive.read("README.md").decode()

    def test_a_dev_zip(self):
        info, readme = self.check_contents("dev")
        self.assertEqual(info, {
            "project": "Project", "version": "1.2.3-dev+abc1234", "idf_version": "v5.5.2",
            "esptool_version": ESPTOOL_VERSION, "chip": "esp32s3", "board": "esp32s3-qemu", "build_type": "dev",
            "erase_first": False, "merged_image": "merged-binary.bin"})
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
        self.assertIn("| `merged-binary.bin` | The images below in one file, written at 0x0. It fills the gaps "
                      "between them too, NVS included. |", readme)
        self.assertNotIn("The whole flash", readme)

    def test_a_dev_readme_says_which_ways_keep_nvs_before_the_ways(self):
        _, readme = self.check_contents("dev")
        intro = " ".join(readme_section(readme, "## Flash it").split())
        self.assertIn("To keep the data the firmware has stored in the NVS partition, use the first esptool "
                      "command or the LopTech flasher: they write the separate images. The second esptool "
                      "command and the Flash Download Tool write the merged image, which erases that data.", intro)

    def test_a_dev_readme_says_which_esptool_command_keeps_nvs(self):
        _, readme = self.check_contents("dev")
        esptool = readme_section(readme, "### esptool")
        keeps = esptool.index("This writes the separate images and keeps the data in NVS.")
        erases = esptool.index("Or write the merged image instead. It fills the gaps between the images too, so it "
                               "erases the data in NVS:")
        self.assertLess(esptool.index('write_flash "@flash_args"'), keeps)
        self.assertLess(keeps, erases)
        self.assertLess(erases, esptool.index("write_flash 0x0 merged-binary.bin"))
        self.assertNotIn("the same flash in one file", readme)

    def test_a_dev_readme_says_the_flash_download_tool_erases_nvs(self):
        _, readme = self.check_contents("dev")
        tool = readme_section(readme, "### Flash Download Tool")
        self.assertIn(") writes the merged image, so it erases the data in NVS:\n", tool)

    def test_a_dev_readme_says_the_flasher_keeps_nvs(self):
        _, readme = self.check_contents("dev")
        flasher = readme_section(readme, "### The LopTech flasher")
        self.assertIn("It writes the separate images, so it keeps the data in NVS.", flasher)

    def test_a_release_readme_says_nothing_of_keeping_nvs(self):
        # Every way erases the whole flash first, and after the erase both esptool commands write the same flash.
        _, readme = self.check_contents("release")
        self.assertNotIn("the data in NVS", readme)
        self.assertIn("Or write the merged image instead, the same flash in one file:", readme)

    def test_the_readme_gives_espressifs_own_esptool_commands(self):
        # The commands `idf.py build` prints, with the port added; the quotes keep @ from PowerShell.
        _, readme = self.check_contents("release")
        self.assertIn('python -m esptool --chip esp32s3 -p <port> -b 460800 --before default_reset '
                      '--after no_reset --no-stub write_flash "@flash_args"', readme)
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
            self.assertEqual(merged[offset:offset + len(data)], data, name)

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
        self.assertEqual(self.problems(replace={"flash_args": flash_args}),
                         ["--force in the flash arguments", "--encrypt in the flash arguments"])
        self.flasher["write_flash_args"].insert(0, "--force")
        self.assertEqual(self.problems(replace={"flasher_args.json": json.dumps(self.flasher)}),
                         ["--force in the flash arguments"])

    def test_an_encrypted_image_and_a_security_section_are_reported(self):
        self.flasher["app"]["encrypted"] = "true"
        self.flasher["security"] = {"secure_boot": True}
        self.assertEqual(self.problems(replace={"flasher_args.json": json.dumps(self.flasher)}), [
            "flasher_args.json marks app encrypted: the first flash must be plain",
            "flasher_args.json has a security section, which ESP-IDF never writes"])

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
        self.assertEqual(self.problems(replace={"flasher_args.json": json.dumps(self.flasher)}),
                         ["flash_args and flasher_args.json list different images"])

    def test_a_merged_image_that_differs_is_reported(self):
        with zipfile.ZipFile(self.zip_path) as archive:
            merged = bytearray(archive.read("merged-binary.bin"))
        merged[0x20000] ^= 0xFF
        self.assertEqual(self.problems(replace={"merged-binary.bin": bytes(merged)}),
                         ["merged-binary.bin does not hold Project.bin at 0x20000"])

    def test_release_json_fields_are_checked(self):
        del self.release_json["esptool_version"]
        self.release_json["erase_first"] = False
        self.assertEqual(self.problems(replace={"release.json": json.dumps(self.release_json)}), [
            "release.json has no esptool_version",
            "release.json: erase_first must be true for a release build"])


class ReadTest(unittest.TestCase):
    def test_flash_args_is_read_the_way_esptool_reads_an_at_file(self):
        options, files = create_release.parse_flash_args(
            "--flash_mode dio --flash_size 16MB\n0x20000 'my app.bin'\n0x0 bootloader/bootloader.bin\n")
        self.assertEqual(options, ["--flash_mode", "dio", "--flash_size", "16MB"])
        self.assertEqual(files, [(0x0, "bootloader/bootloader.bin"), (0x20000, "my app.bin")])

    def test_an_offset_without_a_file_is_an_error(self):
        with self.assertRaises(create_release.CheckError):
            create_release.parse_flash_args("--flash_size 16MB\n0x0\n")

    def test_the_board_is_the_boards_file_in_the_sdkconfig_chain(self):
        description = {"config_defaults": "/p/sdkconfig.defaults;/p/boards/esp32s3-n16r8.defaults;"
                                          "/p/sdkconfig.release"}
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


class MainTest(Fixture):
    def run_main(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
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
