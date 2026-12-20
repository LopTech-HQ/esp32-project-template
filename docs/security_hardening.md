# Security Hardening

What a release build does to an ESP32-S3, what can never be undone afterwards, and the order to do things in.
Read it before the first release unit is powered on. The short reference is
`docs/standards/security-and-release.md`, and the build and release steps are in
[release_process.md](release_process.md).

- **Chip:** ESP32-S3 only. [Other chips](#other-chips) says what differs.
- **Versions:** ESP-IDF v5.5.2, esptool 4.14.0, QEMU 9.2.2 (the dev container's versions).
- **Irreversible** marks a step that burns an eFuse or locks a unit. An eFuse bit goes from 0 to 1 once and
  never back. No tool, command or update undoes any of them.
- **Open** marks a point the sources do not settle. Each one is also in [Open points](#open-points).

Sources are named where a fact is stated:

| Mark | Source |
| --- | --- |
| [FE], [SB], [SEC], [WF], [NVS] | ESP-IDF v5.5.2 documentation pages for the ESP32-S3, listed in [Sources](#sources) |
| `src:` | A file in ESP-IDF at tag v5.5.2, path relative to `components/` |
| `esptool:` | A file of esptool 4.14.0 |
| (QEMU) | Seen in QEMU 9.2.2 with the scripts in [QEMU](#qemu). QEMU runs a real ROM image of the chip (`esp32s3-20210327`), so what the ROM answers there is what a chip with that ROM answers |
| (board) | Seen on a spare ESP32-S3 (QFN56, revision v0.2, ROM `esp32s3-20210327`, 16 MB flash, 8 MB PSRAM) locked by this template's release build on 2026-12-20; the results are in [The spare-board run](#the-spare-board-run) |

---

## Rule one: test on a spare board first

Everything in this guide that is marked **Irreversible** is done on a spare board before it is done on any
unit that matters. The spare board is a board you can afford to lose: it stays locked for good and is never
used for development again. [The release flow](#the-release-flow) puts that test before the first irreversible
step, and every other procedure here repeats it as a step of its own.

Dev boards never get a secured image. There is no development-mode flash encryption config in this template
and none should be added: a dev board that runs a release image once is a locked board. Development and all
tests use the dev and test builds, which have no Secure Boot and no flash encryption.

---

## What a release unit protects

`sdkconfig.release` turns on two features that work together:

- **Secure Boot V2** (RSA-3072). The ROM only starts a bootloader signed with a key whose digest is in the
  chip's eFuses, and the bootloader only starts an app signed the same way. An update is checked the same way
  before it is accepted (`CONFIG_SECURE_SIGNED_ON_UPDATE`). [SB]
- **Flash encryption, release mode** (XTS-AES-128). The bootloader, the partition table, `otadata`,
  `nvs_keys`, every app partition and every partition flagged `encrypted` are stored encrypted. In
  `custom_partitions.csv` the flagged ones are `nvs_keys` and `coredump`. The key is
  made on the chip at the first boot and software can never read it. [FE, "Flash Encryption Process",
  "Encrypted Partitions"]

Flash encryption alone does not cover NVS data: see [NVS encryption](#nvs-encryption).

**Not protected.** Flash encryption covers only the partitions listed above. With this template's
`custom_partitions.csv`, these stay plain text on a locked unit:

- `storage` (SPIFFS). It cannot be encrypted: SPIFFS refuses a partition that has the `encrypted` flag
  (`src: spiffs/esp_spiffs.c`, `esp_spiffs_init()`: "spiffs can not run on encrypted partition"). Keep
  secrets and certificates out of it. NVS is the encrypted store.
- `phy_init`, and the page headers of `nvs` [NVS].

**Core dumps are encrypted.** Core dumps to flash are on in every build (`sdkconfig.defaults`), and a dump
holds the task stacks at the moment of the crash. It is written encrypted only when its partition has the
`encrypted` flag (`src: espcoredump/src/core_dump_flash.c`), so `coredump` has it. A dump on a locked unit
cannot be read over serial any more; only the app can read it and send it out through the product's own
channel. A partition added later that holds anything private needs the flag too, and a file system that
can run on an encrypted partition.

What becomes impossible on a unit after its first boot:

| No longer possible | Why |
| --- | --- |
| Reading the firmware or the NVS data out of flash | It is encrypted with a key that cannot be read |
| Running a bootloader or an app that is not signed with your key | Secure Boot |
| Flashing a new image over serial | The chip made its own key, so nothing outside the chip can encrypt for it. See [Serial after release](#serial-after-release) |
| Debugging over JTAG, on the pins or over USB | See [JTAG](#jtag) |
| Reading or burning eFuses with `espefuse.py` | Secure download mode refuses it |
| Reading flash, RAM or registers over serial | Secure download mode refuses it |
| Using the unit as a dev board again | All of the above |
| Adding a signing key | The unused key slots are revoked. See [Signing keys](#signing-keys) |

---

## What the first boot burns

Nobody burns eFuses by hand in this template's flow and no script here does it. A blank unit is flashed with
plain images, and the chip secures itself: the bootloader at its first boot, then the app at its first start.
This is the complete list for the current `sdkconfig.release`. **Every row is irreversible.** eFuse names and
bit positions are from `src: efuse/esp32s3/esp_efuse_table.csv`, key purpose numbers from
`src: efuse/esp32s3/include/esp_efuse_chip.h`.

Burned by the bootloader when it enables Secure Boot
(`src: bootloader_support/src/secure_boot_v2/secure_boot.c`, `esp_secure_boot_v2_permanently_enable()`;
`src: bootloader_support/src/esp32s3/secure_boot_secure_features.c`):

| eFuse | Value | What it does |
| --- | --- | --- |
| `KEY0`, `KEY_PURPOSE_0` | digest, 9 | The SHA-256 digest of the signing key's public key, with purpose `SECURE_BOOT_DIGEST0`. Both are write-protected (`WR_DIS` bits 23 and 8) |
| `SECURE_BOOT_KEY_REVOKE1`, `SECURE_BOOT_KEY_REVOKE2` | 1 | Revokes the two key slots the bootloader's signature does not use. No key can ever be put there |
| `SECURE_BOOT_EN` | 1 | The ROM verifies the bootloader's signature on every boot |
| `DIS_PAD_JTAG` | 1 | JTAG on the pins is off for good. ESP-IDF also calls this field `HARD_DIS_JTAG` |
| `DIS_USB_JTAG` | 1 | JTAG over the USB Serial/JTAG port is off for good |
| `SOFT_DIS_JTAG` | 7 | The software-controlled JTAG switch is set to off as well |
| `DIS_DIRECT_BOOT` | 1 | No direct boot around the bootloader. The docs call it `DIS_LEGACY_SPI_BOOT` |
| `ENABLE_SECURITY_DOWNLOAD` | 1 | Download mode is secure download mode from now on |

Burned by the bootloader when it enables flash encryption, in the same first boot
(`src: bootloader_support/src/flash_encryption/flash_encrypt.c`, `esp_flash_encrypt_init()` and
`esp_flash_encrypt_enable()`; `src: bootloader_support/src/esp32s3/flash_encryption_secure_features.c`):

| eFuse | Value | What it does |
| --- | --- | --- |
| `KEY1`, `KEY_PURPOSE_1` | random key, 4 | The flash encryption key, from the chip's random number generator, with purpose `XTS_AES_128_KEY`. Write-protected (`WR_DIS` bits 24 and 9) |
| `RD_DIS` | bit 1 | Read-protects `KEY1`: only the flash hardware can use the key |
| `DIS_DOWNLOAD_MANUAL_ENCRYPT` | 1 | Download mode can no longer encrypt data for the chip |
| `DIS_DOWNLOAD_ICACHE`, `DIS_DOWNLOAD_DCACHE` | 1 | No flash cache in download mode, so download mode cannot read decrypted flash |
| `WR_DIS` | bit 0 | Write-protects `RD_DIS`: no eFuse can be read-protected after this. This is why a key that must be unreadable has to be in the chip before the first boot |
| `WR_DIS` | bit 2 | Write-protects a group of eFuses in the state they are in: `DIS_ICACHE`, `DIS_DCACHE`, `DIS_DOWNLOAD_ICACHE`, `DIS_DOWNLOAD_DCACHE`, `DIS_FORCE_DOWNLOAD`, `DIS_USB_OTG`, `DIS_TWAI`, `DIS_APP_CPU`, `DIS_PAD_JTAG`, `DIS_DOWNLOAD_MANUAL_ENCRYPT`, `DIS_USB_JTAG`, `DIS_USB_SERIAL_JTAG`, `STRAP_JTAG_SEL`, `USB_PHY_SEL`. Those still at 0 stay 0 for good |
| `SPI_BOOT_CRYPT_CNT` | 7 | Flash encryption is on. All three bits are set, so it can never be turned off again |

Burned by the app at its first start (`src: efuse/src/esp_efuse_startup.c`, `init_efuse()`):

| eFuse | Value | What it does |
| --- | --- | --- |
| `UART_PRINT_CONTROL` | 3 | The ROM prints no boot log on UART0 any more (`CONFIG_BOOT_ROM_LOG_ALWAYS_OFF`). If the field already holds another value, the app fails at startup instead (`src: efuse/esp32s3/esp_efuse_fields.c`, `esp_efuse_set_rom_log_scheme()`) |

The app also sets `ENABLE_SECURITY_DOWNLOAD` again, which changes nothing here, and checks that the key
blocks and the unused key slots are protected (`esp_secure_boot_init_checks()`,
`esp_flash_encryption_init_checks()`).

The two bootloader tables, and the app's table where the app starts, are what QEMU's eFuse file holds after
a first boot of the release image, and `scripts/checks/check_release_boot_qemu.py` fails when they differ (QEMU). On
a blank chip the digest goes to `KEY0` and the flash key to `KEY1`; a chip with a key block already in use
gets the next free blocks.

One point where the docs and the code differ: [FE, "Release Mode"] says the bootloader write-protects
`SPI_BOOT_CRYPT_CNT`. The v5.5.2 code sets all three bits and leaves the write-protect bit (`WR_DIS` bit 4)
alone, because a field with every bit set cannot change any more
(`src: bootloader_support/src/flash_encrypt.c`, `esp_flash_encryption_init_checks()`). QEMU shows the same:
counter 7, `WR_DIS` bit 4 clear. The effect is the same either way.

---

## The release flow

In this order. Steps 1 to 4 can be repeated as often as needed. From step 6 on, nothing can be taken back.

1. **Decide what cannot change later.** Before the first unit ships, decide: how many signing keys (see
   [Signing keys](#signing-keys)), whether units must ever be reflashed over serial (see
   [The other option](#the-other-option-units-that-must-be-reflashed-over-serial)), and which NVS scheme (see
   [NVS encryption](#nvs-encryption)). All three are fixed by the first boot.
2. **Make the signing key and store its master copy.** [release_process.md](release_process.md), "Signing Key
   Management".
3. **Build the release.** [release_process.md](release_process.md), "Versions and changelog" and "Release
   Build". The build checks the tag, the version and the changelog, and that no test hook is on.
4. **Rehearse in QEMU.** `./scripts/checks/check_release_boot_qemu.py` builds a release image with a throwaway key
   and checks what its first boot burns. It needs no board. See [QEMU](#qemu).
5. **Test on a spare board first.** Flash the release ZIP you are about to ship to one spare board and go
   through [Test the image you sign](#test-the-image-you-sign-the-spare-board-checklist), every line. The
   spare board is locked for good by this, which is what it is for. Do not go on while a line fails: fix,
   build again, and use another spare board.
6. **Irreversible. Flash the production units**, as described in
   [Flashing a blank unit](#flashing-a-blank-unit). Each unit is blank: erased flash, blank eFuses. esptool
   leaves the unit in download mode when it is done (`--after no_reset`, as ESP-IDF sets it for this build).
7. **Irreversible. Let each unit boot once, with stable power.** Unplug it and plug it in again, or press
   RESET, once, then leave it powered for at least 2 minutes with nothing on its port: esptool, and possibly a
   serial monitor or the flasher, resets the chip when it connects. The first boot burns the eFuses in
   [What the first boot burns](#what-the-first-boot-burns) and encrypts the flash in place. "Do not interrupt
   power to the ESP32-S3 while the first boot encryption pass is running" [FE, "Key Points About Flash
   Encryption"]. A release unit prints nothing, so only the time tells when it is done. It took about 11 s on
   the spare board (board); the 2 minutes are the margin.
8. **Check each unit.** `esptool.py --no-stub get_security_info` must show the state in
   [Serial after release](#serial-after-release). A unit that shows anything else does not ship.
9. **Update only by signed OTA.** See [Updates](#updates).

### Flashing a blank unit

The chip secures itself, so the images are written plain, with no eFuse burned from the PC. The release ZIP
is in Espressif's standard format ([release_process.md](release_process.md), "Release ZIP Contents"), and the
`README.md` in it has every step. Three standard ways, each one on an erased flash:

1. **esptool, on any OS.** Install it as the ZIP's `README.md` says (one line per OS), then in the
   unpacked ZIP:

   ```bash
   python -m esptool --chip esp32s3 -p <port> erase_flash
   python -m esptool --chip esp32s3 -p <port> -b 460800 --before default_reset --after no_reset --no-stub \
       write_flash "@flash_args"
   ```

   `flash_args` is ESP-IDF's own file: the images with their offsets, the bootloader at 0x0 included
   (`CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT` in `sdkconfig.release`). `write_flash 0x0 merged-binary.bin`
   writes the same flash from one file. The write command is the one `idf.py build` prints for a release
   build, with the port added: ESP-IDF sets `--after no_reset` and `--no-stub` when Secure Boot or flash
   encryption is on. The erase runs with the stub, which a blank chip loads; on a locked unit esptool runs no
   stub and refuses the erase ("ROM does not support function erase_flash", QEMU).
2. **Espressif's Flash Download Tool, on Windows** [FDT]. In `configure/esp32s3/security.conf` (the tool
   creates it at its first start), `secure_boot_en`, `flash_encryption_en` and `flash_force_write_enable` stay
   `False`, their defaults. Then `merged-binary.bin` at 0x0, DoNotChgBin on, ERASE, START. With DoNotChgBin off
   the tool rewrites the SPI mode and speed inside the images, which changes the signed bootloader. With
   `flash_force_write_enable` off, the tool checks for flash encryption and Secure Boot, and an error may pop
   up on a chip that has them [FDT]. Whether the tool resets the unit after START is not stated, so the ZIP's
   README says to wait 2 minutes after it finishes before the reset of step 7.
3. **The flasher**, [esp32-gui-flasher](https://github.com/LopTech-HQ/esp32-gui-flasher) (command line first,
   a window with `--gui`), only once it reads the standard ZIP and `release.json`:
   [esp32-gui-flasher#6](https://github.com/LopTech-HQ/esp32-gui-flasher/issues/6). Until then, never for a
   release ZIP: for a Secure Boot ZIP it burns eFuses from the PC (the digest and `SECURE_BOOT_EN`) and
   writes with `--force`, and with flash encryption switched on in its config it also burns a flash key made
   on the PC and `SECURE_BOOT_AGGRESSIVE_REVOKE`, which with one key can kill a unit (see
   [Signing keys](#signing-keys)). That is a different flow from this guide's, and the two must not meet on
   one chip. Source: `esp_flasher/core/flasher.py` and `firmware.py` of that repository.
   [esp32-gui-flasher#7](https://github.com/LopTech-HQ/esp32-gui-flasher/issues/7) adds the security state to
   its `info` command, which is the check in [Checking a unit](#checking-a-unit).

The flash is erased first because NVS encryption needs an empty `nvs_keys` partition at the first boot
(`release.json` in the ZIP says `"erase_first": true`). No `--encrypt`: the chip encrypts the images itself at
the first boot, and in QEMU an image written with `--encrypt` never booted ("invalid header"). No `--force`: a
blank unit takes the images without it, because esptool only guards the bootloader region once Secure Boot
is on in the chip's eFuses (`esptool: cmds.py`, `write_flash()`; QEMU). On a unit that has already booted a
release image it is the one option that lets a plain write through and bricks the unit (see
[Serial after release](#serial-after-release)).

`scripts/release/create_release.py` checks every ZIP it writes. On every pull request the `Release boot in QEMU`
check writes a release ZIP to a blank emulated chip with plain esptool, both from `flash_args` and as the
merged image, checks that every image lands byte for byte, and boots it (see [QEMU](#qemu)).

---

## Test the image you sign: the spare-board checklist

Done once per release, on a spare board, with the exact ZIP that will ship. Step 5 of the release flow. The
first line locks the board: **Irreversible**, on the spare board only.

| # | Check | Passes when |
| --- | --- | --- |
| 1 | Flash the ZIP to the blank spare board ([Flashing a blank unit](#flashing-a-blank-unit)) and let it boot | The unit comes up and reports the release version through the product's own interface (the plain version, with no `-dev+`). There is no serial log to read it from |
| 2 | Send a signed OTA update to the next version | The unit accepts it and reports the new version |
| 3 | Send an OTA update that is not signed, or signed with another key | The unit rejects it and keeps running the old version |
| 4 | Connect a JTAG probe to the pins, and run OpenOCD over the USB port where the chip has one (`openocd -f board/<chip>-builtin.cfg -c "init; exit"`: the USB port is its own JTAG adapter, no probe needed) | Both are refused. Over USB, OpenOCD finds the adapter but no chip behind it: `JTAG scan chain interrogation failed: all zeroes` (board) |
| 5 | Put the unit in download mode and run `esptool.py --no-stub get_security_info` | Secure Boot enabled, flash encryption enabled, `SPI_BOOT_CRYPT_CNT` 0x7, secure download mode on (flag bit 2), the unused key slots revoked, JTAG permanently disabled. The expected output is in [Serial after release](#serial-after-release) |
| 6 | Watch UART0 and the USB serial port through a reset, a normal run and a forced crash if the product has a way to cause one | No output at all. The one exception is the ROM's banner on UART0 when the unit is reset into download mode (see [Serial after release](#serial-after-release)) |
| 7 | Plug the USB port into a host | A USB serial device appears (`303a:1001`), as on the spare board (board). Record it if a unit differs |
| 8 | Write and read a value through NVS, then power-cycle | The value is still there. This is the only check that the NVS keys were made and work |

Lines 2 and 3 need the product's update path, which the template does not have. A project adds them when it
adds OTA. Until then they are not checked and the release is not proven.

Lines 1, 6 and 8 are the app's first start. QEMU shows only that the app starts and burns
`UART_PRINT_CONTROL`, and only in the dev container's QEMU build (see [QEMU](#qemu)), so the spare board is
the only place these lines are checked.

### The spare-board run

The template's own release config went through every line on a spare board on 2026-12-20 (board), line 4
over USB only (no probe for the pins). The template has no interface and no OTA, so a throwaway proof app stood in for the
product: the template's firmware plus a task that joins WiFi, reports over HTTPS to a server on the LAN, and
takes `esp_https_ota` updates and test commands from it. It was built with this repository's release build
(`sdkconfig.release` as it is, the strict layer check, `create_release.py` and its ZIP check), signed with a
throwaway key, and flashed with the ZIP README's esptool commands. The proof app never merged into the
template.

| # | Result |
| --- | --- |
| 1 | The app reported `1.0.0`, Secure Boot on, flash encryption on in release mode, NVS working. The first boot took about 11 s: 16 s from the reset to the app's first report, of which the app's own start and WiFi took 4.9 s. The app's first start reports reset reason software: the bootloader restarts the chip once after encrypting |
| 2 | Signed 1.0.1 was taken and booted from `ota_1`; signed 1.0.2 after it from `ota_0` |
| 3 | An unsigned image and one signed with another key were both refused, `ESP_ERR_OTA_VALIDATE_FAILED`, and the unit kept running 1.0.0 |
| 4 | Over USB, OpenOCD (`board/esp32s3-builtin.cfg`, run in the dev image as root, because the USB device node was root's on the host) opened the chip's USB JTAG adapter and found nothing behind it: `JTAG scan chain interrogation failed: all zeroes`. The same command on an unlocked S3, through the same cable and container, found both CPUs (`JTAG tap: esp32s3.tap0 tap/device found: 0x120034e5`). The pins were not tried: no probe |
| 5 | The answer in [Checking a unit](#checking-a-unit), flags `0x000006f5`, the same over UART0 and over the USB port. `read_flash` and `espefuse.py summary` refused as [Serial after release](#serial-after-release) says |
| 6 | No byte on UART0 or the USB port in normal boots after a software restart, a crash, two OTA reboots and a reset over USB, and none on the USB port after resets on the EN pin (UART0 was esptool's then). The crash printed nothing; the next boot reported reset reason panic. Reset into download mode, the ROM printed its banner on UART0 (see [Serial after release](#serial-after-release)) and nothing on the USB port |
| 7 | The USB serial device (`303a:1001`) still appears. It stays connected through software and panic resets and comes back after each EN reset |
| 8 | The boot count in NVS went from 1 to 7 over those resets and both updates. The power was not cut: an EN reset, which the chip reports as power-on, stood in for the power cycle |

Before the lock the same proof app went through lines 1 to 3 and 8, and its crash command, as a dev build that checks
signatures on OTA (`CONFIG_SECURE_SIGNED_ON_UPDATE_NO_SECURE_BOOT`, signed with the same key), and once more
with every release setting that burns no eFuse (no console, memory protection locked, release
optimisation). `espefuse.py summary` read the same blank eFuses before and after both, so a rehearsal like
that burns nothing and catches an app that would be unreachable once locked.

---

## Serial after release

A release unit prints nothing: no app console on UART0 (`CONFIG_ESP_CONSOLE_NONE`), none on the USB
Serial/JTAG secondary console (`CONFIG_ESP_CONSOLE_SECONDARY_NONE`), no bootloader log
(`CONFIG_BOOTLOADER_LOG_LEVEL_NONE`), and no ROM boot log (`CONFIG_BOOT_ROM_LOG_ALWAYS_OFF`). The first one
alone is not enough: the secondary console on the USB port is a choice of its own and defaults to on
(`src: esp_system/Kconfig`, `ESP_CONSOLE_SECONDARY`). The ROM still prints on UART0 during the very first
boots, until the app's first start burns `UART_PRINT_CONTROL` (QEMU shows the ROM lines of those boots).

One exception stays after that: when the unit is reset into download mode (what esptool does when it
connects), the ROM prints its banner on UART0, `UART_PRINT_CONTROL` or not (board):

```
ESP-ROM:esp32s3-20210327
Build:Mar 27 2021
rst:0x15 (USB_UART_CHIP_RESET),boot:0x0 (DOWNLOAD(USB/UART0))
Saved PC:0x4037926a
wait uart download(secure mode)
```

It names the ROM, the reset reason and secure download mode, and nothing of the firmware or its data. The
USB port stays silent in download mode as well (board).

Download mode stays, as **secure download mode** (`CONFIG_SECURE_ENABLE_SECURE_ROM_DL_MODE`). Disabling
download mode completely was rejected for this template, because nothing could check a unit afterwards.

| In secure download mode | Result | Source |
| --- | --- | --- |
| `esptool.py --no-stub get_security_info` | Works, over UART0 and over the USB port | [SEC, "UART Download Mode"], (QEMU), (board) |
| `esptool.py --no-stub write_flash --flash_size <size> ...` | The ROM accepts the write | [SEC, "UART Download Mode"], (QEMU) |
| `espefuse.py summary`, and every other `espefuse.py` command | Refused: "Secure Download Mode is enabled. The tool can not read eFuses." | (QEMU), (board) |
| `esptool.py read_flash` | Refused: "This command (0xe) is not supported in Secure Download Mode" | (QEMU), (board) |
| Reading or writing RAM and registers, running the flasher stub, encrypted download | Refused | `src: bootloader/Kconfig.projbuild`, help of `SECURE_ENABLE_SECURE_ROM_DL_MODE` |

esptool only works with `--no-stub` there [SEC, "UART Download Mode"].

**Writing a plain image to a locked unit bricks it.** The ROM accepts the write, but the chip decrypts
everything it reads from flash, so the plain image reads back as garbage, the signature check fails and the
unit never boots again [FE, "Disabling Flash Encryption": "flashing of plaintext data will soft-brick the
ESP32-S3"]. In release mode there is no way back: the key that would be needed to write a correct image
cannot be read. esptool refuses such a write unless `--force` is given: "Detected flash encryption and
secure download mode enabled. Flashing plaintext binary may brick your device!" (`esptool: cmds.py`,
`write_flash()`). Never use `--force` on a unit that has booted a release image.

### Checking a unit

`espefuse.py summary` fails on a locked unit, so a unit is checked with `get_security_info`. A unit that
booted this template's release image answers as below (QEMU). The output is shortened: the four empty key
blocks, the chip ID and API version lines and some blank lines are left out.

```
$ esptool.py --port <port> --no-stub get_security_info
Flags: 0x000006f5 (0b11011110101)
Key Purposes: (9, 4, 0, 0, 0, 0, 12)
  BLOCK_KEY0 - SECURE_BOOT_DIGEST0
  BLOCK_KEY1 - XTS_AES_128_KEY
Secure Boot: Enabled
Secure Boot Key Revocation Status:
	Secure Boot Key1 is Revoked
	Secure Boot Key2 is Revoked
Flash Encryption: Enabled
SPI Boot Crypt Count (SPI_BOOT_CRYPT_CNT): 0x7
Dcache in UART download mode: Disabled
Icache in UART download mode: Disabled
JTAG: Permanently Disabled
```

The flag bits (`esptool: loader.py`, `get_security_info()`):

| Bit | Flag | Set on a release unit |
| --- | --- | --- |
| 0 | `SECURE_BOOT_EN` | Yes |
| 1 | `SECURE_BOOT_AGGRESSIVE_REVOKE` | No |
| 2 | `SECURE_DOWNLOAD_ENABLE` | Yes |
| 3, 4, 5 | `SECURE_BOOT_KEY_REVOKE0`, `1`, `2` | 1 and 2 |
| 6, 7 | `SOFT_DIS_JTAG`, `HARD_DIS_JTAG` | Yes |
| 8 | `DIS_USB` | No. It reports `DIS_USB_OTG`; `DIS_USB_JTAG` and `DIS_USB_SERIAL_JTAG` have no flag (QEMU, each burned alone on a blank chip) |
| 9, 10 | `DIS_DOWNLOAD_DCACHE`, `DIS_DOWNLOAD_ICACHE` | Yes |

The ROM log eFuse (`UART_PRINT_CONTROL`) is not in this answer. It is checked by watching UART0 (checklist
line 6).

---

## JTAG

JTAG on the pins (`DIS_PAD_JTAG`) and JTAG over USB (`DIS_USB_JTAG`) are burned off at the first boot.
**Irreversible**, and there is no way back: a release unit can never be debugged with a probe. The soft
switch (`SOFT_DIS_JTAG`) is set too; it could be re-opened through an HMAC key on a unit where only it was
set [SEC, "JTAG"], but with the two hard eFuses burned that does not apply. Debug on dev boards with dev
builds.

---

## Updates

Signed OTA is the only way to update a locked unit. The running app receives the new image, checks its
signature against the key digest in the eFuses (`CONFIG_SECURE_SIGNED_ON_UPDATE`), and writes it through the
flash encryption hardware, so it lands encrypted [FE, "Release Mode": "New plaintext images can ONLY be
downloaded using the over-the-air (OTA) scheme"].

Two consequences:

- Treat the bootloader a unit ships with as the one it keeps. It cannot be written over serial on a locked
  unit, and [SB, "Key Management"] calls it "non-OTA upgradeable". The two sources differ here: the v5.5.2
  OTA code does accept a bootloader image, in an "unsafe update mode" where a power cut during the final
  copy can leave the unit unable to boot (`src: app_update/esp_ota_ops.c`, `esp_ota_begin()`; ESP-IDF
  `docs/en/api-reference/system/ota.rst`). The template does not use it.
- A unit whose app cannot run its update path cannot be repaired. Test the update on the spare board for
  every release (checklist lines 2 and 3), and consider app rollback (`sdkconfig.defaults` has the note).

The template has no OTA code. A project that ships locked units needs one before the first unit leaves.

---

## The other option: units that must be reflashed over serial

Some projects must write new firmware to locked units over serial: factory rework, returned units. This
template's flow cannot do that, because each chip makes its own key and nobody else has it. The other flow
is described in [WF, "Enable Flash Encryption Externally"]. **The template does not do this.** It is here so
the choice in step 1 is made knowingly.

How it works:

1. The flash encryption key is made on the PC, one per device, and stored.
2. **Test on a spare board first**, the whole sequence below.
3. **Irreversible.** The key is burned into a key block with purpose `XTS_AES_128_KEY`
   (`espefuse.py burn_key`), and the security eFuses are burned from the PC.
4. Every image is encrypted on the PC with that device's key (`espsecure.py encrypt_flash_data`) and written
   as is.
5. **Irreversible.** Download mode is switched to secure download mode as the very last step: after it,
   `espefuse.py` no longer works [WF, step "Secure the ROM download mode"].
6. A later reflash encrypts the new image with the stored key of that device and writes it with
   `write_flash --force`. esptool refuses any write to an encrypted unit in secure download mode without
   `--force` (`esptool: cmds.py`, `write_flash()`), and it cannot tell an encrypted image from a plain one.
   So in that flow every reflash carries the option that bricks a unit when the image is wrong.

Espressif's ready-made tool for this flow is the Flash Download Tool's "Encrypted Download" [FDT]. With
`flash_encryption_en` on, it burns a key made on the PC (or one you supply) and the chip encrypts the plain
images with it; with `keys_save_enable` on, it saves each device's key on the PC. Order matters for a
PC-encrypted write too: in QEMU, an image written with `--encrypt` after the key was burned booted only once
`SPI_BOOT_CRYPT_CNT` was burned as well. Without it the ROM reads the encrypted flash as plain text and stops
at "invalid header".

What it needs: a store that keeps one key per device for the device's whole life, with access control and
backup, and PC tooling for provisioning, encryption and lookup. What it costs: whoever gets a device's key
can decrypt that device's firmware, and can write firmware of their own to it if they also have a signing
key. The docs recommend a key made on the device for this reason [FE, "Limitations of Flash Encryption"],
and a unique key per device where the PC makes it [WF, "Flash Encryption Guidelines"]. [WF] itself says to
delete the key from the PC once the device is encrypted; keeping it is the whole point of this option and
the reason it needs a protected store.

Order matters there: flash encryption first, Secure Boot second, because Secure Boot write-protects `RD_DIS`
and the flash key could then no longer be read-protected [WF, "Enable Flash Encryption and Secure Boot v2
Externally"].

---

## NVS encryption

Flash encryption does not encrypt NVS data: "NVS partitions for non-volatile storage cannot be encrypted
since the NVS library is not directly compatible with flash encryption" [FE, "Key Points About Flash
Encryption"]. Without NVS encryption, everything stored through NVS, Wi-Fi credentials included, sits in
flash as plain text on a unit that is otherwise locked. NVS has its own encryption [NVS], and release builds
turn it on:

```
CONFIG_NVS_ENCRYPTION=y
CONFIG_NVS_SEC_KEY_PROTECT_USING_FLASH_ENC=y
```

Both are also the defaults once flash encryption is on (`src: nvs_flash/Kconfig`,
`src: nvs_sec_provider/Kconfig`); `sdkconfig.release` states them so the choice is visible.

**The flash-encryption scheme** (used here). NVS encrypts its data with its own XTS keys, and those keys
live in the `nvs_keys` partition, which flash encryption protects. `custom_partitions.csv` has it: type
`data`, subtype `nvs_keys`, 4 KB, flagged `encrypted` [NVS, "NVS Key Partition"]. The `nvs` partition itself
is not flagged `encrypted` and should not be: NVS encryption is a different scheme from flash encryption
(`src: nvs_flash/Kconfig`, help of `NVS_COMPATIBLE_PRE_V4_3_ENCRYPTION_FLAG`).

- `nvs_flash_init()` makes the keys on the chip at the first boot and stores them in `nvs_keys`. "New keys
  are generated and stored only when the respective key partition is empty" [NVS, "NVS Key Partition"].
- So `nvs_keys` must be erased before the first boot: "nvs_keys partition must be completely erased before
  you start the application in this approach" [NVS, same section]. A blank unit has it erased, and the
  release ZIP writes nothing there. Every way in [Flashing a blank unit](#flashing-a-blank-unit) erases the
  whole flash first anyway (`erase_first` in the ZIP's `release.json`), so a unit whose flash was used before
  is covered too (`erase_flash` only on a unit that never booted a release image).
- The v5.5.2 code is more forgiving than the page: when the keys cannot be read for any reason,
  `nvs_flash_init()` makes new ones, and the generator erases the partition first
  (`src: nvs_flash/src/nvs_api.cpp`). Do not rely on it. Erase the flash.
- Nothing is burned for this scheme: it adds no eFuse.

**The HMAC scheme** (not used here). The NVS keys are derived at run time from an HMAC key in an eFuse key
block with purpose `HMAC_UP`, so no `nvs_keys` partition is needed [NVS, "NVS Encryption: HMAC
Peripheral-Based Scheme"]. With `CONFIG_NVS_SEC_HMAC_EFUSE_KEY_ID` pointing at an empty block, the app makes
the key and burns it itself. That does not fit a Secure Boot unit: an HMAC key must be read-protected, and
after the first boot no eFuse can be read-protected any more (`WR_DIS` bit 0 above; [SB, "Restrictions After
Secure Boot Is Enabled"]). A project that picks this scheme:

1. **Test on a spare board first.**
2. **Irreversible.** Burns the HMAC key on each blank unit before its first boot
   (`espefuse.py burn_key <block> hmac_key.bin HMAC_UP`), which uses up one key block.
3. Only then flashes the unit and lets it boot.

The template has no script for this and none that could do it: eFuse burning on real boards is out of its
scope.

---

## App code on an encrypted unit

Code that uses the usual APIs is the same in a dev build and on a locked unit. There are no special read or
write functions for it. The exceptions are the raw flash API, a second NVS partition and SPIFFS.

| What the app does | On an encrypted unit | Source |
| --- | --- | --- |
| Runs from flash, reads its constants | Decrypted by the hardware, nothing to do | [FE, "Scope of Flash Encryption"] |
| `nvs_get_*`, `nvs_set_*` after `nvs_flash_init()` | The same calls. `nvs_flash_init()` loads the keys, or makes them at the first start, and opens the default partition encrypted | [NVS, "Encrypted Read/Write"]; `src: nvs_flash/src/nvs_api.cpp` |
| `esp_partition_read()`, `esp_partition_write()` | The same calls. They decrypt and encrypt on an encrypted partition and leave the others alone | [FE, "Reading from Encrypted Flash", "Writing to Encrypted Flash"] |
| OTA with `esp_ota_write()` | The same calls. The image arrives plain and is encrypted as it is written. It must be built with flash encryption on, as every release build is | [FE, "OTA Updates"]; `src: app_update/esp_ota_ops.c` |
| `esp_flash_read()`, `esp_flash_write()` | Raw: a read returns the encrypted bytes and a write stores plain bytes. Use the partition functions, or `esp_flash_read_encrypted()` and `esp_flash_write_encrypted()` | [FE, same two sections] |
| Maps flash into memory (`spi_flash_mmap()`) | Everything read through a mapping is decrypted, so a partition that is not encrypted reads as garbage | [FE, "Scope of Flash Encryption"] |
| A second NVS partition | `nvs_flash_init_partition()` opens it without encryption. Use `nvs_flash_secure_init_partition()` | [NVS, "Encrypted Read/Write"]; `src: nvs_flash/src/nvs_api.cpp` |
| SPIFFS | Cannot be on an encrypted partition | `src: spiffs/esp_spiffs.c` |

One rule for a write to an encrypted partition: "the minimum write size for encrypted data is 16 bytes and
the alignment is also 16 bytes" [FE, "Writing to Encrypted Flash"]. `esp_ota_write()` takes care of that
itself; code that calls `esp_partition_write()` on an encrypted partition has to.

---

## Signing keys

Where the key lives, how it gets to CI and how to make one: [release_process.md](release_process.md),
"Signing Key Management". This section is about what the chip does with keys.

**Key slots.** The ESP32-S3 has three slots for Secure Boot key digests (`src:
soc/esp32s3/include/soc/soc_caps.h`, `SOC_EFUSE_SECURE_BOOT_KEY_DIGESTS`). At the first boot the bootloader
burns one digest for every signature its own image carries, and revokes every slot that is left over [SB,
"Key Revocation"; `src: bootloader_support/src/secure_boot_v2/secure_boot.c`, "Revoke the empty signature
blocks"]. The app checks it again at every start (`esp_secure_boot_init_checks()`).

**The template signs with one key.** So a release unit has one digest and slots 1 and 2 revoked, for good. A
leaked key can then never be replaced on shipped units: there is no slot to move to. That is a decision to
make before the first shipment (step 1 of the release flow), not after a leak.

**Spare keys: sign the bootloader with up to three keys before the first shipment.** "The bootloader should
be signed with all the private key(s) that are needed for the life of the device, before it is flashed" [SB,
"Multiple Keys"]. A later bootloader would not help anyway: the unused slots are revoked in eFuses at the
first boot. The build
signs with one key only; the others are added by hand, to the signed bootloader, each on the machine that
holds that key:

```bash
# Make the spare keys once and store each master copy apart from the others.
espsecure.py generate_signing_key --version 2 secure_boot_signing_key2.pem

# Append one more signature to the bootloader the release build signed. Repeat with a third key if wanted.
espsecure.py sign_data --version 2 --keyfile secure_boot_signing_key2.pem --append_signatures \
    --output bootloader_2keys.bin build_release/bootloader/bootloader.bin

# Check: one valid signature block per key.
espsecure.py signature_info_v2 bootloader_2keys.bin
```

A bootloader with two signatures gives a unit with digests in slots 0 and 1 and only slot 2 revoked (QEMU).
Apps stay signed with the first key alone. The spare keys are not needed again until a revocation, so they
can stay offline. Building this into `build_release.sh` and the release ZIP is outside the template: each
project decides, and tests the result as in step 5. A project that does must pack the ZIP after the second
signature is appended, so the merged image holds that bootloader: `create_release.py` merges whatever
`bootloader/bootloader.bin` holds when it runs, and its check fails when the two differ.

**Revoking a key by OTA.** Only possible on units whose bootloader carries a spare key [SB, "Key
Revocation", "Conservative Approach"]:

1. Build the next release, with the app signed with the spare key.
2. **Test on a spare board first**: a board locked with the same multi-key bootloader takes the update and
   revokes the old key.
3. Send the update. The bootloader, verified with the old key, starts the new app, verified with the spare
   key.
4. **Irreversible.** The new app, once it runs, calls `esp_ota_revoke_secure_boot_public_key()` with the old
   key's slot. The function refuses unless the running app and the bootloader can both be verified with
   another key that is not revoked, and, with app rollback on, unless the running app is marked valid
   (`src: app_update/esp_ota_ops.c`).
5. From then on the old key signs nothing the unit accepts. Every later release is signed with the spare key.

**After a leak.** Deleting the key from the repository or from CI does nothing: whoever copied it can sign
images forever. What helps is revoking the key on the units, as above, which needs a spare key in the
bootloader. With a single key there is nothing to revoke to, and shipped units accept images signed with the
leaked key for the rest of their life; only the transport of the update (its server, its channel) still
protects them. Then make a new key for new units, and replace the copies in the master store and in CI.

**Aggressive revocation.** `CONFIG_SECURE_BOOT_ENABLE_AGGRESSIVE_KEY_REVOKE` makes the ROM revoke a key the
moment a signature check with it fails. With one key that means one failed check, a glitch or a corrupted
bootloader sector, and the unit is dead for good: "this could also brick the device permanently if all the
keys are revoked" [SB, "Aggressive Approach"]. The template leaves it off. Do not turn it on with a single
key.

---

## Other chips

The guide and the release config are for the ESP32-S3. What differs elsewhere (ESP-IDF v5.5.2):

| | ESP32-S3 | ESP32-C3 | ESP32-C6 | Original ESP32 |
| --- | --- | --- | --- | --- |
| Secure Boot V2 key slots | 3 | 3, needs chip revision 0.3 or later | 3, RSA or ECDSA | 1, needs chip revision 3.0 or later |
| Flash encryption | XTS-AES-128 or 256 | XTS-AES-128 | XTS-AES-128 | AES-256, not XTS |
| JTAG eFuses | `DIS_PAD_JTAG` (also named `HARD_DIS_JTAG`), `SOFT_DIS_JTAG`, `DIS_USB_JTAG` | `DIS_PAD_JTAG`, `SOFT_DIS_JTAG`, `DIS_USB_JTAG` | Same as C3 | `JTAG_DISABLE` |
| Secure download mode | Yes | Yes | Yes | No. Only `UART_DOWNLOAD_DIS`, from revision 3 |
| HMAC NVS scheme | Yes | Yes | Yes | No |
| ROM log switch | Yes | Yes | Yes | No |

Adding a chip takes four things: a board file (`boards/<board>.defaults`), a CI build for it, a section in
this guide with that chip's eFuse table checked against its sources, and one spare board of that chip burned
and taken through the checklist. A table copied from the S3 is not a check.

---

## QEMU

Two scripts work with emulated eFuses, for rehearsing without a board. Both run in the dev container.
Neither can reach a real board: they take no serial port, they only talk to the QEMU they started
themselves, and they check that before every tool run.

**`scripts/dev/qemu_efuse.py`**: the eFuses of an emulated ESP32-S3 are a file.

```bash
./scripts/dev/qemu_efuse.py create-efuse efuse.bin                # a blank chip
./scripts/dev/qemu_efuse.py summary --efuse efuse.bin             # espefuse.py summary
./scripts/dev/qemu_efuse.py burn --efuse efuse.bin DIS_USB_OTG 1  # espefuse.py burn_efuse
./scripts/dev/qemu_efuse.py esptool --efuse efuse.bin -- get_security_info
./scripts/dev/qemu_efuse.py dump --efuse efuse.bin                # decode the file itself, no QEMU
./scripts/dev/qemu_efuse.py create-flash flash.bin                # an erased 16 MB flash image
./scripts/dev/qemu_efuse.py reset --efuse efuse.bin --flash flash.bin   # normal boot, prints UART0
./scripts/dev/qemu_efuse.py start --efuse efuse.bin               # download mode until Ctrl-C
```

`espefuse` and `esptool` pass a command of those tools on, after `--`, with its options in their long form:
short options, `@file` arguments, ports, device paths and URLs are refused. Each command starts a fresh QEMU,
because an eFuse change only takes effect after a restart and a second tool session on the same QEMU fails.
`dump` reads the file directly, so it also works for a chip in secure download mode, where `espefuse.py`
reads nothing.

One command shows secure download mode from start to end: it creates an eFuse file, burns
`ENABLE_SECURITY_DOWNLOAD`, and shows that `espefuse.py summary` is then refused while `get_security_info`
still works:

```bash
./scripts/dev/qemu_efuse.py check-secure-download
```

**`scripts/checks/check_release_boot_qemu.py`**: the first boot of a release ZIP.

```bash
./scripts/checks/check_release_boot_qemu.py                   # build, pack, flash, boot, check; a few minutes
./scripts/checks/check_release_boot_qemu.py --keep /tmp/rb    # keep the build, ZIP, flash and eFuse files, logs
./scripts/checks/check_release_boot_qemu.py --type dev        # the same for a dev ZIP: flash from flash_args, boot
```

It copies the project to a temp folder (without `keys/`), makes a throwaway signing key there, builds the
release image for the QEMU board, packs the release ZIP with `scripts/release/create_release.py`, writes the ZIP's
merged image to a blank chip with plain esptool, boots it, and checks that the eFuses are exactly the
bootloader tables in [What the first boot burns](#what-the-first-boot-burns), that `KEY0` is the digest of
the key it signed with, that `get_security_info` reports the state in
[Serial after release](#serial-after-release), that the flash is encrypted (the bootloader, the app and
every partition flagged `encrypted`), and that the app starts after the lock. It runs on every pull
request as the `Release boot in QEMU` check, so a change to `sdkconfig.release` that changes what a unit
burns fails until this guide's table and the script's list are changed with it. The release workflow runs it
again before it builds a release, on the commit that ships. With `--type dev` it packs a dev ZIP, writes it
with the arguments in its `flash_args`, and checks that the app boots and prints the version in the ZIP's
`release.json`: the `Dev ZIP in QEMU` check.

**The app's start depends on the QEMU build.** The dev container has QEMU build `esp-develop-9.2.2-20261109`,
and CI runs in the same image (CONTRIBUTING.md, "Dev Image"). With it the full release boot completes: after
the first boot has locked the chip, the app starts and burns `UART_PRINT_CONTROL`, and the script fails when
it does not. ESP-IDF v5.5.2 itself names an older build, `esp-develop-9.2.2-20250817`, which is what ESP-IDF's
own Docker image and its tools installer provide. There the first boot works too: the bootloader burns every
eFuse and encrypts the flash. At the next boot the ROM verifies the signed bootloader ("secure boot
verification succeeded"), and then the bootloader rejects the app ("Checksum failed", seen with a diagnostic
build that has bootloader logs on) and the chip resets in a loop. The cause is in QEMU (espressif/qemu issue
159, fixed in the 20261109 build): the emulated PSRAM answers flash commands as well, so the bootloader reads
three 256-byte pages of the app wrongly while it encrypts the flash, at flash offsets 0x30200, 0x49f00 and
0x59f00, and encrypts what it read. A real chip does not do that. With such a build, or one that does not name
its build, the script reports that the app did not start and passes. What else the app does at its first start
is not checked in QEMU: the silence on UART0 and the NVS keys. Those, and the unit's own report of its
version, are lines 1, 6 and 8 of the spare-board checklist.

---

## Open points

None is left. The sources left the points below open, and the spare-board run of 2026-12-20 settled each one
([The spare-board run](#the-spare-board-run), issue #18 of the template repository). A new open point goes in
this table, with the checklist line that settles it.

| Was open | Settled |
| --- | --- |
| Does a USB serial device still appear on the host after the lock? | Yes: `303a:1001`, and it answers `get_security_info` (board). `DIS_USB_SERIAL_JTAG` is not burned by this config, and after the first boot it is write-protected at 0 (`WR_DIS` bit 2) |
| How long does the first boot take on a real unit? | About 11 s (board). The release flow and the ZIP's README keep 2 minutes as the margin |
| Does the ROM still print on the USB port? | No, in normal boots and in download mode (board), although `CONFIG_BOOT_ROM_LOG_ALWAYS_OFF` does not burn `DIS_USB_SERIAL_JTAG_ROM_PRINT` (`src: efuse/esp32s3/esp_efuse_fields.c`). On UART0 the ROM prints in download mode only ([Serial after release](#serial-after-release)) |
| What does a crash print with the console off? | Nothing on either port (board). The unit resets, and its next boot reports reset reason panic |
| Does the app start on a real chip with this exact config? | Yes (board) |

Burning `DIS_USB_SERIAL_JTAG` to close the first point is not an option: `espefuse.py` refuses to burn it on
a chip that has `DIS_USB_JTAG`, "due to a bug in the ROM bootloader" (`esptool:
espefuse/efuse/esp32s3/fields.py`; QEMU).

---

## Sources

ESP-IDF v5.5.2 documentation, ESP32-S3:

| Mark | Page |
| --- | --- |
| [FE] | https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/security/flash-encryption.html |
| [SB] | https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/security/secure-boot-v2.html |
| [SEC] | https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/security/security.html |
| [WF] | https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/security/security-features-enablement-workflows.html |
| [NVS] | https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/api-reference/storage/nvs_encryption.html |
| [FDT] | https://docs.espressif.com/projects/esp-test-tools/en/latest/esp32s3/production_stage/tools/flash_download_tool.html (ESP Test Tools, not ESP-IDF) |

ESP-IDF source at tag v5.5.2, under `components/`:

- `bootloader/Kconfig.projbuild`, `bootloader/Kconfig.log`: the security and bootloader log options
- `bootloader_support/src/secure_boot_v2/secure_boot.c`, `bootloader_support/src/secure_boot.c`
- `bootloader_support/src/flash_encryption/flash_encrypt.c`, `bootloader_support/src/flash_encrypt.c`
- `bootloader_support/src/esp32s3/secure_boot_secure_features.c`,
  `bootloader_support/src/esp32s3/flash_encryption_secure_features.c`
- `efuse/esp32s3/esp_efuse_table.csv`, `efuse/esp32s3/esp_efuse_fields.c`, `efuse/src/esp_efuse_startup.c`
- `esp_system/Kconfig` (console), `esp_rom/Kconfig.projbuild` (ROM log)
- `nvs_flash/Kconfig`, `nvs_flash/src/nvs_api.cpp`, `nvs_sec_provider/Kconfig`
- `app_update/esp_ota_ops.c`, `soc/esp32s3/include/soc/soc_caps.h`, `efuse/esp32s3/include/esp_efuse_chip.h`
- `espcoredump/src/core_dump_flash.c`

esptool 4.14.0: `esptool/loader.py` (`get_security_info()`), `esptool/cmds.py` (`write_flash()`),
`espefuse/efuse/esp32s3/fields.py` (the secure download mode refusal).

The other-chips table is from the same documentation set for each chip and was not checked against a board.
