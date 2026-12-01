#!/usr/bin/env python3
"""Release gate: refuse a release unless version.txt, CHANGELOG.md and the git tag on HEAD agree.

Usage:
    python3 scripts/check_release_version.py              # check the repository this script lives in
    python3 scripts/check_release_version.py --repo DIR   # check another checkout

Checks (see docs/release_process.md, "Versions and changelog"):
  1. version.txt holds one MAJOR.MINOR.PATCH[-PRERELEASE] version.
  2. CHANGELOG.md has an [Unreleased] section with no entries in it.
  3. The newest release entry in CHANGELOG.md is that version and is not marked [YANKED].
  4. The version is higher than every older entry, so a yanked version number is never reused.
  5. The tag v<version> points at HEAD.

Exits 0 when every check passes. Otherwise prints every failed check and exits 1.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

VERSION_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
HEADING_RE = re.compile(r"^## \[([^\]]+)\](.*)$")
LINK_DEFINITION_RE = re.compile(r"^\[[^\]]+\]:\s")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
YANKED_MARK = "[YANKED]"


def version_key(version):
    """Sort key following semver precedence: 1.0.0-rc.1 < 1.0.0 < 1.0.1. None if the version is invalid."""
    match = VERSION_RE.match(version)
    if not match:
        return None
    core = tuple(int(part) for part in match.group(1, 2, 3))
    prerelease = match.group(4)
    if prerelease is None:
        return core, (1,)
    identifiers = [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in prerelease.split(".")]
    return core, (0, identifiers)


def parse_changelog(text):
    """Return (unreleased_lines, entries). unreleased_lines is None when there is no [Unreleased] section.

    entries lists (version, rest_of_heading) for every release heading, newest first.
    """
    unreleased = None
    entries = []
    section = None
    for line in text.splitlines():
        heading = HEADING_RE.match(line)
        if heading:
            name, rest = heading.group(1).strip(), heading.group(2)
            if name.lower() == "unreleased":
                section = "unreleased"
                unreleased = []
            else:
                section = "release"
                entries.append((name, rest))
            continue
        if line.startswith("## "):
            section = None
        elif section == "unreleased":
            unreleased.append(line)
    return unreleased, entries


def unreleased_content(lines):
    """Lines that count as entries: anything but blanks, ### headings, comments and link definitions."""
    text = HTML_COMMENT_RE.sub("", "\n".join(lines))
    return [
        line
        for line in text.splitlines()
        if line.strip() and not line.startswith("### ") and not LINK_DEFINITION_RE.match(line)
    ]


def check(version_text, changelog_text, head_tags):
    """Return a list of failed checks, empty when the release may go ahead."""
    errors = []

    version_lines = [line.strip() for line in version_text.splitlines() if line.strip()]
    version = version_lines[0] if len(version_lines) == 1 else ""
    if version_key(version) is None:
        return [
            f"version.txt must hold one version like 1.2.3 or 1.2.3-rc.1, found {version_text.strip()!r}."
        ]

    unreleased, entries = parse_changelog(changelog_text)
    if unreleased is None:
        errors.append("CHANGELOG.md has no '## [Unreleased]' section.")
    elif unreleased_content(unreleased):
        errors.append(
            f"CHANGELOG.md: [Unreleased] is not empty. Move its entries under '## [{version}] - YYYY-MM-DD'."
        )

    if not entries:
        errors.append(
            f"CHANGELOG.md has no release entry. Add '## [{version}] - YYYY-MM-DD' below [Unreleased]."
        )
    else:
        newest, newest_rest = entries[0]
        if newest != version:
            errors.append(f"The newest CHANGELOG.md entry is [{newest}], but version.txt says {version}.")
        elif YANKED_MARK in newest_rest.upper():
            errors.append(
                f"[{version}] is marked {YANKED_MARK}. A yanked version is never released again; bump it."
            )
        for older, older_rest in entries[1:]:
            older_key = version_key(older)
            if older_key is None:
                errors.append(f"CHANGELOG.md entry [{older}] is not a valid version.")
            elif older_key >= version_key(version):
                yanked = " (yanked)" if YANKED_MARK in older_rest.upper() else ""
                errors.append(
                    f"Version {version} is not higher than the older entry [{older}]{yanked}. "
                    "Version numbers are never reused."
                )

    tag = f"v{version}"
    if tag not in head_tags:
        found = ", ".join(sorted(head_tags)) or "none"
        errors.append(
            f"Tag {tag} does not point at HEAD (tags on HEAD: {found}). "
            f"Tag the release commit: git tag -a {tag} -m 'Release {tag}'."
        )

    return errors


def head_tags(repo):
    result = subprocess.run(
        ["git", "-C", str(repo), "tag", "--points-at", "HEAD"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"git tag --points-at HEAD failed in {repo}: {result.stderr.strip()}")
    return set(result.stdout.split())


def read_file(path):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check that version.txt, CHANGELOG.md and the git tag agree."
    )
    parser.add_argument(
        "--repo", type=Path, default=Path(__file__).resolve().parent.parent, help="Repository root to check"
    )
    args = parser.parse_args(argv)

    version_text = read_file(args.repo / "version.txt")
    changelog_text = read_file(args.repo / "CHANGELOG.md")
    missing = [
        name
        for name, text in (("version.txt", version_text), ("CHANGELOG.md", changelog_text))
        if text is None
    ]
    if missing:
        errors = [f"{name} not found in {args.repo}." for name in missing]
    else:
        try:
            errors = check(version_text, changelog_text, head_tags(args.repo))
        except RuntimeError as error:
            errors = [str(error)]

    if errors:
        print("❌ Release check failed:", file=sys.stderr)
        for error in errors:
            print(f"   - {error}", file=sys.stderr)
        return 1

    print(f"✅ Release check passed: v{version_text.strip()} (version.txt, CHANGELOG.md and tag agree)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
