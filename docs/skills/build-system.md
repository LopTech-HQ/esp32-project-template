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
coredump, data, coredump,0xF20000, 64K,
```

`nvs_keys` holds the NVS encryption keys. It stays unused until `CONFIG_NVS_ENCRYPTION` is turned on in
`sdkconfig.release`, and it sits in the free space below `ota_0`, so turning encryption on later does not move
any partition.

Configured in `sdkconfig.defaults`:
```
CONFIG_PARTITION_TABLE_CUSTOM=y
CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="custom_partitions.csv"
```

---

## sdkconfig Layering

Two config layers are merged at build time:

| File | Purpose |
|---|---|
| `sdkconfig.defaults` | Base config: flash size, PSRAM, partition table, core dump |
| `sdkconfig.release` | Release overlay: optimization, secure boot, flash encryption, watchdogs |

Dev build (default): only `sdkconfig.defaults` is applied.
Release build: `sdkconfig.defaults` + `sdkconfig.release` merged.

This is how `build_release.sh` controls it, always in `build_release/` with the `sdkconfig` inside it, so a
release never changes `build/` or the root `sdkconfig`:
```bash
# Dev: version comes from version.txt as <version>-dev+<git sha> (top-level CMakeLists.txt)
idf.py -B build_release -D SDKCONFIG=build_release/sdkconfig build

# Release: only after scripts/check_release_version.py passes
idf.py -B build_release -D SDKCONFIG=build_release/sdkconfig \
    -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.release" -D PROJECT_VER="<version>" build
```

Never pass `-D PROJECT_VER` to a plain `idf.py build`: CMake caches it in `build/`, and every later build
there reports that version. Versions and the release check: `docs/release_process.md`, "Versions and
changelog".

The generated `sdkconfig` is gitignored. Never commit it.

---

## Building the Project

```bash
idf.py build                     # Dev build
idf.py -p /dev/ttyACM0 flash    # Flash to device
idf.py -p /dev/ttyACM0 monitor  # Serial monitor
idf.py fullclean                 # Clean everything
```

Via VS Code: use the ESP-IDF extension tasks defined in `.vscode/tasks.json`.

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
