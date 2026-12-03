cmake_minimum_required(VERSION 3.16)
project(HostTests)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_BUILD_TYPE Debug)
add_compile_options(-g -O0 -Wall -Wextra)
enable_testing()

# --- Unity test framework (from ESP-IDF) ---
# Requires IDF_PATH environment variable to be set.
# Inside devcontainer or after sourcing export.sh, IDF_PATH is always set.
if(NOT DEFINED ENV{IDF_PATH})
    message(FATAL_ERROR "IDF_PATH is not set. Source ESP-IDF export.sh first.")
endif()

# Only Unity's own sources come from ESP-IDF; no ESP-IDF include folder is on a test's include path.
set(UNITY_DIR "$ENV{IDF_PATH}/components/unity/unity/src")
add_library(unity_lib STATIC ${UNITY_DIR}/unity.c)
target_include_directories(unity_lib PUBLIC ${UNITY_DIR})

# Production code under test lives in the shared app_core component, one folder per
# module. Its root is the include directory: #include "<module>/<module>_if.hpp".
set(APP_CORE_DIR "${CMAKE_SOURCE_DIR}/../../components/app_core")

# --- Test registration ---
# One add_host_test(<name> SRCS ...) call per <name>_tests.cpp (cmake/host_tests.cmake).
include(cmake/host_tests.cmake)

# App: counts the boot at init and keeps going when the boot counter fails.
add_host_test(app SRCS ${APP_CORE_DIR}/app/app.cpp)

# Last: fails the configure when a *_tests.cpp file above has no helper call.
check_host_tests_registered()
