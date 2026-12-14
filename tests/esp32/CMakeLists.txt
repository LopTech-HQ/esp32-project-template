# On-target test app: a separate ESP-IDF app that runs every on-target test once and prints one Unity summary.
# It builds the production code through the shared app_core component (ADR 0001), never a copy of it.
# Run it with ./tests/esp32/run_tests.sh (see docs/standards/testing-strategy.md).
cmake_minimum_required(VERSION 3.16)

set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../../components")

# sdkconfig chain: the production sdkconfig.defaults, then the board file (-D BOARD=<name>, else the default
# board), then the test overlay last. The build folder keeps its own sdkconfig, so deleting it also resets the
# configuration (cmake/sdkconfig_layers.cmake).
include("${CMAKE_CURRENT_LIST_DIR}/../../cmake/sdkconfig_layers.cmake")
sdkconfig_layers_begin()

# Test images never carry release settings (secure boot, flash encryption).
if(PROJECT_RELEASE_BUILD)
    sdkconfig_layers_fail("The on-target test app never uses the release overlay (sdkconfig.release)."
        UNSET PROJECT_RELEASE_BUILD)
endif()

set(SDKCONFIG_DEFAULTS
    "${SDKCONFIG_LAYERS_ROOT}/sdkconfig.defaults"
    "${SDKCONFIG_BOARD_FILE}"
    "${CMAKE_CURRENT_LIST_DIR}/sdkconfig.test")
sdkconfig_layers_stamp()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# Build only main and what it requires (app_core, unity) plus the common components; no Wi-Fi, BT, etc.
# Each app_core dependency must therefore be stated in components/app_core/CMakeLists.txt.
idf_build_set_property(MINIMAL_BUILD ON)

project(on_target_tests)

sdkconfig_layers_check()
