#!/bin/bash
# Lint every tracked shell and Python file: shellcheck for shell, ruff for Python (rules in ruff.toml).
#
# Usage:
#   ./scripts/checks/lint.sh
#
# CI runs this as the Lint check (.github/workflows/pr_checks.yml): shellcheck from Ubuntu, ruff 0.17.6.
# The pre-commit hook (.githooks/pre-commit) runs the same tools on the staged files only.
# Install locally: sudo apt install shellcheck; pipx install ruff==0.17.6
#
# Exit code: 0 when both pass, 1 on a finding, 2 when a tool is missing.

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"

if [[ $# -gt 0 ]]; then
    sed -n '2,11s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
    [[ "$1" == "-h" || "$1" == "--help" ]] && exit 0
    exit 2
fi

cd "${ROOT_DIR}" || exit 2

for tool in shellcheck ruff; do
    if ! command -v "${tool}" >/dev/null 2>&1; then
        echo "Error: ${tool} not found. Install: sudo apt install shellcheck; pipx install ruff==0.17.6" >&2
        exit 2
    fi
done

mapfile -t SH_FILES < <(git ls-files -- '*.sh' '.githooks/*')
mapfile -t PY_FILES < <(git ls-files -- '*.py' ':(exclude)managed_components/**')

FAILED=0

echo "=== shellcheck ($(shellcheck --version | sed -n 's/^version: //p')): ${#SH_FILES[@]} files"
if ! shellcheck "${SH_FILES[@]}"; then
    FAILED=1
fi

echo "=== $(ruff --version): ${#PY_FILES[@]} files"
if ! ruff check --no-cache "${PY_FILES[@]}"; then
    echo "Some findings fix themselves with: ruff check --fix <file>" >&2
    echo "A Python line over 110 characters does not: wrap it by hand." >&2
    FAILED=1
fi

if [[ "${FAILED}" -ne 0 ]]; then
    echo "Lint FAILED." >&2
    exit 1
fi
echo "Lint PASSED."
exit 0
