#!/bin/bash
# Build e2e suite firmware images and run the suite's tests, on a board or in QEMU.
#
# Usage:
#   ./tests/e2e/run_e2e.sh <suite>|all [--qemu] [--board <name>] [--port <port>] [-- <pytest args>]
#
#   <suite>         A folder in tests/e2e/suites/. `all` runs every suite, in one pytest run.
#   --qemu          Run in the dev container's QEMU (board esp32s3-qemu) instead of on a board.
#   --board <name>  Board file for a board run (boards/<name>.defaults). Default: boards/default.txt.
#   --port <port>   Serial port of the board. Without it: $ESPPORT, else the only ESP board connected.
#   -- <args>       Passed on to pytest, for example: -- -k boots
#
# Each image of a suite, the default image plus one per tests/e2e/suites/<suite>/sdkconfig.<image>, is built
# with -D TEST=ON -D SUITE=<suite> [-D SUITE_IMAGE=<image>] in build_e2e/<board>/<suite>/<image>/. Its
# sdkconfig is deleted first, so every image always matches its overlay chain. A suite whose build fails is
# reported and left out of the pytest run; the others still run. Pytest then runs with E2E_TARGET=board|qemu,
# and each test flashes (or boots in QEMU) the image it asks for. Per-test logs: build_e2e/<board>/logs/.
#
# Needs an ESP-IDF environment: source export.sh, or run inside the dev container.
# Exit code: 0 only when every build succeeded and pytest passed, which needs at least one passed test.

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
SUITES_DIR="${SCRIPT_DIR}/suites"

SUITE=""
QEMU=false
BOARD=""
PORT="${ESPPORT:-}"
PYTEST_ARGS=()

usage() {
    sed -n '2,11s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
}

# -- Parse arguments ---------------------------------------------------------
while [[ $# -gt 0 ]]; do
    case $1 in
        --qemu) QEMU=true; shift ;;
        --board|--port)
            if [[ -z "${2:-}" ]]; then
                echo "$1 needs a value" >&2
                exit 2
            fi
            if [[ "$1" == "--board" ]]; then BOARD="$2"; else PORT="$2"; fi
            shift 2
            ;;
        --) shift; PYTEST_ARGS=("$@"); break ;;
        -h|--help) usage; exit 0 ;;
        -*)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
        *)
            if [[ -n "${SUITE}" ]]; then
                echo "One suite (or all) per run, got '${SUITE}' and '$1'" >&2
                exit 2
            fi
            SUITE="$1"
            shift
            ;;
    esac
done

if [[ -z "${SUITE}" ]]; then
    usage >&2
    exit 2
fi
if ! command -v idf.py >/dev/null 2>&1; then
    echo "idf.py not found. Source ESP-IDF's export.sh or run inside the dev container." >&2
    exit 2
fi

# -- Target and board --------------------------------------------------------
if [[ "${QEMU}" == true ]]; then
    if [[ -n "${BOARD}" ]]; then
        echo "--qemu always uses the esp32s3-qemu board; drop --board" >&2
        exit 2
    fi
    BOARD="esp32s3-qemu"
    E2E_TARGET="qemu"
    SERVICES="idf,qemu"
else
    BOARD="${BOARD:-$(tr -d '[:space:]' < "${ROOT_DIR}/boards/default.txt")}"
    E2E_TARGET="board"
    SERVICES="esp,idf"
fi
BOARD_FILE="${ROOT_DIR}/boards/${BOARD}.defaults"
if [[ ! -f "${BOARD_FILE}" ]]; then
    echo "Unknown board: ${BOARD} (no boards/${BOARD}.defaults)" >&2
    exit 2
fi
CHIP="$(sed -n 's/^CONFIG_IDF_TARGET="\(.*\)"$/\1/p' "${BOARD_FILE}")"
BUILD_ROOT="${ROOT_DIR}/build_e2e/${BOARD}"

# -- Suites ------------------------------------------------------------------
SUITES=()
if [[ "${SUITE}" == "all" ]]; then
    for dir in "${SUITES_DIR}"/*/; do
        [[ -f "${dir}sdkconfig.suite" ]] && SUITES+=("$(basename "${dir}")")
    done
elif [[ -f "${SUITES_DIR}/${SUITE}/sdkconfig.suite" ]]; then
    SUITES=("${SUITE}")
else
    echo "Unknown suite: ${SUITE} (no tests/e2e/suites/${SUITE}/sdkconfig.suite)" >&2
    exit 2
fi
if [[ ${#SUITES[@]} -eq 0 ]]; then
    echo "No suites in tests/e2e/suites/" >&2
    exit 2
fi

# -- Build every image of every suite ----------------------------------------
BUILT=()
FAILED_BUILDS=()
for suite in "${SUITES[@]}"; do
    images=(default)
    for overlay in "${SUITES_DIR}/${suite}"/sdkconfig.*; do
        image="${overlay##*/sdkconfig.}"
        [[ "${image}" != "suite" ]] && images+=("${image}")
    done

    suite_ok=true
    for image in "${images[@]}"; do
        dir="${BUILD_ROOT}/${suite}/${image}"
        args=(-D "BOARD=${BOARD}" -D TEST=ON -D "SUITE=${suite}")
        [[ "${image}" != "default" ]] && args+=(-D "SUITE_IMAGE=${image}")
        mkdir -p "${dir}"
        rm -f "${dir}/sdkconfig"
        echo "Building ${suite}/${image} for ${BOARD}..."
        if ! idf.py -C "${ROOT_DIR}" -B "${dir}" "${args[@]}" build > "${dir}/e2e_build.log" 2>&1; then
            echo "Build FAILED: ${suite}/${image}. Last lines of ${dir}/e2e_build.log:"
            tail -n 25 "${dir}/e2e_build.log"
            suite_ok=false
        fi
    done
    if [[ "${suite_ok}" == true ]]; then
        BUILT+=("${suite}")
    else
        FAILED_BUILDS+=("${suite}")
    fi
done

# -- Run the tests -----------------------------------------------------------
PYTEST_RESULT=1
if [[ ${#BUILT[@]} -gt 0 ]]; then
    if [[ "${QEMU}" == false && -z "${PORT}" ]]; then
        PORT="$(python "${ROOT_DIR}/tests/esp32/serial_runner.py" select-port)" || exit 1
    fi

    paths=()
    for suite in "${BUILT[@]}"; do
        paths+=("${SUITES_DIR}/${suite}")
    done
    port_args=()
    [[ "${QEMU}" == false ]] && port_args=(--port "${PORT}")

    echo "Running ${BUILT[*]} on ${E2E_TARGET} (${BOARD})..."
    # pytest-embedded's own core dump check at teardown is off: conftest.py reads core dumps itself, the same
    # way on a board and in QEMU.
    E2E_TARGET="${E2E_TARGET}" E2E_BUILD_ROOT="${BUILD_ROOT}" python -m pytest \
        -c "${SCRIPT_DIR}/pytest.ini" --rootdir "${SCRIPT_DIR}" "${paths[@]}" \
        --embedded-services "${SERVICES}" --target "${CHIP}" "${port_args[@]}" \
        --root-logdir "${BUILD_ROOT}/logs" --skip-check-coredump y \
        "${PYTEST_ARGS[@]}"
    PYTEST_RESULT=$?
fi

# -- Summary -----------------------------------------------------------------
echo ""
echo "E2E summary (${E2E_TARGET}, ${BOARD}):"
for suite in "${BUILT[@]}"; do
    echo "  ${suite}: built"
done
for suite in "${FAILED_BUILDS[@]}"; do
    echo "  ${suite}: build FAILED, not run"
done
if [[ ${#BUILT[@]} -gt 0 ]]; then
    echo "  pytest: $([[ ${PYTEST_RESULT} -eq 0 ]] && echo PASSED || echo "FAILED (exit ${PYTEST_RESULT})")"
fi

if [[ ${#FAILED_BUILDS[@]} -gt 0 || ${PYTEST_RESULT} -ne 0 ]]; then
    echo "E2E: FAILED"
    exit 1
fi
echo "E2E: PASSED"
