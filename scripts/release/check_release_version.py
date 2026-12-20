#!/usr/bin/env python3
"""Release check: refuse a release unless version.txt, CHANGELOG.md and the git tag on HEAD agree.

Usage:
    python3 scripts/release/check_release_version.py              # check the repository this script lives in
    python3 scripts/release/check_release_version.py --repo DIR   # check another checkout

Checks (see docs/release_process.md, "Versions and changelog"):
  1. No tracked file has uncommitted changes, so the build is the tagged commit. version.txt and CHANGELOG.md
     are read from that commit.
  2. version.txt holds one MAJOR.MINOR.PATCH[-PRERELEASE] version of at most 31 characters (the length the
     image's app description keeps).
  3. CHANGELOG.md has an [Unreleased] section with nothing in it but the Keep a Changelog category headings.
  4. The newest release entry in CHANGELOG.md is that version and is not marked [YANKED].
  5. The version is higher than every older entry, so a yanked version number is never reused.
  6. The tag v<version> points at HEAD.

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
MAX_VERSION_LENGTH = 31  # esp_app_desc_t.version is char[32]; ESP-IDF cuts longer versions
HEADING_RE = re.compile(r"^## \[([^\]]+)\](.*)$")
CATEGORY_HEADING_RE = re.compile(r"^### (Added|Changed|Deprecated|Removed|Fixed|Security)\s*$")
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
    """Return (unreleased_lines, entries).

    unreleased_lines holds every line under every [Unreleased] heading up to the next '## [' heading, or is
    None when there is no such heading. entries lists (version, rest_of_heading) for every release heading,
    newest first.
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
                unreleased = unreleased if unreleased is not None else []
            else:
                section = "release"
                entries.append((name, rest))
        elif section == "unreleased":
            unreleased.append(line)
    return unreleased, entries


def unreleased_content(lines):
    """Lines that count as entries: anything but blanks, category headings, comments and link definitions."""
    text = HTML_COMMENT_RE.sub("", "\n".join(lines))
    return [
        line
        for line in text.splitlines()
        if line.strip() and not CATEGORY_HEADING_RE.match(line) and not LINK_DEFINITION_RE.match(line)
    ]


def check(version_text, changelog_text, head_tags):
    """Return a list of failed checks on the file contents and tags, empty when they agree."""
    errors = []

    version_lines = [line.strip() for line in version_text.splitlines() if line.strip()]
    version = version_lines[0] if len(version_lines) == 1 else ""
    if version_key(version) is None:
        return [
            f"version.txt must hold one version like 1.2.3 or 1.2.3-rc.1, found {version_text.strip()!r}."
        ]
    if len(version) > MAX_VERSION_LENGTH:
        errors.append(
            f"Version {version} is longer than {MAX_VERSION_LENGTH} characters; the image would keep only "
            f"{version[:MAX_VERSION_LENGTH]!r}."
        )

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


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)


def head_tags(repo):
    result = git(repo, "tag", "--points-at", "HEAD")
    if result.returncode != 0:
        raise RuntimeError(f"git tag --points-at HEAD failed in {repo}: {result.stderr.strip()}")
    return set(result.stdout.split())


def uncommitted_changes(repo):
    result = git(repo, "status", "--porcelain", "--untracked-files=no")
    if result.returncode != 0:
        raise RuntimeError(f"git status failed in {repo}: {result.stderr.strip()}")
    return [line[3:] for line in result.stdout.splitlines()]


def read_at_head(repo, name):
    """The file's content in the commit at HEAD, or None when it is not committed there."""
    result = git(repo, "show", f"HEAD:{name}")
    return result.stdout if result.returncode == 0 else None


def run_checks(repo):
    """Return (version_text, errors) for the repository at repo."""
    try:
        tags = head_tags(repo)
        changed = uncommitted_changes(repo)
    except RuntimeError as error:
        return None, [str(error)]

    errors = []
    if changed:
        errors.append(
            f"Uncommitted changes to tracked files: {', '.join(changed)}. A release is built from the tagged "
            "commit only; commit or stash them."
        )

    version_text = read_at_head(repo, "version.txt")
    changelog_text = read_at_head(repo, "CHANGELOG.md")
    missing = [
        name
        for name, text in (("version.txt", version_text), ("CHANGELOG.md", changelog_text))
        if text is None
    ]
    if missing:
        errors.extend(f"{name} is not committed at HEAD." for name in missing)
    else:
        errors.extend(check(version_text, changelog_text, tags))
    return version_text, errors


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check that version.txt, CHANGELOG.md and the git tag agree."
    )
    parser.add_argument(
        "--repo", type=Path, default=Path(__file__).resolve().parents[2], help="Repository root to check"
    )
    args = parser.parse_args(argv)

    version_text, errors = run_checks(args.repo)
    if errors:
        print("Release check failed:", file=sys.stderr)
        for error in errors:
            print(f"   - {error}", file=sys.stderr)
        return 1

    print(f"Release check passed: v{version_text.strip()} (version.txt, CHANGELOG.md and tag agree)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
