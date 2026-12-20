#!/bin/bash
# Check that the build variants do not leak into each other.
#
# Configures dev, test and release one after another (idf.py reconfigure, no full build), then each again
# alone in a fresh folder, and compares the six generated sdkconfig files: each variant must come out the
# same both ways. It also fails when a variant matches dev (its overlay had no effect), when any configure
# reports drift or an UNRESOLVED key (it runs with CI=1, so the sdkconfig check is strict), when the
# project root gains or changes an sdkconfig, and when the release folder, its CMake cache lost (as idf.py
# does after a failed configure), configures again without its switches instead of failing.
#
# Usage:
#   ./scripts/checks/check_variants.sh [--board <name>] [--keep]
#
#   --board <name>  Board file boards/<name>.defaults. Default: boards/default.txt.
#   --keep          Keep the temp folder with the six build folders and their logs.
#
# Needs an ESP-IDF environment: source export.sh, or run inside the dev container. All build folders are
# created in a temp folder; build/, build_test/ and build_release/ in the project are not touched.
# Exit code: 0 when every check passes.

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"

BOARD=""
KEEP=false

usage() {
    sed -n '2,19s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
}

while [[ $# -gt 0 ]]; do
    case $1 in
        --board)
            if [[ -z "${2:-}" ]]; then
                echo "--board needs a value" >&2
                exit 2
            fi
            BOARD="$2"
            shift 2
            ;;
        --keep)    KEEP=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if ! command -v idf.py >/dev/null 2>&1; then
    echo "idf.py not found. Source ESP-IDF's export.sh or run inside the dev container." >&2
    exit 2
fi

DEFAULT_BOARD="$(tr -d '[:space:]' < "${ROOT_DIR}/boards/default.txt")"
BOARD="${BOARD:-${DEFAULT_BOARD}}"
if [[ ! -f "${ROOT_DIR}/boards/${BOARD}.defaults" ]]; then
    echo "Unknown board: ${BOARD} (no boards/${BOARD}.defaults)" >&2
    exit 2
fi
SUFFIX=""
if [[ "${BOARD}" != "${DEFAULT_BOARD}" ]]; then
    SUFFIX="_${BOARD}"
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/check_variants.XXXXXX")"
if [[ "${KEEP}" == true ]]; then
    echo "Keeping ${WORK_DIR}"
else
    trap 'rm -rf "${WORK_DIR}"' EXIT
fi

VARIANTS=(dev test release)
declare -A FOLDER=([dev]="build" [test]="build_test" [release]="build_release")
declare -A SWITCHES=([dev]="" [test]="-D TEST=ON" [release]="-D PROJECT_RELEASE_BUILD=ON")

FAILED=0
fail() {
    echo "FAILED: $*"
    FAILED=1
}

root_sdkconfig_state() {
    if [[ -f "${ROOT_DIR}/sdkconfig" ]]; then
        sha256sum "${ROOT_DIR}/sdkconfig" | cut -d ' ' -f 1
    else
        echo "none"
    fi
}

# configure <variant> <parent folder>: configures the variant in <parent>/<its build folder>
configure() {
    local variant="$1"
    local dir="$2/${FOLDER[$variant]}${SUFFIX}"
    local log="$2/${variant}.log"
    mkdir -p "$2"
    # shellcheck disable=SC2086  # SWITCHES holds zero or two words
    if CI=1 idf.py -C "${ROOT_DIR}" -B "${dir}" -D BOARD="${BOARD}" ${SWITCHES[$variant]} reconfigure \
        > "${log}" 2>&1; then
        echo "  ${variant}: configured in ${dir}"
    else
        fail "${variant}: configure failed in ${dir}. Last lines of ${log}:"
        tail -n 25 "${log}"
        return 1
    fi
}

ROOT_BEFORE="$(root_sdkconfig_state)"

echo "Configuring dev, test and release one after another (board ${BOARD})..."
for variant in "${VARIANTS[@]}"; do
    configure "${variant}" "${WORK_DIR}/together"
done

echo "Configuring each variant alone in a fresh folder..."
for variant in "${VARIANTS[@]}"; do
    configure "${variant}" "${WORK_DIR}/alone_${variant}"
done

echo "Comparing the six configs..."
for variant in "${VARIANTS[@]}"; do
    together="${WORK_DIR}/together/${FOLDER[$variant]}${SUFFIX}/sdkconfig"
    alone="${WORK_DIR}/alone_${variant}/${FOLDER[$variant]}${SUFFIX}/sdkconfig"
    if [[ ! -f "${together}" || ! -f "${alone}" ]]; then
        fail "${variant}: sdkconfig missing"
    elif diff -u "${together}" "${alone}" > "${WORK_DIR}/${variant}.diff"; then
        keys="$(grep -c '^CONFIG_' "${alone}")"
        echo "  ${variant}: configured after the others and alone: identical (${keys} keys)"
    else
        fail "${variant}: configured after the others differs from configured alone:"
        head -n 40 "${WORK_DIR}/${variant}.diff"
    fi
done

dev_config="${WORK_DIR}/alone_dev/${FOLDER[dev]}${SUFFIX}/sdkconfig"
for variant in test release; do
    other="${WORK_DIR}/alone_${variant}/${FOLDER[$variant]}${SUFFIX}/sdkconfig"
    if [[ -f "${dev_config}" && -f "${other}" ]]; then
        if cmp -s "${dev_config}" "${other}"; then
            fail "${variant}: same config as dev, its overlay had no effect"
        else
            echo "  ${variant}: differs from dev in $(diff "${dev_config}" "${other}" | grep -c '^>') lines"
        fi
    fi
done

echo "Reconfiguring the release folder without its switches, its CMake cache deleted..."
release_dir="${WORK_DIR}/together/${FOLDER[release]}${SUFFIX}"
rm -f "${release_dir}/CMakeCache.txt"
if CI=1 idf.py -C "${ROOT_DIR}" -B "${release_dir}" -D BOARD="${BOARD}" reconfigure \
    > "${WORK_DIR}/release_lost_cache.log" 2>&1; then
    fail "release folder: configured as dev on top of the release sdkconfig"
# CMake wraps the message, so match it with the line breaks folded into spaces.
elif tr -s ' \n' '  ' < "${WORK_DIR}/release_lost_cache.log" \
        | grep -q "was generated from the overlay chain"; then
    echo "  release folder without its switches: refused"
else
    fail "release folder without its switches: failed for another reason:"
    tail -n 25 "${WORK_DIR}/release_lost_cache.log"
fi

ROOT_AFTER="$(root_sdkconfig_state)"
if [[ "${ROOT_BEFORE}" != "${ROOT_AFTER}" ]]; then
    fail "the project root sdkconfig changed (${ROOT_BEFORE} -> ${ROOT_AFTER});" \
        "builds must write only <build dir>/sdkconfig"
else
    echo "  project root sdkconfig: unchanged (${ROOT_AFTER})"
fi

echo ""
if [[ "${FAILED}" -ne 0 ]]; then
    echo "check_variants: FAILED"
    exit 1
fi
echo "check_variants: PASSED"
