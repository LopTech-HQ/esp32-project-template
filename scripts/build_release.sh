#!/bin/bash
#
# Build and package ESP32 firmware for release or development.
#
# Usage:
#   ./scripts/build_release.sh --type dev                    # Dev build
#   ./scripts/build_release.sh --type release                # Release build (secure boot), gated
#   ./scripts/build_release.sh --type dev --name my-build    # Dev build with a custom ZIP name
#
# Version (docs/release_process.md, "Versions and changelog"):
#   - version.txt is the one version source.
#   - Release builds embed <version> and are named v<version>. They refuse to build unless
#     scripts/check_release_version.py passes: tag v<version> on HEAD, newest CHANGELOG.md entry is <version>,
#     [Unreleased] is empty.
#   - Dev builds embed <version>-dev+<git sha>, set by the top-level CMakeLists.txt. --name only names the
#     ZIP.
#
# Build directory: build_release/ by default, with its own sdkconfig inside it. This script never touches
# build/ or the root sdkconfig that a plain `idf.py build` uses, so nothing from a release leaks into later
# dev builds.
#
# Requirements:
#   - ESP-IDF environment must be sourced (IDF_PATH set)
#   - For release builds: signing key at keys/secure_boot_signing_key.pem
#     (download from S3: aws s3 cp s3://<bucket>/keys/secure_boot_signing_key.pem keys/)

set -e  # Exit immediately if a command fails
set -o pipefail  # Catch errors in piped commands

# Locate the ESP-IDF project directory (directory containing CMakeLists.txt + sdkconfig.defaults)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# Verify this is an ESP-IDF project
if [[ ! -f "$TOP_DIR/CMakeLists.txt" ]] || [[ ! -f "$TOP_DIR/sdkconfig.defaults" ]]; then
  echo "❌ Could not find ESP-IDF project at $TOP_DIR (missing CMakeLists.txt or sdkconfig.defaults)."
  exit 1
fi

echo "📌 Detected project root: $TOP_DIR"
cd "$TOP_DIR"

# Default values
BUILD_DIR="$TOP_DIR/build_release"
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
    --signing-key)
      SIGNING_KEY="$2"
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
    *)
      echo "❌ Unknown argument: $1"
      exit 1
      ;;
  esac
done

if [[ "$RELEASE_TYPE" != "release" && "$RELEASE_TYPE" != "dev" ]]; then
  echo "❌ Invalid release type: $RELEASE_TYPE. Use 'release' or 'dev'."
  exit 1
fi

# The plain build directory belongs to `idf.py build`. Building here would cache this build's settings in it.
abs_path() { python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"; }
if [[ "$(abs_path "$BUILD_DIR")" == "$(abs_path "$TOP_DIR/build")" ]]; then
  echo "❌ --build-dir must not be build/: that is the plain 'idf.py build' directory."
  exit 1
fi

# ── Resolve version and release name ───────────────────────────────
if [[ "$RELEASE_TYPE" == "release" ]]; then
  if [[ -n "$RELEASE_NAME" ]]; then
    echo "❌ Release builds are named v<version> from version.txt. Drop --name."
    exit 1
  fi
  python3 "$TOP_DIR/scripts/check_release_version.py" --repo "$TOP_DIR"
  VERSION="$(tr -d '[:space:]' < "$TOP_DIR/version.txt")"
  RELEASE_NAME="v$VERSION"
  echo "📌 Release version: $VERSION"
elif [[ "$RELEASE_NAME" =~ ^v[0-9] ]]; then
  echo "❌ Dev ZIP name '$RELEASE_NAME' looks like a release tag. Use a name not starting with v<digit>."
  exit 1
elif [[ -n "$RELEASE_NAME" ]]; then
  echo "📌 Using user-provided ZIP name: $RELEASE_NAME (the image reports <version>-dev+<git sha>)"
else
  echo "📌 Dev build: the image and ZIP name report <version>-dev+<git sha>"
fi

echo "🚀 Starting ${RELEASE_TYPE^^} Build..."
echo "📁 Using build directory: $BUILD_DIR"

# Ensure ESP-IDF is sourced
if [[ -z "$IDF_PATH" ]]; then
  echo "❌ ESP-IDF environment is not sourced. Please source export.sh before running this script."
  exit 1
fi

# Validate signing key for release builds
if [[ "$RELEASE_TYPE" == "release" ]]; then
  echo "🔑 Using signing key: $SIGNING_KEY"
  if [[ ! -f "$SIGNING_KEY" ]]; then
    echo "❌ Signing key not found: $SIGNING_KEY"
    echo "💡 Download it from S3:"
    echo "   aws s3 cp s3://<bucket>/keys/secure_boot_signing_key.pem keys/secure_boot_signing_key.pem"
    exit 1
  fi
fi

# Start from a clean build directory; its sdkconfig is generated fresh from the defaults below
if [[ -d "$BUILD_DIR" ]]; then
  echo "🗑️ Removing old build directory: $BUILD_DIR"
  rm -rf "$BUILD_DIR"
fi
mkdir -p "$BUILD_DIR"

# Build the project based on release type
echo "🛠️ Building project..."
if [[ "$RELEASE_TYPE" == "release" ]]; then
  idf.py -B "$BUILD_DIR" -D SDKCONFIG="$BUILD_DIR/sdkconfig" \
    -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.release" \
    -D PROJECT_VER="$VERSION" -D PROJECT_RELEASE_BUILD=ON build \
    || { echo "❌ Release build failed!"; exit 1; }
  echo "📦 Running release packaging script..."
  python3 "$TOP_DIR/scripts/create_release.py" --build-dir "$BUILD_DIR" --signing-key "$SIGNING_KEY" --name "$RELEASE_NAME" || { echo "❌ Release packaging failed!"; exit 1; }
else
  idf.py -B "$BUILD_DIR" -D SDKCONFIG="$BUILD_DIR/sdkconfig" build \
    || { echo "❌ Development build failed!"; exit 1; }
  echo "📦 Running development packaging script..."
  python3 "$TOP_DIR/scripts/create_release.py" --build-dir "$BUILD_DIR" \
    ${RELEASE_NAME:+--name "$RELEASE_NAME"} || { echo "❌ Development packaging failed!"; exit 1; }
fi

echo "🎉 ${RELEASE_TYPE^^} build completed successfully!"
