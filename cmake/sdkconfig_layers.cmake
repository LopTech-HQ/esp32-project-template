# sdkconfig overlay chain, shared by the firmware (CMakeLists.txt) and the on-target test app
# (tests/esp32/CMakeLists.txt). Include it before ESP-IDF's project.cmake.
#
# Each project lists its own chain in SDKCONFIG_DEFAULTS; this file supplies the parts they share:
#   sdkconfig_layers_begin()     board file, build target and sdkconfig location (before project.cmake)
#   sdkconfig_layers_stamp()     one variant per build folder (after SDKCONFIG_DEFAULTS, before project.cmake)
#   sdkconfig_layers_check()     drift check of the generated sdkconfig (after project())
#   sdkconfig_layers_forbid_test_hooks()   release guard (after project())
# The chain, boards and build folders: docs/standards/build-system.md, "sdkconfig Layering".

include_guard(GLOBAL)

get_filename_component(SDKCONFIG_LAYERS_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." REALPATH)

# sdkconfig_layers_fail(<message part>... [UNSET <cache variable>...])
# Fails the configure with the message parts joined. Each UNSET name is removed from the CMake cache first, so
# a switch passed by mistake does not stick to the build folder and the next plain build works again.
function(sdkconfig_layers_fail)
    cmake_parse_arguments(PARSE_ARGV 0 ARG "" "" "UNSET")
    foreach(name IN LISTS ARG_UNSET)
        unset(${name} CACHE)
    endforeach()
    string(JOIN "" message ${ARG_UNPARSED_ARGUMENTS})
    message(FATAL_ERROR "${message}")
endfunction()

# Board, build target and sdkconfig location. Sets in the caller's scope:
#   SDKCONFIG_BOARD           board name: -D BOARD=<name>, else the one in boards/default.txt
#   SDKCONFIG_BOARD_FILE      boards/<board>.defaults
#   SDKCONFIG_DEFAULT_BOARD   the name in boards/default.txt
#   IDF_TARGET                the chip, from CONFIG_IDF_TARGET in the board file
#   SDKCONFIG                 <build dir>/sdkconfig, unless the caller passed one
function(sdkconfig_layers_begin)
    set(root "${SDKCONFIG_LAYERS_ROOT}")

    # The chain is assembled from the switches. A hand-made one would bypass the release guards.
    if(DEFINED CACHE{SDKCONFIG_DEFAULTS} OR NOT "$ENV{SDKCONFIG_DEFAULTS}" STREQUAL "")
        sdkconfig_layers_fail("SDKCONFIG_DEFAULTS is set (-D or environment). This project builds the "
            "overlay chain itself from -D BOARD=, -D TEST=ON, -D SUITE= and -D PROJECT_RELEASE_BUILD=ON. "
            "Unset SDKCONFIG_DEFAULTS and use those switches (docs/standards/build-system.md, "
            "\"sdkconfig Layering\")."
            UNSET SDKCONFIG_DEFAULTS)
    endif()

    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${root}/boards/default.txt")
    file(STRINGS "${root}/boards/default.txt" default_board LIMIT_COUNT 1)
    string(STRIP "${default_board}" default_board)
    set(board "${default_board}")
    if(DEFINED BOARD AND NOT "${BOARD}" STREQUAL "")
        set(board "${BOARD}")
    endif()
    set(board_file "${root}/boards/${board}.defaults")
    if(NOT EXISTS "${board_file}")
        file(GLOB boards RELATIVE "${root}/boards" "${root}/boards/*.defaults")
        list(TRANSFORM boards REPLACE "\\.defaults$" "")
        string(JOIN ", " boards ${boards})
        sdkconfig_layers_fail("No board file boards/${board}.defaults for BOARD=${board}. Boards: ${boards}."
            UNSET BOARD)
    endif()

    # The chip comes only from the board file. A different IDF_TARGET from the environment, the CMake cache
    # (idf.py set-target, -D IDF_TARGET=) or an IDE fails here instead of building for the wrong chip.
    file(STRINGS "${board_file}" target_line REGEX "^CONFIG_IDF_TARGET=\"[^\"]+\"$" LIMIT_COUNT 1)
    if(NOT target_line)
        sdkconfig_layers_fail("boards/${board}.defaults has no CONFIG_IDF_TARGET=\"<chip>\" line.")
    endif()
    string(REGEX REPLACE "^CONFIG_IDF_TARGET=\"([^\"]+)\"$" "\\1" target "${target_line}")
    # No semicolons in message text: CMake would read them as list separators.
    string(CONCAT how_to_switch "The chip comes from the board file. To build for another chip, add a board "
        "file for it and pass -D BOARD=<name>. idf.py set-target does not apply to this project.")
    if(NOT "$ENV{IDF_TARGET}" STREQUAL "" AND NOT "$ENV{IDF_TARGET}" STREQUAL "${target}")
        sdkconfig_layers_fail("IDF_TARGET=$ENV{IDF_TARGET} in the environment does not match chip ${target} "
            "of board ${board} (boards/${board}.defaults). Unset IDF_TARGET. ${how_to_switch}")
    endif()
    if(DEFINED CACHE{IDF_TARGET} AND NOT "$CACHE{IDF_TARGET}" STREQUAL "${target}")
        sdkconfig_layers_fail("IDF_TARGET=$CACHE{IDF_TARGET} (from idf.py set-target, -D IDF_TARGET= or an "
            "IDE) does not match chip ${target} of board ${board} (boards/${board}.defaults). "
            "${how_to_switch}"
            UNSET IDF_TARGET)
    endif()

    # Every build keeps its sdkconfig in its own build folder; nothing writes one to the project root.
    # (An empty -D SDKCONFIG= would make ESP-IDF fall back to <project>/sdkconfig.)
    if(NOT DEFINED SDKCONFIG OR "${SDKCONFIG}" STREQUAL "")
        set(SDKCONFIG "${CMAKE_BINARY_DIR}/sdkconfig" PARENT_SCOPE)
    endif()

    set(SDKCONFIG_BOARD "${board}" PARENT_SCOPE)
    set(SDKCONFIG_BOARD_FILE "${board_file}" PARENT_SCOPE)
    set(SDKCONFIG_DEFAULT_BOARD "${default_board}" PARENT_SCOPE)
    set(IDF_TARGET "${target}" PARENT_SCOPE)
endfunction()

# One variant per sdkconfig. The variant lives in the CMake cache (-D TEST=ON and so on), and idf.py deletes
# the cache after any failed configure, so the next plain configure of build_release/ would quietly become a
# dev configure on top of the release sdkconfig. To stop that, <sdkconfig>.chain records the chain the
# sdkconfig was generated from, and a configure that asks for another chain fails.
# Call it after setting SDKCONFIG_DEFAULTS and before ESP-IDF's project.cmake.
function(sdkconfig_layers_stamp)
    set(chain)
    foreach(file IN LISTS SDKCONFIG_DEFAULTS)
        file(RELATIVE_PATH relative "${SDKCONFIG_LAYERS_ROOT}" "${file}")
        list(APPEND chain "${relative}")
    endforeach()
    string(JOIN " " chain ${chain})
    # Resolved the way ESP-IDF resolves it (relative to the project folder).
    get_filename_component(sdkconfig "${SDKCONFIG}" ABSOLUTE)
    set(stamp "${sdkconfig}.chain")
    if(EXISTS "${sdkconfig}" AND EXISTS "${stamp}")
        file(READ "${stamp}" previous)
        string(STRIP "${previous}" previous)
        if(NOT previous STREQUAL chain)
            message(FATAL_ERROR "${sdkconfig} was generated from the overlay chain\n  ${previous}\nbut this "
                "configure asks for\n  ${chain}\nA build folder keeps one variant. Pass the same switches "
                "again (idf.py deletes the CMake cache, which held them, after a failed configure), "
                "configure this variant in its own folder, or delete the build folder to start over.")
        endif()
    endif()
    file(WRITE "${stamp}" "${chain}\n")
endfunction()

# Compares the generated sdkconfig with a clean one from the same chain (scripts/checks/check_sdkconfig.py)
# and adds the chain files to CMAKE_CONFIGURE_DEPENDS, so editing one reruns CMake and this check.
# STRICT (release builds, and any build with the CI environment variable set): drift or an UNRESOLVED key
# fails the configure. Otherwise each one is a WARNING line. A chip or flash size that differs from the board
# file fails every build.
function(sdkconfig_layers_check)
    cmake_parse_arguments(ARG "STRICT" "" "" ${ARGN})

    idf_build_get_property(python PYTHON)
    idf_build_get_property(sdkconfig SDKCONFIG)
    idf_build_get_property(defaults SDKCONFIG_DEFAULTS)
    idf_build_get_property(target IDF_TARGET)
    idf_build_get_property(root_kconfig __ROOT_KCONFIG)
    idf_build_get_property(root_sdkconfig_rename __ROOT_SDKCONFIG_RENAME)
    idf_build_get_property(config_env_path CONFIG_ENV_PATH)
    idf_build_get_property(minimal_build MINIMAL_BUILD)

    # The same generator command ESP-IDF runs (tools/cmake/kconfig.cmake, kconfgen_basecommand), including
    # the <file>.<target> files it adds, without --config and the outputs. The script adds those.
    set(defaults_args)
    foreach(file IN LISTS defaults)
        list(APPEND defaults_args --defaults "${file}")
        set_property(DIRECTORY "${CMAKE_SOURCE_DIR}" APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${file}")
        if(EXISTS "${file}.${target}")
            list(APPEND defaults_args --defaults "${file}.${target}")
            set_property(DIRECTORY "${CMAKE_SOURCE_DIR}" APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
                "${file}.${target}")
        endif()
    endforeach()
    if(minimal_build)
        set(minimal_build "y")
    else()
        set(minimal_build "n")
    endif()

    set(strict_arg)
    string(TOLOWER "$ENV{CI}" ci)
    if(ARG_STRICT OR (NOT ci STREQUAL "" AND NOT ci STREQUAL "false" AND NOT ci STREQUAL "0"))
        set(strict_arg --strict)
    endif()

    execute_process(
        COMMAND "${python}" "${SDKCONFIG_LAYERS_ROOT}/scripts/checks/check_sdkconfig.py" --sdkconfig "${sdkconfig}"
            --board-file "${SDKCONFIG_BOARD_FILE}" ${strict_arg} --
            "${python}" -m kconfgen --list-separator=semicolon --kconfig "${root_kconfig}"
            --sdkconfig-rename "${root_sdkconfig_rename}" ${defaults_args}
            --env "IDF_MINIMAL_BUILD=${minimal_build}" --env-file "${config_env_path}"
        WORKING_DIRECTORY "${SDKCONFIG_LAYERS_ROOT}"
        RESULT_VARIABLE result)
    if(NOT result EQUAL 0)
        message(FATAL_ERROR "sdkconfig check failed for ${sdkconfig} (errors above). See "
            "docs/standards/build-system.md, \"Checking the sdkconfig\".")
    endif()
endfunction()

# Release guard: fails when any CONFIG_TEST_HOOK_* option is set in the generated sdkconfig. Hooks are bools,
# so an off hook is a "# CONFIG_TEST_HOOK_... is not set" line and any assignment line means it is on.
function(sdkconfig_layers_forbid_test_hooks)
    idf_build_get_property(sdkconfig SDKCONFIG)
    file(STRINGS "${sdkconfig}" hooks REGEX "^CONFIG_TEST_HOOK_[A-Za-z0-9_]+=")
    if(hooks)
        string(JOIN ", " hooks ${hooks})
        message(FATAL_ERROR "Release build with test hooks on: ${hooks} (${sdkconfig}). Release images never "
            "carry test code; sdkconfig.release pins every hook to n.")
    endif()
endfunction()
