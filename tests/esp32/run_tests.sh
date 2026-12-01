#!/bin/bash
# Build the on-target test app, flash it, run every on-target test once on the board, and report the result.
#
# Usage:
#   ./tests/esp32/run_tests.sh [--port <port>] [--build-only]
#
#   --port <port>   Serial port of the board. Without it: $ESPPORT, else the only ESP device connected
#                   (asks when several are connected and this runs in a terminal; fails otherwise).
#   --build-only    Build the on-target test app and stop. No board needed (CI).
#
# Environment:
#   ESPPORT                  Serial port, as --port (--port wins).
#   ON_TARGET_TEST_TIMEOUT   Seconds from reset to the Unity summary before the run fails. Default: 120.
#
# Needs an ESP-IDF environment: source export.sh, or run inside the dev container.
# Exit code: 0 only when the Unity summary reports at least one test and zero failures.

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BUILD_DIR="${SCRIPT_DIR}/build"
ELF="${BUILD_DIR}/on_target_tests.elf"
LOG="${BUILD_DIR}/on_target_tests.log"

PORT="${ESPPORT:-}"
BUILD_ONLY=false
TIMEOUT="${ON_TARGET_TEST_TIMEOUT:-120}"

usage() {
    sed -n '2,16s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
}

# ── Parse arguments ───────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case $1 in
        --port)
            if [[ -z "${2:-}" ]]; then
                echo "❌ --port needs a value" >&2
                exit 2
            fi
            PORT="$2"
            shift 2
            ;;
        --build-only) BUILD_ONLY=true; shift ;;
        -h|--help)    usage; exit 0 ;;
        *)
            echo "❌ Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [[ ! "${TIMEOUT}" =~ ^[1-9][0-9]*$ ]]; then
    echo "❌ ON_TARGET_TEST_TIMEOUT must be a whole number of seconds, got '${TIMEOUT}'" >&2
    exit 2
fi

if ! command -v idf.py >/dev/null 2>&1; then
    echo "❌ idf.py not found. Source ESP-IDF's export.sh or run inside the dev container." >&2
    exit 2
fi

# ── Build ─────────────────────────────────────────────────────────────────────
echo "🔨 Building the on-target test app..."
idf.py -C "${SCRIPT_DIR}" -B "${BUILD_DIR}" build || exit 1

if [[ "${BUILD_ONLY}" == true ]]; then
    echo "✅ On-target test app built: ${ELF}"
    exit 0
fi

# ── Flash ─────────────────────────────────────────────────────────────────────
if [[ -z "${PORT}" ]]; then
    PORT="$(python "${SCRIPT_DIR}/serial_runner.py" select-port)" || exit 1
fi

echo "📟 Flashing the on-target test app to ${PORT}..."
idf.py -C "${SCRIPT_DIR}" -B "${BUILD_DIR}" -p "${PORT}" flash || exit 1

# ── Run ───────────────────────────────────────────────────────────────────────
# Console baud rate as the build configured it (CONFIG_ESP_CONSOLE_UART_BAUDRATE).
BAUD="$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["monitor_baud"])' \
    "${BUILD_DIR}/project_description.json")" || BAUD=115200

echo "🧪 Running on-target tests (timeout ${TIMEOUT} s)..."
python "${SCRIPT_DIR}/serial_runner.py" run --port "${PORT}" --log "${LOG}" --timeout "${TIMEOUT}" \
    --baud "${BAUD}"
RESULT=$?

if [[ "${RESULT}" -eq 3 ]]; then
    python "${ROOT_DIR}/scripts/decode_backtrace.py" "${ELF}" "${LOG}"
fi

exit "${RESULT}"
