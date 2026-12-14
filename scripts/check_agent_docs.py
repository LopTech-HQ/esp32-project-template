#!/usr/bin/env python3
"""Check that the paths and slash commands the agent docs reference exist.

Agent docs: AGENTS.md, CLAUDE.md, the skill files (.agents/skills/**/*.md), docs/standards/*.md,
docs/agents/*.md, docs/agent-usage-guide.md. In each, every inline code span and markdown link target is read:

- A repo path (starts with a top-level folder of the repo, such as scripts/ or docs/) must exist, as a tracked
  file or folder, or be git-ignored (a generated path such as build/sdkconfig).
- A slash command (`/name`) must have a skill, .agents/skills/<name>/SKILL.md, unless it comes from a
  plugin (EXTERNAL_COMMANDS). A file in .claude/commands/ does not count: only Claude Code reads it. A plugin
  skill named in full (`/plugin:name`) must be in EXTERNAL_COMMANDS as written.

A Claude Code import line (`@AGENTS.md` alone on a line, as in CLAUDE.md) must name a tracked file, relative
to the doc's folder: a dead import would drop every rule in it without a word.

Skipped: placeholders and patterns (<name>, *, {}, $VAR, ...), the example module `foo`, and paths outside the
repo. Usage: ./scripts/check_agent_docs.py. Exit code: 0 when every reference resolves, 1 otherwise.
Standard library only.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DOC_GLOBS = [
    "AGENTS.md",
    "CLAUDE.md",
    ".agents/skills/**/*.md",
    "docs/standards/*.md",
    "docs/agents/*.md",
    "docs/agent-usage-guide.md",
]

# Slash commands that come from plugins, not from this repo's skills, as the docs write them. A skill whose
# short name another installed skill also has is written in full, /<plugin>:<skill>: Claude Code ships its
# own /code-review, so the docs name the plugin's /mattpocock-skills:code-review.
EXTERNAL_COMMANDS = {
    "diagnosing-bugs",
    "domain-modeling",
    "grill-with-docs",
    "implement",
    "implement-spec",
    "improve-codebase-architecture",
    "mattpocock-skills:code-review",
    "tdd",
    "to-spec",
    "to-tickets",
    "triage",
    "wayfinder",
}

# Characters that mark a placeholder or a pattern, never a literal path.
PLACEHOLDER = re.compile(r"[<>*{}$\[\]|]|\.\.\.")
# Path segments the docs use for example modules (foo/, foo_if.hpp, sensor_manager/, watchdog_manager/).
EXAMPLE_SEGMENT = re.compile(r"^(foo|sensor_manager|watchdog_manager)([_.].*)?$")
# Example slash command names in prose.
EXAMPLE_COMMANDS = {"command-name"}
# Files a skill or a rule creates in a generated project, so they do not exist in the template itself.
CREATED_PATHS = {
    ".github/CODEOWNERS",  # /new-project, with scripts/project_identity.py
    "components/app_core/idf_component.yml",  # build-system.md: add one when production code needs a library
    "main/Kconfig.projbuild",  # build-system.md: add one when the composition root needs an option
}

CODE_SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
LINK = re.compile(r"\]\(([^)\s]+)\)")
FENCE = re.compile(r"^\s*(```|~~~)")
# A Claude Code import: a line that is only @<path>, such as CLAUDE.md's @AGENTS.md.
IMPORT = re.compile(r"^@(\S+)$")


def tracked_paths():
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    files = set(out)
    dirs = set()
    for f in files:
        parts = f.split("/")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))
    return files, dirs


def is_ignored(path):
    return subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0


def doc_files():
    seen = []
    for pattern in DOC_GLOBS:
        for p in sorted(ROOT.glob(pattern)):
            if p.is_file() and p not in seen:
                seen.append(p)
    return seen


def unfenced_lines(text):
    """Yield (line number, line) for the lines outside fenced code blocks."""
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            yield number, line


def repo_path(doc, path):
    """Return path, relative to the doc's folder, as a repo path, or None when it points outside the repo."""
    resolved = (doc.parent / path).resolve()
    if not resolved.is_relative_to(ROOT):
        return None
    return str(resolved.relative_to(ROOT))


def references(text):
    """Yield (line number, reference, is_link) for code spans and link targets outside fenced blocks."""
    for number, line in unfenced_lines(text):
        for match in CODE_SPAN.finditer(line):
            yield number, match.group(1).strip(), False
        for match in LINK.finditer(line):
            target = match.group(1).split("#")[0]
            if target and not re.match(r"^[a-z]+:", target):
                yield number, target, True


def imports(text):
    """Yield (line number, path) for Claude Code import lines outside fenced blocks."""
    for number, line in unfenced_lines(text):
        match = IMPORT.match(line.strip())
        if match:
            yield number, match.group(1)


def check_import(path, doc, files):
    """Return an error message, or None when the imported file is tracked or outside the repo (@~/...)."""
    if path.startswith("~"):
        return None
    rel = repo_path(doc, path)
    if rel is None or rel in files:
        return None
    return f"import @{path}: not in the repo"


def check_reference(ref, is_link, doc, files, dirs, top_level):
    """Return an error message, or None when the reference resolves or is not a checkable reference."""
    if PLACEHOLDER.search(ref):
        return None
    word = ref.split()[0]

    command = re.fullmatch(r"/((?:[a-z][a-z0-9-]*:)?[a-z][a-z0-9-]*)", word)
    if command:
        name = command.group(1)
        if name in EXTERNAL_COMMANDS | EXAMPLE_COMMANDS or f".agents/skills/{name}/SKILL.md" in files:
            return None
        if ":" in name:
            return f"slash command /{name}: not a known plugin skill (EXTERNAL_COMMANDS)"
        return f"slash command /{name}: no skill .agents/skills/{name}/"

    path = word.strip("\"'").rstrip(".,:;)")
    if path.startswith("./"):
        path = path[2:]
    elif is_link:
        # A markdown link is relative to the doc's own folder.
        path = repo_path(doc, path)
        if path is None:
            return None
    path = path.rstrip("/")
    if "/" not in path or path.split("/")[0] not in top_level:
        return None
    if any(EXAMPLE_SEGMENT.match(part) for part in path.split("/")):
        return None
    if path in CREATED_PATHS or path in files or path in dirs or is_ignored(path):
        return None
    return f"path {path}: not in the repo"


def main():
    files, dirs = tracked_paths()
    top_level = {d for d in dirs if "/" not in d}
    errors = []
    docs = doc_files()
    for doc in docs:
        rel = doc.relative_to(ROOT)
        text = doc.read_text(encoding="utf-8")
        for number, ref, is_link in references(text):
            problem = check_reference(ref, is_link, doc, files, dirs, top_level)
            if problem:
                errors.append(f"{rel}:{number}: {problem}")
        for number, path in imports(text):
            problem = check_import(path, doc, files)
            if problem:
                errors.append(f"{rel}:{number}: {problem}")
    for error in errors:
        print(error)
    if errors:
        print(f"Agent doc check FAILED: {len(errors)} dead reference(s) in {len(docs)} docs.")
        return 1
    print(f"Agent doc check PASSED: {len(docs)} docs.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
