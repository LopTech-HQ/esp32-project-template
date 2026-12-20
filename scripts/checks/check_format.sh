#!/bin/bash
# Check that every tracked C, C++ and Python file is formatted, or rewrite the files that are not: C and C++
# with clang-format and .clang-format, Python with ruff format and ruff.toml.
#
# Usage:
#   ./scripts/checks/check_format.sh [--fix]
#
#   --fix   Rewrite the files in place instead of reporting them.
#
# Environment:
#   CLANG_FORMAT   clang-format binary to use. Default: clang-format on PATH.
#   RUFF           ruff binary to use. Default: ruff on PATH.
#
# A tool is needed only when the tree has files for it: a tree without Python files needs no ruff.
#
# CI pins clang-format 18.1.3 and ruff 0.17.6 (.github/workflows/pr_checks.yml, Format job). Other versions
# format a few constructs differently, so install the same versions when this check and your editor disagree:
#   pipx install clang-format==18.1.3
#   pipx install ruff==0.17.6
#
# Exit code: 0 when every file is formatted (or was rewritten with --fix), 1 when a file is not, 2 on a usage
# or setup error.

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CLANG_FORMAT="${CLANG_FORMAT:-clang-format}"
RUFF="${RUFF:-ruff}"
FIX=false

usage() {
    sed -n '2,22s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
}

while [[ $# -gt 0 ]]; do
    case $1 in
        --fix)      FIX=true; shift ;;
        -h|--help)  usage; exit 0 ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

cd "${ROOT_DIR}" || exit 2

# Tracked files only: build folders and managed_components are never checked.
mapfile -t C_FILES < <(git ls-files -- '*.c' '*.cpp' '*.h' '*.hpp' ':(exclude)managed_components/**')
mapfile -t PY_FILES < <(git ls-files -- '*.py' ':(exclude)managed_components/**')
if [[ ${#C_FILES[@]} -eq 0 && ${#PY_FILES[@]} -eq 0 ]]; then
    echo "Error: no tracked C, C++ or Python files found in ${ROOT_DIR}" >&2
    exit 2
fi

if [[ ${#C_FILES[@]} -gt 0 ]] && ! command -v "${CLANG_FORMAT}" >/dev/null 2>&1; then
    echo "Error: ${CLANG_FORMAT} not found. Install the CI version: pipx install clang-format==18.1.3" >&2
    exit 2
fi
if [[ ${#PY_FILES[@]} -gt 0 ]] && ! command -v "${RUFF}" >/dev/null 2>&1; then
    echo "Error: ${RUFF} not found. Install the CI version: pipx install ruff==0.17.6" >&2
    exit 2
fi

FAILED=0

if [[ ${#C_FILES[@]} -gt 0 ]]; then
    "${CLANG_FORMAT}" --version
    if [[ "${FIX}" == true ]]; then
        "${CLANG_FORMAT}" -i "${C_FILES[@]}" || FAILED=1
        echo "Formatted ${#C_FILES[@]} C and C++ files."
    elif "${CLANG_FORMAT}" --dry-run --Werror "${C_FILES[@]}"; then
        echo "C and C++ format check PASSED: ${#C_FILES[@]} files."
    else
        FAILED=1
    fi
fi

if [[ ${#PY_FILES[@]} -gt 0 ]]; then
    "${RUFF}" --version
    if [[ "${FIX}" == true ]]; then
        "${RUFF}" format --no-cache "${PY_FILES[@]}" || FAILED=1
        echo "Formatted ${#PY_FILES[@]} Python files."
    elif "${RUFF}" format --check --no-cache "${PY_FILES[@]}"; then
        echo "Python format check PASSED: ${#PY_FILES[@]} files."
    else
        FAILED=1
    fi
fi

if [[ "${FAILED}" -ne 0 ]]; then
    if [[ "${FIX}" == true ]]; then
        exit 1
    fi
    echo "Format check FAILED. Rewrite the files with: ./scripts/checks/check_format.sh --fix" >&2
    exit 1
fi

if [[ "${FIX}" == true ]]; then
    exit 0
fi
echo "Format check PASSED: $((${#C_FILES[@]} + ${#PY_FILES[@]})) files."
exit 0
