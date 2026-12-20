#!/bin/bash
#
# Build and package ESP32 firmware for release or development.
#
# Usage:
#   ./scripts/release/build_release.sh --type dev                    # Dev build
#   ./scripts/release/build_release.sh --type release                # Release build (secure boot), gated
#   ./scripts/release/build_release.sh --type dev --name my-build    # Dev build with a custom ZIP name
#   ./scripts/release/build_release.sh --type release --board <name> # Release build for another board
#
# Version (docs/release_process.md, "Versions and changelog"):
#   - version.txt is the one version source.
#   - Release builds embed <version> and are named v<version>. They refuse to build unless
#     scripts/release/check_release_version.py passes: tag v<version> on HEAD, newest CHANGELOG.md entry is
#     <version>, [Unreleased] is empty.
#   - Dev builds embed <version>-dev+<git sha>, set by the top-level CMakeLists.txt. --name only names the
#     ZIP.
#
# Configuration (docs/standards/build-system.md, "sdkconfig Layering"): the top-level CMakeLists.txt assembles
# the sdkconfig overlay chain from the switches this script passes:
#   - dev:     sdkconfig.defaults, then boards/<board>.defaults
#   - release: the same, then sdkconfig.release (-D PROJECT_RELEASE_BUILD=ON). CMake fails a release whose
#              sdkconfig drifts from that chain or has a test hook on.
#   --board <name> picks boards/<name>.defaults; without it, the default board in boards/default.txt.
# After the build this script checks the final sdkconfig once more and fails, before packaging, if any
# CONFIG_TEST_HOOK_* option is on, and fails if the ELF holds any fault-injection code (fault_injection::
# symbols, see docs/standards/testing-strategy.md, "Fault injection").
#
# Build directory: build_release/ for a release, build_dev/ for a dev package, plus _<board> for a board
# other than the default, each with its own sdkconfig inside it. The directory is deleted and configured fresh
# on every run. This script never touches build/, so nothing from it leaks into later plain dev builds.
#
# Packaging: scripts/release/create_release.py packs the build into release/<project>_<name>.zip in
# Espressif's standard format (ESP-IDF's flashing files, a merged image, release.json, README.md) and checks
# the ZIP.
#
# Requirements:
#   - ESP-IDF environment must be sourced (IDF_PATH set)
#   - For release builds: signing key at keys/secure_boot_signing_key.pem
#     (copied from its master copy, see docs/release_process.md "Signing Key Management")

set -e  # Exit immediately if a command fails
set -o pipefail  # Catch errors in piped commands

# Locate the ESP-IDF project directory (directory containing CMakeLists.txt + sdkconfig.defaults)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOP_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

# Verify this is an ESP-IDF project
if [[ ! -f "$TOP_DIR/CMakeLists.txt" ]] || [[ ! -f "$TOP_DIR/sdkconfig.defaults" ]]; then
  echo "Could not find ESP-IDF project at $TOP_DIR (missing CMakeLists.txt or sdkconfig.defaults)."
  exit 1
fi

echo "Detected project root: $TOP_DIR"
cd "$TOP_DIR"

# Default values
BUILD_DIR=""        # Empty = build_release or build_dev by type, plus _<board> for another board
BOARD=""            # Empty = the default board (boards/default.txt)
# The key sdkconfig.release names (CONFIG_SECURE_BOOT_SIGNING_KEY): the build signs with this one and no other.
SIGNING_KEY="$TOP_DIR/keys/secure_boot_signing_key.pem"
RELEASE_TYPE="dev"  # Default to dev (safe default)
RELEASE_NAME=""     # Empty = auto-detect

# Parse script arguments
while [[ $# -gt 0 ]]; do
  case $1 in
    --build-dir)
      BUILD_DIR="$2"
      shift 2
      ;;
    --type)
      RELEASE_TYPE="$2"
      shift 2
      ;;
    --name)
      RELEASE_NAME="$2"
      shift 2
      ;;
    --board)
      BOARD="$2"
      shift 2
      ;;
    *)
      echo "Unknown argument: $1"
      exit 1
      ;;
  esac
done

if [[ "$RELEASE_TYPE" != "release" && "$RELEASE_TYPE" != "dev" ]]; then
  echo "Invalid release type: $RELEASE_TYPE. Use 'release' or 'dev'."
  exit 1
fi

# Board and build directory
DEFAULT_BOARD="$(tr -d '[:space:]' < "$TOP_DIR/boards/default.txt")"
BOARD="${BOARD:-$DEFAULT_BOARD}"
if [[ ! -f "$TOP_DIR/boards/$BOARD.defaults" ]]; then
  echo "Unknown board: $BOARD (no boards/$BOARD.defaults)."
  exit 1
fi
if [[ -z "$BUILD_DIR" ]]; then
  if [[ "$RELEASE_TYPE" == "release" ]]; then
    BUILD_DIR="$TOP_DIR/build_release"
  else
    BUILD_DIR="$TOP_DIR/build_dev"
  fi
  if [[ "$BOARD" != "$DEFAULT_BOARD" ]]; then
    BUILD_DIR="${BUILD_DIR}_$BOARD"
  fi
fi

# The plain build directory belongs to `idf.py build`. Building here would cache this build's settings in it.
abs_path() { python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"; }
if [[ "$(abs_path "$BUILD_DIR")" == "$(abs_path "$TOP_DIR/build")" ]]; then
  echo "--build-dir must not be build/: that is the plain 'idf.py build' directory."
  exit 1
fi

# --- Resolve version and release name ---
if [[ "$RELEASE_TYPE" == "release" ]]; then
  if [[ -n "$RELEASE_NAME" ]]; then
    echo "Release builds are named v<version> from version.txt. Drop --name."
    exit 1
  fi
  python3 "$TOP_DIR/scripts/release/check_release_version.py" --repo "$TOP_DIR"
  VERSION="$(tr -d '[:space:]' < "$TOP_DIR/version.txt")"
  RELEASE_NAME="v$VERSION"
  echo "Release version: $VERSION"
elif [[ "$RELEASE_NAME" =~ ^v[0-9] ]]; then
  echo "Dev ZIP name '$RELEASE_NAME' looks like a release tag. Use a name not starting with v<digit>."
  exit 1
elif [[ -n "$RELEASE_NAME" ]]; then
  echo "Using user-provided ZIP name: $RELEASE_NAME (the image reports <version>-dev+<git sha>)"
else
  echo "Dev build: the image and ZIP name report <version>-dev+<git sha>"
fi

echo "Starting ${RELEASE_TYPE^^} Build..."
echo "Board: $BOARD"
echo "Using build directory: $BUILD_DIR"

# Ensure ESP-IDF is sourced
if [[ -z "$IDF_PATH" ]]; then
  echo "ESP-IDF environment is not sourced. Please source export.sh before running this script."
  exit 1
fi

# Validate signing key for release builds
if [[ "$RELEASE_TYPE" == "release" ]]; then
  echo "Using signing key: $SIGNING_KEY"
  if [[ ! -f "$SIGNING_KEY" ]]; then
    echo "Signing key not found: $SIGNING_KEY"
    echo "Copy it from the key's master copy to keys/secure_boot_signing_key.pem."
    echo "See docs/release_process.md, \"Signing Key Management\"."
    exit 1
  fi
fi

# Start from a clean build directory; its sdkconfig is generated fresh from the overlay chain
if [[ -d "$BUILD_DIR" ]]; then
  echo "Removing old build directory: $BUILD_DIR"
  rm -rf "$BUILD_DIR"
fi
mkdir -p "$BUILD_DIR"

# Test code never ships: fail before packaging if the final sdkconfig has any test hook on.
check_test_hooks() {
  local sdkconfig="$BUILD_DIR/sdkconfig"
  if [[ ! -f "$sdkconfig" ]]; then
    echo "Error: $sdkconfig not found after the build."
    exit 1
  fi
  local hooks
  hooks="$(grep -E '^CONFIG_TEST_HOOK_[A-Za-z0-9_]+=' "$sdkconfig" || true)"
  if [[ -n "$hooks" ]]; then
    echo "Error: test hooks are on in $sdkconfig:"
    echo "$hooks"
    echo "Packaged images never carry test code. Turn the hooks off in the overlay that sets them."
    exit 1
  fi
  echo "Test hooks: all off in $sdkconfig"
}

# Fault-injection code never ships either: fail if the ELF has any fault_injection:: symbol
# (tests/fault_injection puts every fault there), whatever the sdkconfig says.
check_fault_symbols() {
  local nm elf symbols
  nm="$(sed -n 's/^CMAKE_NM:FILEPATH=//p' "$BUILD_DIR/CMakeCache.txt")"
  elf="$BUILD_DIR/$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["app_elf"])' \
    "$BUILD_DIR/project_description.json")"
  if [[ ! -x "$nm" || ! -f "$elf" ]]; then
    echo "Error: cannot check for fault-injection code (nm: '$nm', ELF: '$elf')."
    exit 1
  fi
  symbols="$("$nm" -C "$elf" | grep 'fault_injection::' || true)"
  if [[ -n "$symbols" ]]; then
    echo "Error: fault-injection code in $elf:"
    echo "$symbols" | head -n 10
    echo "Packaged images never carry test code. Check the fault options in tests/fault_injection."
    exit 1
  fi
  echo "Fault injection: no fault_injection:: symbols in $elf"
}

# Build the project based on release type
echo "Building project..."
if [[ "$RELEASE_TYPE" == "release" ]]; then
  idf.py -B "$BUILD_DIR" -D BOARD="$BOARD" -D PROJECT_VER="$VERSION" -D PROJECT_RELEASE_BUILD=ON build \
    || { echo "Release build failed!"; exit 1; }
  check_test_hooks
  check_fault_symbols
  echo "Running release packaging script..."
  python3 "$TOP_DIR/scripts/release/create_release.py" --build-dir "$BUILD_DIR" --name "$RELEASE_NAME" \
    || { echo "Release packaging failed!"; exit 1; }
else
  idf.py -B "$BUILD_DIR" -D BOARD="$BOARD" build \
    || { echo "Development build failed!"; exit 1; }
  check_test_hooks
  check_fault_symbols
  echo "Running development packaging script..."
  python3 "$TOP_DIR/scripts/release/create_release.py" --build-dir "$BUILD_DIR" \
    ${RELEASE_NAME:+--name "$RELEASE_NAME"} || { echo "Development packaging failed!"; exit 1; }
fi

echo "${RELEASE_TYPE^^} build completed successfully!"
