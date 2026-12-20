# Release Process

## Overview

This document outlines how to build and release ESP32 firmware, both locally and via GitHub Actions CI/CD. Two
build types are supported:

- **Dev build** - No secure boot, no flash encryption. For development and testing.
- **Release build** - Secure Boot V2 + flash encryption enabled. For production devices. Its first boot
  locks the unit for good: read [security_hardening.md](security_hardening.md) before flashing one.

Both local and CI builds use the same `build_release.sh` script, producing identical output. The script builds
in `build_release/` (release) or `build_dev/` (dev), with its own `sdkconfig` inside it, so it never
changes `build/`, the folder a plain `idf.py build` uses. How the configuration is layered:
`docs/standards/build-system.md`, "sdkconfig Layering".

---

## Versions and changelog

`version.txt` is the one version source. It holds the newest released version (`0.0.0` before the first
release), as `MAJOR.MINOR.PATCH` or `MAJOR.MINOR.PATCH-PRERELEASE`
([Semantic Versioning](https://semver.org/)). `CHANGELOG.md` follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

| Build                                         | Version in the image (`esp_app_get_description()->version`) |
| --------------------------------------------- | ----------------------------------------------------------- |
| `idf.py build`, `build_release.sh --type dev` | `<version>-dev+<git sha>`, plus `-dirty` (see below)        |
| `build_release.sh --type release`             | `<version>`                                                 |

Only a release build reports a plain version, so a dev image never looks like a release. The top-level
`CMakeLists.txt` adds the `-dev+<git sha>` suffix and drops any other `PROJECT_VER` left in the CMake cache.
The SHA and `-dirty` are read when CMake configures, which happens after a new commit or a `version.txt`
change, not after every file edit.

Under semver ordering, `1.2.0-dev+<sha>` sorts below `1.2.0`, even when it is built on top of it. Never
compare these strings to decide whether to install an update.

To release:

1. Move the entries under `## [Unreleased]` into a new `## [<version>] - YYYY-MM-DD` section below it, and
   leave `[Unreleased]` empty.
2. Set `version.txt` to the same version, then commit both files.
3. Tag that commit `v<version>`: `git tag -a v1.2.0 -m "Release v1.2.0"`.
4. Push the commit and the tag: `git push origin HEAD v1.2.0`.
5. Build: run the CI workflow on the tag, or `./scripts/release/build_release.sh --type release` locally.

The release build runs `scripts/release/check_release_version.py` first and refuses to build unless:

- no tracked file has uncommitted changes, so the build is exactly the tagged commit,
- the tag `v<version>` points at HEAD,
- the newest `CHANGELOG.md` entry is `<version>`, and `[Unreleased]` holds nothing but empty category
    headings,
- the version is higher than every older entry, and at most 31 characters (the length the image keeps).

Run the check on its own to see what is missing before tagging:
`python3 scripts/release/check_release_version.py`.

A release that must not be used is yanked, never replaced: mark its heading `## [1.2.0] - 2026-12-01 [YANKED]`
and release a higher version. The check rejects any version that is not higher than every older entry, so a
yanked number is never reused.

---

## Local Build

### Prerequisites

- ESP-IDF environment sourced (`source $IDF_PATH/export.sh`)
- For release builds: signing key at `keys/secure_boot_signing_key.pem`

### Dev Build (No Secure Boot)

```sh
./scripts/release/build_release.sh --type dev
./scripts/release/build_release.sh --type dev --name my-build   # Custom ZIP name; the image still reports -dev+<sha>
```

This uses `sdkconfig.defaults` and the board file. Output ZIP is in `release/`.

### Release Build (Secure Boot + Encryption)

First, copy the signing key from its master copy (see [Signing Key Management](#signing-key-management)) to
`keys/secure_boot_signing_key.pem`, then:

```sh
chmod 600 keys/secure_boot_signing_key.pem
```

If your team keeps the master copy in AWS S3, download it as described in
[cloud-key-storage-aws.md](cloud-key-storage-aws.md), "Download the Key for a Local Release Build".

Then, on a commit tagged as described in [Versions and changelog](#versions-and-changelog), build:

```sh
./scripts/release/build_release.sh --type release
```

This uses `sdkconfig.defaults`, the board file and the `sdkconfig.release` overlay (enables Secure Boot V2,
flash encryption, turns every test hook off). CMake fails the build if the generated configuration drifts
from those files or has a test hook on, and the script checks the hooks again before packaging. Output ZIP is
`release/<ProjectName>_v<version>.zip`. For a board other than the default, add `--board <name>`; it builds in
`build_release_<name>/`.

> **Note:** The signing key is **never committed to the repo**. The `keys/` directory is gitignored.

### Comparing Local vs CI Output

Both produce the same ZIP structure, listed in [Release ZIP Contents](#release-zip-contents). The packaging
step checks every ZIP it writes; to check one again, for example a ZIP downloaded from CI:

```sh
./scripts/release/create_release.py --check release/<ProjectName>_<version>.zip
```

---

## CI Build (GitHub Actions)

### Workflow: "ESP32 Release Build"

Located at `.github/workflows/esp32_release.yml`. Triggered manually from the Actions tab.

### Inputs

| Input                     | Type                | Description                                                                  |
| ------------------------- | ------------------- | ---------------------------------------------------------------------------- |
| **Branch/Tag**            | Dropdown (built-in) | Select which branch or tag to build from. Release builds need the tag        |
| **Release name**          | Text (optional)     | Dev builds only: ZIP name, defaults to the commit SHA. Release: `v<version>` |
| **Build type**            | Dropdown            | `dev` (default) or `release`                                                 |
| **Upload to GH Releases** | Checkbox            | If checked, attaches ZIP to a GitHub Release (a pre-release for dev builds)  |

### Tags

Create and push the release tag as described in [Versions and changelog](#versions-and-changelog). Annotated
tags (`-a`) are preferred over lightweight tags as they include author, date, and message metadata.

To list existing tags:

```sh
git tag -l "v*"
```

To delete a tag created by mistake, before anything was released from it:

```sh
# Delete locally
git tag -d v1.0.0

# Delete from remote
git push origin --delete v1.0.0
```

### How to Run

1. Go to **GitHub Repository** → **Actions**
2. Select **ESP32 Release Build**
3. Click **Run workflow**
4. Select a **tag** (e.g., `v1.0.0`) or branch from the dropdown
5. For dev builds, optionally enter a **release name**
6. Select **build type** (`dev` or `release`)
7. Check **Upload to GH Releases** if you want to publish

### CI Steps

The main steps, in the order they run. **Release boot in QEMU**, **Run host tests** and **Build and package
firmware** run in the dev image: after **Determine release name**, **Find the dev image** names it and
**Download the dev image** pulls it, so a failed download fails under its own name.

- **Checkout repository** - Fetches repo at selected ref with full history
- **Determine release name** - Release: `v<version.txt>`. Dev: user input → commit SHA fallback
- **Release boot in QEMU** - (release builds only) Runs `./scripts/checks/check_release_boot_qemu.py`: builds
  a release ZIP with a throwaway key, writes it to an emulated chip with plain esptool, boots it in QEMU and
  fails when its first boot burns other eFuses than [security_hardening.md](security_hardening.md) lists. It
  runs before the signing key is restored
- **Restore signing key** - (release builds only) Decodes `SECURE_BOOT_SIGNING_KEY` GitHub Secret
- **Run host tests** - Runs the host unit tests and the script tests inside the dev image
- **Build and package firmware** - Runs `./scripts/release/build_release.sh --type <dev|release>` inside the
  dev image. A release build fails here if the tag, `version.txt` and `CHANGELOG.md` disagree
- **Upload artifact** - ZIP always available as a workflow artifact (downloadable from Actions tab)
- **Upload to GitHub Releases** - (if checkbox checked) Creates a GitHub Release with ZIP attached

### CI Secrets

For release builds, the following secret must be configured:

| Secret                    | Description                         |
| ------------------------- | ----------------------------------- |
| `SECURE_BOOT_SIGNING_KEY` | Base64-encoded RSA-3072 signing key |

`./scripts/release/signing_key.py new` sets it up, once per project: see
[Generating a New Key](#generating-a-new-key).

---

## Signing Key Management

| Location                                                         | Purpose                                         |
| ---------------------------------------------------------------- | ----------------------------------------------- |
| **Master copy** (password manager or encrypted offline storage)  | Source of truth for the signing key             |
| **GitHub Secret** (`SECURE_BOOT_SIGNING_KEY`)                    | Base64-encoded copy for CI                      |
| **Local** (`keys/secure_boot_signing_key.pem`)                   | Copy for a local release build, gitignored      |

No cloud account is needed. To keep the master copy in AWS S3 instead, follow the opt-in guide
[cloud-key-storage-aws.md](cloud-key-storage-aws.md).

The private key is used at **build time only**, to sign the bootloader and the app (done by `idf.py build`
with `sdkconfig.release`). It is **never** in the release ZIP. The chip takes the digest of the public key
from the signed bootloader and burns it at its first boot.

### Generating a New Key

Once per project, when it turns Secure Boot on, from the repository root on the host (it needs gh and
Docker):

```sh
./scripts/release/signing_key.py new    # --repo <owner>/<name> for another repository than origin's
```

It first checks that gh is logged in, that GitHub lets your account list the repository's secrets, and that
the repository has no `SECURE_BOOT_SIGNING_KEY` secret yet; it never replaces one. Then it makes a Secure Boot
V2 RSA-3072 key in the dev image, writes it to `keys/secure_boot_signing_key.pem` (git-ignored, mode 600) and
sets the secret to its base64, passed to `gh secret set` on stdin. The key is never printed. When a check
fails it makes nothing and says why. When setting the secret fails, as it does for a token that may only read
secrets, the key stays in `keys/`, and running the script again sends that same key. Exit codes and every
option: the comment at the top of the script.

Then store the master copy: add `keys/secure_boot_signing_key.pem` to the team password manager or to
encrypted offline storage (or to S3, with the AWS opt-in). GitHub never shows a secret again.

By hand, for example when your account may not set the repository's secrets: make the key in the dev
container, store the master copy, and have someone who may set secrets paste the key's base64 into the
repository's Settings, Secrets and variables, Actions, as `SECURE_BOOT_SIGNING_KEY`. Copy the base64 on the
host straight to the clipboard, so it is never on the screen:

```sh
# In the dev container:
espsecure.py generate_signing_key --version 2 --scheme rsa3072 keys/secure_boot_signing_key.pem
# On the host:
base64 -w 0 keys/secure_boot_signing_key.pem | xclip -selection clipboard   # Linux (Wayland: wl-copy)
base64 -w 0 keys/secure_boot_signing_key.pem | clip.exe                     # WSL
base64 -i keys/secure_boot_signing_key.pem | pbcopy                         # macOS
```

---

## Scripts

### `build_release.sh`

Unified build script for local and CI use.

```sh
./scripts/release/build_release.sh --type dev       # Dev build
./scripts/release/build_release.sh --type release   # Release build (needs signing key and the release tag)
```

Steps:

1. Detects ESP-IDF project root
2. Runs the release check (release builds only)
3. Validates signing key (release builds only)
4. Cleans `build_release/` or `build_dev/` (never `build/`)
5. Builds with the overlay chain for the build type and board (`--board`)
6. Fails if any `CONFIG_TEST_HOOK_*` option is on in the final `sdkconfig`
7. Calls `create_release.py` to package the release ZIP and check it

### `check_release_version.py`

The release check described in [Versions and changelog](#versions-and-changelog). Prints every failed check
and exits non-zero. Its tests: `./scripts/run_all_tests.sh --scripts`.

### `create_release.py`

Packs a build into a release ZIP in Espressif's standard format, so any Espressif tool flashes it.

1. Runs `idf.py merge-bin` for the merged image
2. Reads the build type (Secure Boot on means release) and the board from the build
3. Packs ESP-IDF's flashing files as they are, plus `release.json` and `README.md`
4. Checks the ZIP and fails on any problem: a missing or extra file, the bootloader not at 0x0, a missing
   `release.json` field, `--force` or `--encrypt` in the flash arguments, or a merged image that does not hold
   each image at its offset

`./scripts/release/create_release.py --check <zip>` runs the check alone. It edits nothing: there is no flash
script, no `--force` and no eFuse data in the ZIP, because a release unit secures itself at its first boot
([security_hardening.md](security_hardening.md), "Flashing a blank unit").

### Release ZIP Contents

The same files for a dev and a release build. In a release build the bootloader and the app are signed.

| File                                  | Description                                                                 |
| ------------------------------------- | --------------------------------------------------------------------------- |
| `flash_args`                          | ESP-IDF's, untouched: the images with their offsets, and the flash settings |
| `flasher_args.json`                   | ESP-IDF's, untouched: the same in JSON                                      |
| `bootloader/bootloader.bin`           | Second-stage bootloader, at 0x0 in both build types                         |
| `partition_table/partition-table.bin` | Compiled partition table                                                    |
| `ota_data_initial.bin`                | OTA data partition initial state                                            |
| `<ProjectName>.bin`                   | The app                                                                     |
| `merged-binary.bin`                   | All of the above in one image, gaps included, written at 0x0 (`idf.py merge-bin`) |
| `release.json`                        | Project, version, ESP-IDF and esptool versions, chip, board, build type, and `erase_first` (true for a release) |
| `README.md`                           | How to flash it: esptool, Espressif's Flash Download Tool, or the flasher    |

The bootloader is at 0x0 in a release build too because `sdkconfig.release` sets
`CONFIG_SECURE_BOOT_FLASH_BOOTLOADER_DEFAULT`. Without it ESP-IDF leaves the bootloader of a Secure Boot build
out of its flashing files, and the check fails.

Writing the separate images, as `flash_args` lists them, keeps the data the firmware has stored in NVS: none of
them reaches the NVS partition, the first one after the partition table in `custom_partitions.csv`. The merged
image fills the gaps between the images too, so writing it at 0x0 erases NVS. A dev ZIP's README says so for
each way: the first esptool command and the LopTech flasher write the separate images, the second esptool
command and the Flash Download Tool the merged image. In a release ZIP's README every way erases the flash
first, so nothing is kept there.

That text is not fixed. `create_release.py` reads the NVS partitions (type data, subtype nvs) from the ZIP's
`partition_table/partition-table.bin` and the images from `flash_args`, with their sizes, and writes what each
way does for that build. A project that flashes an NVS image with the app
(`nvs_create_partition_image ... FLASH_IN_PROJECT`) gets a README that says the separate images erase NVS too;
one whose NVS lies past the merged image's end gets one that says the merged image keeps it; one with no NVS
partition, one that says so.
The ZIP check fails a README whose notes do not match its ZIP's partition table and `flash_args`.
