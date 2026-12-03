# Helpers that register host tests. Each test is tests/host/<name>_tests.cpp; the helper builds it, links
# Unity, the shared test utilities and the logger mock, and registers it with CTest as <name>_tests.
#
#   add_logic_test(<name> [SRCS <file>...] [DEFINES <definition>...])
#       Pure logic: production code that includes no ESP-IDF header at all.
#
#   add_unit_test(<name> [SRCS <file>...] [STUB_SRCS <file>...] [DEFINES <definition>...])
#       Production code that includes one of the shimmed ESP-IDF headers in tests/host/shims (esp_err.h,
#       esp_timer.h, sdkconfig.h). Links the fake esp_timer (fake_esp_timer.hpp) and any STUB_SRCS.
#
# SRCS: production sources under test, for example ${APP_CORE_DIR}/foo/foo.cpp. DEFINES: compile definitions,
# for example CONFIG_TEST_HOOK_FAULT_INJECTION=1 to turn on one sdkconfig.h option.
#
# check_host_tests_registered() goes last in CMakeLists.txt: the configure fails when a *_tests.cpp file has
# no helper call, because a test that is not registered passes by not existing.

set(HOST_TESTS_DIR "${CMAKE_CURRENT_LIST_DIR}/..")
set(HOST_TESTS_SHIMS_DIR "${HOST_TESTS_DIR}/shims")
set(HOST_TESTS_UTILS_DIR "${HOST_TESTS_DIR}/utils")

function(_add_host_test kind name)
    cmake_parse_arguments(ARG "" "" "SRCS;STUB_SRCS;DEFINES" ${ARGN})
    if(ARG_UNPARSED_ARGUMENTS)
        message(FATAL_ERROR "${kind}(${name}): unknown arguments ${ARG_UNPARSED_ARGUMENTS}")
    endif()
    if(kind STREQUAL "add_logic_test" AND ARG_STUB_SRCS)
        message(FATAL_ERROR "add_logic_test(${name}): STUB_SRCS needs add_unit_test")
    endif()

    set(test_source "${HOST_TESTS_DIR}/${name}_tests.cpp")
    if(NOT EXISTS "${test_source}")
        message(FATAL_ERROR "${kind}(${name}): ${test_source} does not exist")
    endif()

    set(target "${name}_tests")
    add_executable(${target} "${test_source}" ${ARG_SRCS} "${HOST_TESTS_UTILS_DIR}/src/logger_mock.cpp")
    target_include_directories(${target} PRIVATE "${APP_CORE_DIR}" "${HOST_TESTS_UTILS_DIR}/include")
    target_link_libraries(${target} PRIVATE unity_lib)
    if(kind STREQUAL "add_unit_test")
        target_include_directories(${target} PRIVATE "${HOST_TESTS_SHIMS_DIR}")
        target_sources(${target} PRIVATE "${HOST_TESTS_UTILS_DIR}/src/fake_esp_timer.cpp" ${ARG_STUB_SRCS})
    endif()
    if(ARG_DEFINES)
        target_compile_definitions(${target} PRIVATE ${ARG_DEFINES})
    endif()
    add_test(NAME ${target} COMMAND ${target})
    set_property(GLOBAL APPEND PROPERTY HOST_TESTS_REGISTERED "${name}_tests.cpp")
endfunction()

function(add_logic_test name)
    _add_host_test(add_logic_test ${name} ${ARGN})
endfunction()

function(add_unit_test name)
    _add_host_test(add_unit_test ${name} ${ARGN})
endfunction()

function(check_host_tests_registered)
    file(GLOB test_files CONFIGURE_DEPENDS RELATIVE "${HOST_TESTS_DIR}" "${HOST_TESTS_DIR}/*_tests.cpp")
    get_property(registered GLOBAL PROPERTY HOST_TESTS_REGISTERED)
    set(missing "")
    foreach(file IN LISTS test_files)
        if(NOT file IN_LIST registered)
            list(APPEND missing "${file}")
        endif()
    endforeach()
    if(missing)
        list(JOIN missing ", " missing_text)
        message(FATAL_ERROR "Host tests with no add_logic_test() or add_unit_test() call in "
            "tests/host/CMakeLists.txt: ${missing_text}. "
            "A test that is not registered passes by not existing.")
    endif()
    list(LENGTH registered count)
    message(STATUS "Host tests registered: ${count}")
endfunction()
