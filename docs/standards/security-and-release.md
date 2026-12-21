# Security and Release

Reference for secure boot, flash encryption, signing key management, and the release process.

This is the short version. Before a release unit is powered on, read `docs/security_hardening.md`.

---

## Build Types

| Type | Secure Boot | Flash Encryption | NVS Encryption | Serial output | Used for |
|---|---|---|---|---|---|
| `dev` | No | No | No | Yes | Development and testing |
| `release` | Yes (V2/RSA-3072) | Yes (AES-128, release mode) | Yes | None | Production devices |

A dev board never gets a release image: its first boot locks the chip for good.

---

## Secure Boot V2

Configured in `sdkconfig.release`:
```
CONFIG_SECURE_BOOT_V2_RSA_ENABLED=y
CONFIG_SECURE_BOOT_SIGNING_KEY="keys/secure_boot_signing_key.pem"
CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT=y
```

The signing key is used at **build time** to sign the bootloader and application binaries. The private key is
**never** shipped with the firmware. The chip burns the digest of the public key itself, at its first boot.
`CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT` keeps the bootloader in ESP-IDF's flashing files, so the release
ZIP is flashed like a dev one.

---

## Flash Encryption

Configured in `sdkconfig.release`:
```
CONFIG_SECURE_FLASH_ENC_ENABLED=y
CONFIG_SECURE_FLASH_ENCRYPTION_AES128=y
CONFIG_SECURE_FLASH_ENCRYPTION_MODE_RELEASE=y
```

The chip makes its own key at the first boot and nobody can read it, so a unit that has booted a release
image can never be flashed over serial again. Signed OTA is the only update path.

---

## Hardening

A release unit locks itself at its first boot, and none of it can be undone. Details, sources, the order of
steps and how to flash a blank unit: `docs/security_hardening.md`.

- NVS is encrypted (`CONFIG_NVS_ENCRYPTION`), with keys in the `nvs_keys` partition. Core dumps are stored
  encrypted (the `coredump` partition is flagged `encrypted`). `storage` is not encrypted and cannot be:
  SPIFFS does not run on an encrypted partition.
- App code is the same as in a dev build: `nvs_*`, `esp_partition_*` and OTA calls handle the encryption
  themselves. Only raw `esp_flash_*` calls and a second NVS partition need care (guide, "App code on an
  encrypted unit").
- No serial output: app console, bootloader log and ROM boot log are off.
- Download mode stays as secure download mode. A unit is checked with
  `esptool.py --no-stub get_security_info`; `espefuse.py` no longer works on it.
- JTAG is off, on the pins and over USB.
- The template signs with one key, so the two spare key slots are revoked. Decide on spare keys before the
  first shipment.
- Rehearse without a board: `scripts/dev/qemu_efuse.py` and `scripts/checks/check_release_boot_qemu.py`.

---

## Signing Key Management

| Location | Purpose |
|---|---|
| **Master copy** (password manager or encrypted offline storage) | Source of truth, never deleted |
| **GitHub Secret** (`SECURE_BOOT_SIGNING_KEY`) | Base64-encoded for CI |
| **Local** (`keys/secure_boot_signing_key.pem`) | Copied from the master copy for a local release build, gitignored |

The `keys/` directory is gitignored. Never commit signing keys. No cloud account is needed.

Keeping the master copy in AWS S3 instead is an opt-in: `docs/cloud-key-storage-aws.md` turns on the AWS tools
in the dev container and covers the bucket, access rights and every command.

### Generating a New Key

Once per project, when it turns Secure Boot on: `./scripts/release/signing_key.py new` makes the key and sets
the `SECURE_BOOT_SIGNING_KEY` secret, without printing it. Then store the master copy. What it checks, and the
route by hand: `docs/release_process.md`, "Generating a New Key".

### Getting the Key for a Local Release Build

Copy the key from the master copy to `keys/secure_boot_signing_key.pem`, then:

```bash
chmod 600 keys/secure_boot_signing_key.pem
```

---

## A Leaked Secret

A leaked secret (a signing key, a GitHub or cloud token, a password) gets revoked, not just deleted from git.
Reason: history, forks, caches and CI logs keep a copy, so anyone who has it can still use it. Revoke it where
it works: deactivate the access key in the cloud console, remove the GitHub token, and make a new one. For the
signing key, what revoking can do on shipped units depends on the spare keys they carry:
`docs/security_hardening.md`, "Signing keys", "After a leak".

---

## Local Build

```bash
# Dev build (no signing key needed)
./scripts/release/build_release.sh --type dev

# Release build (signing key and the release tag on HEAD required)
./scripts/release/build_release.sh --type release

# Custom ZIP name for a dev build
./scripts/release/build_release.sh --type dev --name my-feature-test
```

Output ZIP is placed in `release/`. The script builds in `build_release/` (release) or `build_dev/` (dev)
and never touches `build/`.

---

## Test the Image You Sign

The release configuration is tested on the release image, made by `build_release.sh --type release`, not
on a dev or test build of the same code, and the image that is tested is the one that is signed and shipped.
Reason: the release configuration turns on secure boot and flash encryption and turns off the serial output,
so a dev build that passes says nothing about it, and a rebuild or a repack after the test is an untested
image. Before each release ships, the exact release ZIP goes to a spare board: `docs/security_hardening.md`,
"Test the image you sign: the spare-board checklist". `scripts/checks/check_release_boot_qemu.py` rehearses it
without a board, with a throwaway key.

---

## CI Build (GitHub Actions)

Workflow: `.github/workflows/esp32_release.yml` — triggered manually from the Actions tab.

Main steps, in the order they run. `Release boot in QEMU`, `Run host tests` and `Build and package firmware`
run in the dev image: after `Determine release name`, `Find the dev image` names it and
`Download the dev image` pulls it, so a failed download fails under its own name.

- Checkout repository
- Determine release name (release: `v<version.txt>`; dev: user input → commit SHA)
- Release boot in QEMU (`scripts/checks/check_release_boot_qemu.py`, release builds only, throwaway key, the
  ZIP written with plain esptool)
- Restore signing key from GitHub Secret (release builds only)
- Run host tests (`tests/host/run_tests.sh`) and script tests (`scripts/run_all_tests.sh --scripts`, with the
  `REQUIRE_*` flags of the `Script tests` PR check, so a tool missing from the image fails them)
- Build and package firmware (`build_release.sh`; a release build runs the release check first)
- Upload artifact (always — downloadable from Actions tab)
- Upload to GitHub Releases (optional checkbox)

---

## Release ZIP Contents

Espressif's standard format: any Espressif tool flashes it (`README.md` in the ZIP says how).
`scripts/release/create_release.py` checks every ZIP it writes; `--check <zip>` checks one again.

| File | Dev | Release |
|---|---|---|
| `flash_args`, `flasher_args.json` (ESP-IDF's, untouched) | Yes | Yes |
| `bootloader/bootloader.bin` (at 0x0) | Yes | Yes (signed) |
| `partition_table/partition-table.bin` | Yes | Yes |
| `ota_data_initial.bin` | Yes | Yes |
| `<ProjectName>.bin` | Yes | Yes (signed) |
| `merged-binary.bin` (all images, written at 0x0) | Yes | Yes |
| `release.json` (versions, chip, board, build type, `erase_first`) | Yes | Yes (`erase_first`: true) |
| `README.md` (how to flash) | Yes | Yes (with the lock warning) |

No flash script, no `--force`, no `--encrypt`, no eFuse data: a release unit secures itself at its first boot.

---

## Semantic Versioning

`version.txt` is the one version source; `CHANGELOG.md` follows Keep a Changelog. Tags follow
`vMAJOR.MINOR.PATCH` (e.g., `v1.0.0`, `v1.2.3`) and must match `version.txt` and the newest changelog entry,
or the release build refuses to run. Full steps: `docs/release_process.md`, "Versions and changelog".

The version is embedded in the firmware binary, accessible at runtime via
`esp_app_get_description()->version`. A release build reports `<version>`; every other build reports
`<version>-dev+<git sha>`.
