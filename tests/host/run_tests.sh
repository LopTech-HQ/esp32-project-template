#!/bin/bash
# Run all host unit tests.
# Requires IDF_PATH to be set (source ESP-IDF export.sh or run inside devcontainer).
# The tests build with the host compiler even when ESP-IDF is active in this shell.

set -e
set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="${SCRIPT_DIR}/build"

# Keep the ESP cross toolchains out of the host build. export.sh puts them on PATH ahead of /usr/bin,
# and their unprefixed binutils (as, ld, ar) break the host gcc. CC/CXX may also name a cross compiler.
# cmake and ninja from the ESP-IDF tools stay on PATH.
unset CC CXX
HOST_PATH=""
IFS=':' read -r -a PATH_DIRS <<< "${PATH}"
for dir in "${PATH_DIRS[@]}"; do
    case "${dir}" in
        */xtensa-esp*-elf/* | */riscv32-esp-elf/* | */esp-clang/* | *ulp-elf/*) ;;
        *) HOST_PATH="${HOST_PATH:+${HOST_PATH}:}${dir}" ;;
    esac
done
export PATH="${HOST_PATH}"

echo "Building host unit tests..."
cmake -B "${BUILD_DIR}" -S "${SCRIPT_DIR}" -G Ninja -DCMAKE_BUILD_TYPE=Debug
cmake --build "${BUILD_DIR}"

echo ""
echo "Running host unit tests..."
cd "${BUILD_DIR}"
ctest --output-on-failure

echo ""
echo "All host unit tests passed."
