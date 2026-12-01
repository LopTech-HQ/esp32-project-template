# On-target test app: a separate ESP-IDF app that runs every on-target test once and prints one Unity summary.
# It builds the production code through the shared app_core component (ADR 0001), never a copy of it.
# Run it with ./tests/esp32/run_tests.sh (see docs/skills/testing-strategy.md).
cmake_minimum_required(VERSION 3.16)

set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../../components")

# Production defaults, then the test overlay last. A caller can replace the production part of the chain
# with -D SDKCONFIG_DEFAULTS=... or the SDKCONFIG_DEFAULTS environment variable (relative paths resolve from
# this directory); the test overlay is still appended.
if(DEFINED SDKCONFIG_DEFAULTS)
    set(BASE_DEFAULTS ${SDKCONFIG_DEFAULTS})
elseif(DEFINED ENV{SDKCONFIG_DEFAULTS})
    set(BASE_DEFAULTS $ENV{SDKCONFIG_DEFAULTS})
else()
    set(BASE_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/../../sdkconfig.defaults")
endif()

# Test images never carry release settings (secure boot, flash encryption).
if("${BASE_DEFAULTS}" MATCHES "sdkconfig\\.release")
    message(FATAL_ERROR "The on-target test app never uses the release overlay (sdkconfig.release).")
endif()

set(SDKCONFIG_DEFAULTS ${BASE_DEFAULTS} "${CMAKE_CURRENT_LIST_DIR}/sdkconfig.test")

# Keep the generated sdkconfig in the build directory, so deleting build/ also resets the configuration.
if(NOT DEFINED SDKCONFIG)
    set(SDKCONFIG "${CMAKE_BINARY_DIR}/sdkconfig")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# Build only main and what it requires (app_core, unity) plus the common components; no Wi-Fi, BT, etc.
# Each app_core dependency must therefore be stated in components/app_core/CMakeLists.txt.
idf_build_set_property(MINIMAL_BUILD ON)

project(on_target_tests)
