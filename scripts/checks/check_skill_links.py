#!/usr/bin/env python3
"""Check that every shared skill has its link for Claude Code.

A skill lives once in .agents/skills/<name>/, where Codex and other agents look. Claude Code reads
.claude/skills/, so that folder holds one relative symlink per skill, .claude/skills/<name> pointing to
../../.agents/skills/<name> (docs/adr/0004-agent-setup-works-with-any-coding-agent.md).

It fails when:

- a skill folder has no link in .claude/skills/;
- a link is broken: its target is not a skill folder;
- a link points to another skill's folder, or is absolute (it would resolve only on the machine that made it);
- an entry in .claude/skills/ is a folder, not a link, so only Claude Code would find that skill.

A plain file directly in either folder, such as a README.md, is not a skill and is left alone.

To add the link for a new skill: ln -s ../../.agents/skills/<name> .claude/skills/<name>

It reads git's index, not the working tree: what it checks is what gets committed, whatever the checkout does
with symlinks, and a file git does not track is not looked at.

Usage: ./scripts/checks/check_skill_links.py.
Exit code: 0 when every link is right, 1 otherwise. Standard library only.
"""

import posixpath
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SKILLS = ".agents/skills"
LINKS = ".claude/skills"
# The target of a right link, without the skill's name: from .claude/skills/ up to the root, then down.
LINK_TARGET_PREFIX = "../../.agents/skills"
# The mode git gives a symlink in its index.
SYMLINK_MODE = "120000"


def index_entries():
    """Return {path: (mode, object id)} for every file git tracks."""
    out = subprocess.run(
        ["git", "ls-files", "-s", "-z"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout
    entries = {}
    for record in filter(None, out.split("\0")):
        meta, path = record.split("\t", 1)
        mode, object_id, _stage = meta.split()
        entries[path] = (mode, object_id)
    return entries


def subfolders(entries, folder):
    """Return the names of the folders directly inside folder, from the tracked paths below them."""
    prefix = folder + "/"
    return {
        path[len(prefix) :].split("/")[0]
        for path in entries
        if path.startswith(prefix) and "/" in path[len(prefix) :]
    }


def symlinks(entries, folder):
    """Return the names of the symlinks directly inside folder."""
    prefix = folder + "/"
    return {
        path[len(prefix) :]
        for path, (mode, _) in entries.items()
        if mode == SYMLINK_MODE and path.startswith(prefix) and "/" not in path[len(prefix) :]
    }


def link_target(object_id):
    """Return the target a tracked symlink stores: git keeps it as the blob's content."""
    return subprocess.run(
        ["git", "cat-file", "blob", object_id], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def problems(entries):
    """Return one line per problem found, in a stable order; an empty list when every link is right."""
    skills = subfolders(entries, SKILLS)
    links = symlinks(entries, LINKS) | subfolders(entries, LINKS)
    found = []
    for name in sorted(skills):
        if name not in links:
            fix = f"ln -s {LINK_TARGET_PREFIX}/{name} {LINKS}/{name}"
            found.append(f"{SKILLS}/{name}: no link in {LINKS}/; add it: {fix}")
    for name in sorted(links):
        link = f"{LINKS}/{name}"
        mode, object_id = entries.get(link, (None, None))
        if mode != SYMLINK_MODE:
            found.append(f"{link}: not a link; a skill goes in {SKILLS}/{name}")
            continue
        target = link_target(object_id)
        resolved = posixpath.normpath(posixpath.join(LINKS, target))
        if posixpath.isabs(target):
            found.append(f"{link}: absolute link {target}, use {LINK_TARGET_PREFIX}/{name}")
        elif posixpath.dirname(resolved) != SKILLS or posixpath.basename(resolved) not in skills:
            found.append(f"{link}: broken link to {target}")
        elif resolved != f"{SKILLS}/{name}":
            found.append(f"{link}: links to {resolved}, not to {SKILLS}/{name}")
    return found


def main():
    entries = index_entries()
    found = problems(entries)
    for problem in found:
        print(problem)
    if found:
        print(f"Skill link check FAILED: {len(found)} problem(s).")
        return 1
    print(f"Skill link check PASSED: {len(subfolders(entries, SKILLS))} skills.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
