# Every .cpp in this directory is built, so a new test file needs no change here. CONFIGURE_DEPENDS re-checks
# the folder on each build, so a file added to an existing build directory is picked up too. WHOLE_ARCHIVE
# keeps test files that nothing references: TEST_CASE registers each test from a static constructor.
#
# The minimal build leaves out every component nothing requires, and with it that component's settings from
# the production sdkconfig.defaults, without an error. So the platform components the production defaults
# configure are required here: esp_psram (PSRAM), espcoredump (core dump) and esp_vfs_console (the console;
# without it stdout reaches only UART0, never the built-in USB serial). Add any other such component here.
if(CMAKE_SCRIPT_MODE_FILE)
    # ESP-IDF first reads this file in script mode to collect requirements; CONFIGURE_DEPENDS is invalid there.
    file(GLOB TEST_SOURCES "${CMAKE_CURRENT_LIST_DIR}/*.cpp")
else()
    file(GLOB TEST_SOURCES CONFIGURE_DEPENDS "${CMAKE_CURRENT_LIST_DIR}/*.cpp")
endif()

idf_component_register(
    SRCS
        ${TEST_SOURCES}
    PRIV_REQUIRES
        app_core
        unity
        esp_psram
        espcoredump
        esp_vfs_console
    WHOLE_ARCHIVE)
