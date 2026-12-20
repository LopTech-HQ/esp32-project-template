# The following lines of boilerplate have to be in your project's CMakeLists
# in this exact order for cmake to work correctly
cmake_minimum_required(VERSION 3.16)

# sdkconfig overlay chain (docs/standards/build-system.md, "sdkconfig Layering"), applied in this order:
#   sdkconfig.defaults, boards/<board>.defaults   every build (-D BOARD=<name>, else boards/default.txt)
#   sdkconfig.test                                -D TEST=ON: the firmware with its test hooks on
#   tests/e2e/suites/<name>/sdkconfig.suite       -D SUITE=<name>: an e2e suite's overlay
#   tests/e2e/suites/<name>/sdkconfig.<image>     -D SUITE_IMAGE=<image>: one of the suite's extra images
#   sdkconfig.release                             -D PROJECT_RELEASE_BUILD=ON, never with TEST or SUITE
# Build folders: build/ (dev), build_test/ (test), build_release/ (release), build_dev/ (dev package from
# scripts/release/build_release.sh), plus _<board> for a board other than the default. Each keeps its own
# sdkconfig.
include("${CMAKE_CURRENT_LIST_DIR}/cmake/sdkconfig_layers.cmake")
sdkconfig_layers_begin()

set(_project_test OFF)
if(DEFINED TEST AND NOT "${TEST}" STREQUAL "")
    string(TOUPPER "${TEST}" _test_value)
    if(_test_value MATCHES "^(ON|YES|TRUE|Y|1)$")
        set(_project_test ON)
    elseif(NOT _test_value MATCHES "^(OFF|NO|FALSE|N|0)$")
        sdkconfig_layers_fail("TEST=${TEST}: use -D TEST=ON (or OFF)." UNSET TEST)
    endif()
endif()
set(_project_suite "")
if(DEFINED SUITE AND NOT "${SUITE}" STREQUAL "")
    set(_project_suite "${SUITE}")
    if(NOT _project_suite MATCHES "^[A-Za-z0-9_-]+$")
        sdkconfig_layers_fail("SUITE=${SUITE}: a suite name has only letters, digits, '_' and '-'."
            UNSET SUITE)
    endif()
endif()
set(_project_suite_image "")
if(DEFINED SUITE_IMAGE AND NOT "${SUITE_IMAGE}" STREQUAL "")
    set(_project_suite_image "${SUITE_IMAGE}")
    if(NOT _project_suite_image MATCHES "^[A-Za-z0-9_-]+$" OR _project_suite_image STREQUAL "suite")
        sdkconfig_layers_fail("SUITE_IMAGE=${SUITE_IMAGE}: an image name has only letters, digits, '_' and "
            "'-', and is not 'suite'." UNSET SUITE_IMAGE)
    endif()
    if(_project_suite STREQUAL "")
        sdkconfig_layers_fail("SUITE_IMAGE=${SUITE_IMAGE} needs the suite it belongs to: -D SUITE=<suite>."
            UNSET SUITE_IMAGE)
    endif()
endif()

set(SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/sdkconfig.defaults" "${SDKCONFIG_BOARD_FILE}")
if(PROJECT_RELEASE_BUILD)
    if(_project_test OR NOT _project_suite STREQUAL "")
        sdkconfig_layers_fail("A release build (-D PROJECT_RELEASE_BUILD=ON) never takes the test overlay "
            "(-D TEST=ON) or a suite overlay (-D SUITE=). Configure the release in a fresh build_release/.")
    endif()
    list(APPEND SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/sdkconfig.release")
else()
    if(_project_test)
        list(APPEND SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/sdkconfig.test")
    endif()
    if(NOT _project_suite STREQUAL "")
        set(_suite_overlay "${CMAKE_CURRENT_LIST_DIR}/tests/e2e/suites/${_project_suite}/sdkconfig.suite")
        if(NOT EXISTS "${_suite_overlay}")
            sdkconfig_layers_fail("No overlay for suite ${_project_suite}: "
                "tests/e2e/suites/${_project_suite}/sdkconfig.suite does not exist." UNSET SUITE)
        endif()
        list(APPEND SDKCONFIG_DEFAULTS "${_suite_overlay}")
    endif()
    if(NOT _project_suite_image STREQUAL "")
        set(_image_overlay
            "${CMAKE_CURRENT_LIST_DIR}/tests/e2e/suites/${_project_suite}/sdkconfig.${_project_suite_image}")
        if(NOT EXISTS "${_image_overlay}")
            sdkconfig_layers_fail("No overlay for image ${_project_suite_image} of suite ${_project_suite}: "
                "tests/e2e/suites/${_project_suite}/sdkconfig.${_project_suite_image} does not exist."
                UNSET SUITE_IMAGE)
        endif()
        list(APPEND SDKCONFIG_DEFAULTS "${_image_overlay}")
    endif()
endif()

# build/ belongs to the plain `idf.py build` and the IDE: the dev build for the default board. Any other
# variant there would stay in its CMake cache and quietly change every later plain build.
set(_variant_folder "build")
if(PROJECT_RELEASE_BUILD)
    string(APPEND _variant_folder "_release")
elseif(_project_test OR NOT _project_suite STREQUAL "")
    string(APPEND _variant_folder "_test")
endif()
if(NOT _project_suite STREQUAL "")
    string(APPEND _variant_folder "_${_project_suite}")
endif()
if(NOT _project_suite_image STREQUAL "")
    string(APPEND _variant_folder "_${_project_suite_image}")
endif()
if(NOT SDKCONFIG_BOARD STREQUAL SDKCONFIG_DEFAULT_BOARD)
    string(APPEND _variant_folder "_${SDKCONFIG_BOARD}")
endif()
get_filename_component(_build_folder "${CMAKE_BINARY_DIR}" NAME)
if(_build_folder STREQUAL "build" AND NOT _variant_folder STREQUAL "build")
    sdkconfig_layers_fail("build/ is the plain dev build folder for the default board. Configure this "
        "variant in its own folder: idf.py -B ${_variant_folder} ..."
        UNSET BOARD TEST SUITE SUITE_IMAGE PROJECT_RELEASE_BUILD)
endif()
sdkconfig_layers_stamp()

# Test-only faults (docs/standards/testing-strategy.md, "Fault injection"). Always listed; the component
# compiles to nothing unless CONFIG_TEST_HOOK_FAULT_INJECTION and a fault's own option are on.
list(APPEND EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/tests/fault_injection")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# Firmware version. version.txt is the one version source (docs/release_process.md, "Versions and changelog").
# A plain build reports <version>-dev+<git sha>, so a dev image never looks like a release. Only
# scripts/release/build_release.sh --type release sets PROJECT_VER (with PROJECT_RELEASE_BUILD), in its own
# build directory, after the release check. Any other PROJECT_VER, such as one an older release script cached
# in build/, stays in the CMake cache and would label every later build, so it is dropped here.
if(DEFINED CACHE{PROJECT_VER} AND NOT PROJECT_RELEASE_BUILD)
    message(WARNING "Ignoring PROJECT_VER=${PROJECT_VER} from the CMake cache: only "
                    "scripts/release/build_release.sh --type release sets the version.")
    unset(PROJECT_VER CACHE)
endif()
if(NOT DEFINED PROJECT_VER)
    file(STRINGS "${CMAKE_CURRENT_LIST_DIR}/version.txt" _version LIMIT_COUNT 1)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${CMAKE_CURRENT_LIST_DIR}/version.txt")
    # ESP-IDF's git_describe also re-runs CMake when HEAD moves. --exclude=* skips tags: always the commit
    # SHA, plus -dirty with local changes.
    git_describe(_git_revision "${CMAKE_CURRENT_LIST_DIR}" "--exclude=*")
    if(_git_revision MATCHES "NOTFOUND")
        set(PROJECT_VER "${_version}-dev")
    else()
        set(PROJECT_VER "${_version}-dev+${_git_revision}")
    endif()
endif()

project(Project)

# Release images never carry test code, and their sdkconfig must match the chain exactly.
if(PROJECT_RELEASE_BUILD)
    sdkconfig_layers_forbid_test_hooks()
    sdkconfig_layers_check(STRICT)
else()
    sdkconfig_layers_check()
endif()
