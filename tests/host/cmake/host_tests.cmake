# Helper that registers host tests. Each test is tests/host/<name>_tests.cpp.
#
#   add_host_test(<name> [SRCS <file>...])
#       Builds <name>_tests.cpp with the production sources in SRCS (for example
#       ${APP_CORE_DIR}/foo/foo.cpp), links Unity, the shared test utilities and the logger mock, and
#       registers the test with CTest as <name>_tests.
#
# Host tests never see ESP-IDF: business logic is tested through mocks of its interfaces, and wrappers that
# call ESP-IDF get on-target tests (docs/standards/testing-strategy.md).
#
# check_host_tests_registered() goes last in CMakeLists.txt: the configure fails when a *_tests.cpp file has
# no helper call, because a test that is not registered passes by not existing.

set(HOST_TESTS_DIR "${CMAKE_CURRENT_LIST_DIR}/..")

function(add_host_test name)
    cmake_parse_arguments(ARG "" "" "SRCS" ${ARGN})
    if(ARG_UNPARSED_ARGUMENTS)
        message(FATAL_ERROR "add_host_test(${name}): unknown arguments ${ARG_UNPARSED_ARGUMENTS}")
    endif()

    set(test_source "${HOST_TESTS_DIR}/${name}_tests.cpp")
    if(NOT EXISTS "${test_source}")
        message(FATAL_ERROR "add_host_test(${name}): ${test_source} does not exist")
    endif()

    set(target "${name}_tests")
    add_executable(${target} "${test_source}" ${ARG_SRCS} "${HOST_TESTS_DIR}/utils/src/logger_mock.cpp")
    target_include_directories(${target} PRIVATE "${APP_CORE_DIR}" "${HOST_TESTS_DIR}/utils/include")
    target_link_libraries(${target} PRIVATE unity_lib)
    add_test(NAME ${target} COMMAND ${target})
    set_property(GLOBAL APPEND PROPERTY HOST_TESTS_REGISTERED "${name}_tests.cpp")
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
        message(FATAL_ERROR "Host tests with no add_host_test() call in tests/host/CMakeLists.txt: "
            "${missing_text}. A test that is not registered passes by not existing.")
    endif()
    list(LENGTH registered count)
    message(STATUS "Host tests registered: ${count}")
endfunction()
