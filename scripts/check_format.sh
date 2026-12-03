#!/bin/bash
# Check that every tracked C and C++ file matches .clang-format, or rewrite the files that do not.
#
# Usage:
#   ./scripts/check_format.sh [--fix]
#
#   --fix   Rewrite the files in place instead of reporting them.
#
# Environment:
#   CLANG_FORMAT   clang-format binary to use. Default: clang-format on PATH.
#
# CI pins clang-format 18.1.3 (.github/workflows/pr_checks.yml, Format job). Other major versions format a few
# constructs differently, so install the same version when this check and your editor disagree:
#   pipx install clang-format==18.1.3
#
# Exit code: 0 when every file is formatted (or was rewritten with --fix), 1 when a file is not, 2 on a usage
# or setup error.

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
CLANG_FORMAT="${CLANG_FORMAT:-clang-format}"
FIX=false

usage() {
    sed -n '2,18s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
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

if ! command -v "${CLANG_FORMAT}" >/dev/null 2>&1; then
    echo "Error: ${CLANG_FORMAT} not found. Install the CI version: pipx install clang-format==18.1.3" >&2
    exit 2
fi

cd "${ROOT_DIR}" || exit 2

# Tracked files only: build folders and managed_components are never checked.
mapfile -t FILES < <(git ls-files -- '*.c' '*.cpp' '*.h' '*.hpp' ':(exclude)managed_components/**')
if [[ ${#FILES[@]} -eq 0 ]]; then
    echo "Error: no tracked C or C++ files found in ${ROOT_DIR}" >&2
    exit 2
fi

"${CLANG_FORMAT}" --version

if [[ "${FIX}" == true ]]; then
    "${CLANG_FORMAT}" -i "${FILES[@]}" || exit 1
    echo "Formatted ${#FILES[@]} files."
    exit 0
fi

if "${CLANG_FORMAT}" --dry-run --Werror "${FILES[@]}"; then
    echo "Format check PASSED: ${#FILES[@]} files."
    exit 0
fi

echo "Format check FAILED. Rewrite the files with: ./scripts/check_format.sh --fix" >&2
exit 1
