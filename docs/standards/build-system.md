# Build System

Reference for ESP-IDF CMake patterns and build configuration used in this template.

---

## Component Registration

All production code lives in the shared ESP-IDF component `components/app_core` (ADR 0001). ESP-IDF gives
each app its own `main` component, so keeping production code out of `main/` lets a second app, such as the
on-target test app, build the same sources by adding `app_core` to its components.

Every production source file must be listed in `components/app_core/CMakeLists.txt` via
`idf_component_register()`:

```cmake
idf_component_register(
    SRCS
        "app/app.cpp"
        "gpio_handler/gpio_handler.cpp"
        "spi_manager/spi_manager.cpp"
        "logger/logger.cpp"
    INCLUDE_DIRS
        ".")
```

`main/CMakeLists.txt` holds only the composition root and requires `app_core`:

```cmake
idf_component_register(
    SRCS
        "main.cpp"
    REQUIRES
        app_core)
```

When adding a new component:
1. Create `components/app_core/foo/foo_if.hpp`
2. Create `components/app_core/foo/foo.hpp`
3. Create `components/app_core/foo/foo.cpp`
4. Add `"foo/foo.cpp"` to SRCS in `components/app_core/CMakeLists.txt`

Unlike `main`, `app_core` does not see every component in the build automatically. If the new code calls an
ESP-IDF component outside the common set (e.g. `esp_driver_gpio`, `esp_wifi`, `nvs_flash`), add it to
`PRIV_REQUIRES` in `components/app_core/CMakeLists.txt`, or to `REQUIRES` if a public `app_core` header
includes its headers.

---

## Managed Component Dependencies

Declare an external library in the manifest of the component that uses it:
`components/app_core/idf_component.yml` for production code, `main/idf_component.yml` only for something the
composition root itself needs:

```yaml
dependencies:
  idf: ">=5.3.0"
  espressif/button: "*"
  bblanchon/arduinojson: "^7.4.2"
```

Install/update with:
```bash
idf.py reconfigure   # Downloads managed components into managed_components/
```

The `managed_components/` directory is gitignored — always run `idf.py reconfigure` after cloning.

---

## Kconfig Project Configuration

`components/app_core/Kconfig.projbuild` defines the options used by production code, visible in menuconfig.
Options only the composition root needs go in `main/Kconfig.projbuild`.

```kconfig
menu "Project Configuration"

    config HARDWARE_PLATFORM_NAME
        string "Hardware platform name"
        default "ESP32-S3"
        help
            Identifies the hardware platform in device info responses.

    config MY_FEATURE_ENABLED
        bool "Enable My Feature"
        default y
        help
            Set to n to compile out the feature entirely.

endmenu
```

Access in code: `CONFIG_HARDWARE_PLATFORM_NAME`, `CONFIG_MY_FEATURE_ENABLED`

---

## Partition Table

The default partition table is `custom_partitions.csv` — a 16MB OTA layout:

```
nvs,      data, nvs,     ,        24K,
otadata,  data, ota,     ,        8K,
phy_init, data, phy,     ,        4K,
nvs_keys, data, nvs_keys,,        4K,  encrypted
ota_0,    app,  ota_0,   0x20000, 4M,
ota_1,    app,  ota_1,   0x420000, 4M,
storage,  data, spiffs,  0x820000, 7M,
coredump, data, coredump,0xF20000, 64K,  encrypted
```

`nvs_keys` holds the NVS encryption keys of a release build (`CONFIG_NVS_ENCRYPTION` in `sdkconfig.release`).
Dev and test builds leave it empty. How the keys get there: `docs/security_hardening.md`, "NVS encryption".
`coredump` is flagged `encrypted` too, so a release unit stores its core dumps encrypted; without flash
encryption the flag does nothing.

Configured in `sdkconfig.defaults`:
```
CONFIG_PARTITION_TABLE_CUSTOM=y
CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="custom_partitions.csv"
```

---

## sdkconfig Layering

The top-level `CMakeLists.txt` assembles the configuration from overlay files before ESP-IDF's `project.cmake`
runs (shared code: `cmake/sdkconfig_layers.cmake`). This list of files is the overlay chain; later files win:

| File | Applied | Holds |
|---|---|---|
| `sdkconfig.defaults` | Every build | Partition table, core dump, main task stack, watchdogs |
| `boards/<board>.defaults` | Every build (`-D BOARD=<name>`, else `boards/default.txt`) | Chip, flash size, PSRAM |
| `sdkconfig.test` | Test builds (`-D TEST=ON`) | Test hooks on, for e2e and fault injection |
| `tests/e2e/suites/<name>/sdkconfig.suite` | `-D SUITE=<name>` | One e2e suite's settings |
| `tests/e2e/suites/<name>/sdkconfig.<image>` | `-D SUITE_IMAGE=<image>`, with `-D SUITE=` | One extra image of that suite |
| `sdkconfig.release` | Release builds (`-D PROJECT_RELEASE_BUILD=ON`) | Optimization, secure boot, flash encryption, NVS encryption, no serial output, hooks off |

- **Dev**: defaults, board. **Test**: defaults, board, `sdkconfig.test`, then the suite and image overlays if
  any (e2e images, built by `tests/e2e/run_e2e.sh`).
  **Release**: defaults, board, `sdkconfig.release`.
- A release configure with `-D TEST=ON` or `-D SUITE=` fails. So does a hand-made `SDKCONFIG_DEFAULTS` (`-D`
  or environment), in this project and in the on-target test app: the switches are the only way in.
- The on-target test app (`tests/esp32/`) has its own chain: defaults, board, `tests/esp32/sdkconfig.test`. It
  refuses `-D PROJECT_RELEASE_BUILD=ON`.

### Boards

A board file holds what belongs to the hardware: `CONFIG_IDF_TARGET`, the flash size and the PSRAM block.
`boards/esp32s3-n16r8.defaults` (16 MB flash, 8 MB octal PSRAM) is the default, named in `boards/default.txt`.
The partition table stays in `sdkconfig.defaults`; a board with another flash size overrides it in its own
file.

CMake takes the build target from the board file. An `IDF_TARGET` from the environment, from
`idf.py set-target` or from an IDE that differs from the board's chip fails the configure. To build for
another chip, add `boards/<name>.defaults` and pass `-D BOARD=<name>`.

### Build folders

Every build writes its configuration to `<build dir>/sdkconfig`, never to the project root, so variants never
share one:

| Variant | Folder | Command |
|---|---|---|
| Dev | `build/` | `idf.py build` |
| Test | `build_test/` | `idf.py -B build_test -D TEST=ON build` |
| Release | `build_release/` | `./scripts/build_release.sh --type release` |
| Dev package (ZIP) | `build_dev/` | `./scripts/build_release.sh --type dev` |
| E2E suite image | `build_e2e/<board>/<suite>/<image>/` | `./tests/e2e/run_e2e.sh <suite> [--qemu]` |

A board other than the default appends `_<board>`: `idf.py -B build_<board> -D BOARD=<board> build`. The
switches stay in each folder's CMake cache, so later builds in that folder keep the variant. `build/` belongs
to the plain `idf.py build` and the IDE: configuring any other variant there fails and names the right folder.

A build folder keeps one variant. Next to `<build dir>/sdkconfig`, `sdkconfig.chain` records the overlay chain
it was generated from, and a configure that asks for another chain fails. This matters because idf.py deletes
the CMake cache after any failed configure: without the record, the next plain `idf.py -B build_release build`
would quietly configure a dev build on top of the release sdkconfig. Pass the same switches again, or delete
the folder to start over.

The release build goes through `build_release.sh`, which deletes `build_release/` and configures it fresh,
with `-D PROJECT_RELEASE_BUILD=ON` and the version (`--board <name>` for another board). Its dev packages
(`--type dev`) build the same way in `build_dev/`:

```bash
# Dev: version comes from version.txt as <version>-dev+<git sha> (top-level CMakeLists.txt)
./scripts/build_release.sh --type dev

# Release: only after scripts/check_release_version.py passes
./scripts/build_release.sh --type release
```

Never pass `-D PROJECT_VER` to a plain `idf.py build`: CMake caches it in `build/`, and every later build
there reports that version. Versions and the release check: `docs/release_process.md`, "Versions and
changelog".

Older versions of this template wrote `sdkconfig` to the project root. Delete one if it is still there:
nothing uses it, but `idf.py` still reads it for its target check when a build folder is new. Never commit a
generated `sdkconfig`. Do not run `idf.py save-defconfig`: it overwrites `sdkconfig.defaults` with the whole
chain.

### Test hooks

`components/app_core/Kconfig.projbuild` has a "Test hooks" menu: `CONFIG_TEST_HOOK_FAULT_INJECTION`,
`CONFIG_TEST_HOOK_TEST_COMMANDS` and `CONFIG_TEST_HOOK_VERBOSE_LOG`, all default `n`. `sdkconfig.test` turns
them on, `sdkconfig.release` pins them off. Every hook is a bool. Two more stay off even in test builds, and a
suite image turns them on: `CONFIG_TEST_HOOK_CRASH_AT_BOOT` (the smoke suite's crash image) and each fault's own
option in `tests/fault_injection/Kconfig` (`testing-strategy.md`, "Fault injection"). Wrap test-only code in
them:

```cpp
#if CONFIG_TEST_HOOK_TEST_COMMANDS
    registerTestCommands();
#endif
```

A release build fails when any `CONFIG_TEST_HOOK_*` option is set (any `CONFIG_TEST_HOOK_...=` line): in CMake
after the configuration is generated, and in `build_release.sh` after the build, before packaging. Give every
new hook the `CONFIG_TEST_HOOK_` prefix so both checks catch it. `build_release.sh` also fails when the ELF
holds any `fault_injection::` symbol, whatever the configuration says.

---

## Checking the sdkconfig

ESP-IDF loads the overlay files first and then lets an existing `sdkconfig` override them. A value changed
with menuconfig, by hand or by an IDE therefore stays in `<build dir>/sdkconfig`, and so does an old value
after an overlay file changes. To catch that, CMake runs `scripts/check_sdkconfig.py` on every configure. It
regenerates a clean configuration from the same chain with ESP-IDF's own generator, in a temp folder, and
compares:

- **Drift**: a key whose value in `<build dir>/sdkconfig` differs from the clean configuration, with the value
  found and the value the chain gives.
- **UNRESOLVED**: a key an overlay file sets that does not take effect, judged against the chain up to that
  file: an unmet dependency, or an option this ESP-IDF does not have (a typo, a removed option), even one
  pinned to `n`. A later overlay may still override it.
- **Board**: the chip and the flash size, compared with the board file itself, so neither menuconfig nor a
  later overlay can change them.

Editing an overlay file reruns CMake and the check (the chain files are in `CMAKE_CONFIGURE_DEPENDS`).

| Build | Drift or UNRESOLVED | Chip or flash size differs from the board file |
|---|---|---|
| Dev, test | One `WARNING` line per key; the build continues | Fails |
| Release, and any build with `CI` set | Fails | Fails |

Dev builds only warn, so menuconfig still works for a quick experiment:

```
WARNING: sdkconfig drift: CONFIG_FREERTOS_HZ is 1000, the overlay chain gives 100
```

To clear the warning, either:

- delete `<build dir>/sdkconfig` (for example `build/sdkconfig`) and build again, which goes back to the
  chain; or
- move the value into the overlay file it belongs to, with the maintainer's OK, and then delete
  `<build dir>/sdkconfig`.

When a default changes (an overlay file, a board file), the old value stays in the sdkconfig of every build
folder that already has one. Delete that file or build in a separate folder (`-B`, "Build folders"), and
before you flash, check the `<build dir>/sdkconfig` of the folder the image comes from, not another variant's.
Reason: the sdkconfig of an old build overrides the new default, so the flashed image can carry a value that
no file in the repository gives.

Release builds fail on drift because a release must be exactly what the committed files describe; a value
from someone's menuconfig session must never reach a signed image. `build_release.sh` starts each release from
an empty folder, so a release only drifts when something edits the configuration during the build. There is
no committed snapshot of the generated `sdkconfig`: every ESP-IDF update would turn it into a noisy diff.

`scripts/check_variants.sh` configures dev, test and release one after another, then each alone in a fresh
folder, and fails unless each variant comes out the same both ways (it runs with `CI=1`, so any drift or
UNRESOLVED key also fails it).

---

## Building the Project

```bash
idf.py build                                  # Dev build in build/
idf.py -B build_test -D TEST=ON build         # Test build (test hooks on) in build_test/
idf.py -p /dev/ttyACM0 flash                  # Flash to device
idf.py -p /dev/ttyACM0 monitor                # Serial monitor
idf.py fullclean                              # Clean everything
```

Via VS Code: use the ESP-IDF extension tasks defined in `.vscode/tasks.json`. The dev container points the
extension at `build/sdkconfig` (`idf.sdkconfigFilePath`).

### clangd

`.clangd` reads `build/compile_commands.json` from a dev build and removes the GCC-only flags clangd rejects
(`-mdisable-hardware-atomics`, `-fstrict-volatile-bitfields`, `-fno-tree-switch-conversion`,
`-fno-shrink-wrap`). Run `idf.py build` (or `idf.py reconfigure`) once before opening the project. To find the
standard library headers, start clangd with
`--query-driver=/opt/esp/tools/xtensa-esp-elf/**/bin/xtensa-esp32s3-elf-*` (in VS Code: `clangd.arguments`).

---

## Host Test Build System

Host tests use a standalone CMake project (not ESP-IDF):

```cmake
cmake_minimum_required(VERSION 3.16)
project(HostTests)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Unity from ESP-IDF
set(UNITY_DIR $ENV{IDF_PATH}/components/unity/unity/src)

# Each test gets its own executable
add_executable(foo_tests
    foo_tests.cpp
    ${CMAKE_SOURCE_DIR}/../../components/app_core/foo/foo.cpp
    utils/src/logger_mock.cpp)

target_include_directories(foo_tests PRIVATE
    ${CMAKE_SOURCE_DIR}/../../components/app_core
    utils/include
    ${UNITY_DIR})
```

See `tests/host/CMakeLists.txt` for the complete template.
