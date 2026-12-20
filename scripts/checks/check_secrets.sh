#!/bin/bash
# Scan changes for keys, tokens and certificates with gitleaks, before they reach the repo.
#
# Usage:
#   ./scripts/checks/check_secrets.sh --staged    # the staged changes: what the next commit adds
#   ./scripts/checks/check_secrets.sh <base>      # the commits from <base> to HEAD: what a pull request adds
#
# A base of forty zeros, GitHub's for a push that creates the branch, scans every commit of HEAD.
# gitleaks: GITLEAKS names it, else gitleaks on PATH. CI pins 8.30.1 (README.md, "Host Tools", "gitleaks").
# A finding names the file and the line, with the secret itself redacted.
#
# Exit code: 0 when nothing is found, 1 on a finding, 2 on a usage error or a missing or failing gitleaks.

set -o pipefail

if [[ $# -ne 1 || -z "$1" || "$1" == -h || "$1" == --help ]]; then
    sed -n '2,13s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
    [[ "$1" == "-h" || "$1" == "--help" ]] && exit 0
    exit 2
fi

GITLEAKS="${GITLEAKS:-gitleaks}"
if ! command -v "${GITLEAKS}" >/dev/null 2>&1; then
    echo "Error: gitleaks not found (${GITLEAKS}). Install gitleaks 8.30.1: README.md, \"Host Tools\"." >&2
    exit 2
fi

ROOT_DIR="$(git rev-parse --show-toplevel)" || exit 2
cd "${ROOT_DIR}" || exit 2

FIX="Remove it from the branch's commits, then revoke it: a pushed key is public."
if [[ "$1" == "--staged" ]]; then
    SCOPE=(--staged)
    WHAT="the staged changes"
    FIX="Unstage it (git restore --staged <file>) and keep it out of the repo."
elif [[ "$1" =~ ^0{40}$ ]]; then
    # GitHub's base for a push that creates the branch: there is no base, so every commit of HEAD.
    SCOPE=(--log-opts=HEAD)
    WHAT="every commit of HEAD (no base)"
else
    BASE="$1"
    # gitleaks passes a range git cannot read, having scanned nothing, so the base is checked first.
    if ! git rev-parse --quiet --verify "${BASE}^{commit}" >/dev/null; then
        echo "Error: the base ${BASE} is not a commit in this clone. Fetch it, or fetch the full history." >&2
        exit 2
    fi
    SCOPE=(--log-opts="${BASE}..HEAD")
    WHAT="the commits from ${BASE} to HEAD"
fi

# A finding exits with LEAKS_FOUND; gitleaks's own errors exit 1.
LEAKS_FOUND=10
"${GITLEAKS}" git "${SCOPE[@]}" --exit-code "${LEAKS_FOUND}" --redact --verbose --no-banner --no-color \
    --log-level warn .
STATUS=$?
if [[ "${STATUS}" -eq "${LEAKS_FOUND}" ]]; then
    echo "Secrets check FAILED: a key or token in ${WHAT} (file and line above, the secret redacted)." >&2
    echo "${FIX} Not a secret: put a gitleaks:allow comment on its line, or its Fingerprint line in a" \
        ".gitleaksignore file at the repo root." >&2
    exit 1
elif [[ "${STATUS}" -ne 0 ]]; then
    echo "Error: gitleaks failed (exit ${STATUS}, message above), so nothing was scanned." >&2
    exit 2
fi
echo "Secrets check PASSED: ${WHAT}."
exit 0
