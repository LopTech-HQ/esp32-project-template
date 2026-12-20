#!/usr/bin/env python3
"""Check the agent docs: the paths and slash commands they reference exist, and they name the same skills.

Agent docs: AGENTS.md, CLAUDE.md, the skill files (.agents/skills/**/*.md), docs/standards/*.md,
docs/agents/*.md, docs/agent-usage-guide.md, and the README for its paths (below). In each, every inline code
span and markdown link target is read:

- A repo path (starts with a top-level folder of the repo, such as scripts/ or docs/) must exist, as a tracked
  file or folder, or be git-ignored (a generated path such as build/sdkconfig).
- A slash command (`/name`) must have a skill, .agents/skills/<name>/SKILL.md, unless it comes from a
  plugin (EXTERNAL_COMMANDS). A file in .claude/commands/ does not count: only Claude Code reads it. A plugin
  skill named in full (`/plugin:name`) must be in EXTERNAL_COMMANDS as written.

The README is read for repo paths and, below, for skill names. Only a relative path is a repo path there: one
that starts with / is a host path (/dev/ttyUSB0, /run/udev) and is not checked. Its slash commands are not
checked either, because it names Claude Code's own commands (/reload-plugins) that are no skills of the repo,
and it holds no import lines.

A Claude Code import line (`@AGENTS.md` alone on a line, as in CLAUDE.md) must name a tracked file, relative
to the doc's folder: a dead import would drop every rule in it without a word.

The README, AGENTS.md and docs/agent-usage-guide.md (SKILL_DOCS) must name the same skills, the repo's own
and the plugin's. The README's and AGENTS.md's skill tables (headed | Skill | Purpose |) must match row for
row and word for word, header and order included; padding does not count. Only known skills count as named, so
a host path such as /dev in the README is not read as one. This part runs when the repo has the README or the
usage guide.

Skipped: placeholders and patterns (<name>, *, {}, $VAR, ...), the example module `foo`, and paths outside the
repo. Usage: ./scripts/checks/check_agent_docs.py. Exit code: 0 when every reference resolves and the
skill docs agree, 1 otherwise.
Standard library only.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DOC_GLOBS = [
    "README.md",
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

# The docs that name the skills: the README and AGENTS.md each hold a skill table, and the usage guide names
# the skills in its flows. All three name the same skills, and the two tables match row for row.
README = "README.md"
AGENTS = "AGENTS.md"
USAGE_GUIDE = "docs/agent-usage-guide.md"
SKILL_DOCS = (README, AGENTS, USAGE_GUIDE)

# Characters that mark a placeholder or a pattern, never a literal path.
PLACEHOLDER = re.compile(r"[<>*{}$\[\]|]|\.\.\.")
# Path segments the docs use for example modules (foo/, foo_if.hpp, sensor_manager/, watchdog_manager/).
EXAMPLE_SEGMENT = re.compile(r"^(foo|sensor_manager|watchdog_manager)([_.].*)?$")
# Example slash command names in prose.
EXAMPLE_COMMANDS = {"command-name"}
# Files a skill or a rule creates in a generated project, so they do not exist in the template itself.
CREATED_PATHS = {
    ".github/CODEOWNERS",  # /new-project, with scripts/setup/project_identity.py
    "components/app_core/idf_component.yml",  # build-system.md: add one when production code needs a library
    "main/Kconfig.projbuild",  # build-system.md: add one when the composition root needs an option
}

# A slash command, /name, or a plugin skill named in full, /plugin:name.
COMMAND = re.compile(r"/((?:[a-z][a-z0-9-]*:)?[a-z][a-z0-9-]*)")
# A markdown table row, and the rule line under a table's header row (|---|---|).
TABLE_ROW = re.compile(r"^\s*\|(.*)\|\s*$")
TABLE_RULE = re.compile(r"^[\s|:-]+$")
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


def is_readme(doc):
    """True for the repo's README, which is read for repo paths and skill names only."""
    return doc == ROOT / README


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
    """Return an error message, or None when the reference resolves or is not a checkable reference.

    The README's slash commands are not checked (see the module docstring)."""
    if PLACEHOLDER.search(ref):
        return None
    word = ref.split()[0]

    command = COMMAND.fullmatch(word)
    if command:
        if is_readme(doc):
            return None
        name = command.group(1)
        if name in EXAMPLE_COMMANDS or known_skill(name, files):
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


def known_skill(name, files):
    """True for a repo skill (.agents/skills/<name>/SKILL.md) or a plugin skill (EXTERNAL_COMMANDS)."""
    return name in EXTERNAL_COMMANDS or f".agents/skills/{name}/SKILL.md" in files


def named_skills(text, files):
    """Return {skill: first line number} for the skills the doc's code spans name, outside fenced blocks.

    Only known skills count, so a host path such as /dev in the README is not read as one."""
    names = {}
    for number, ref, is_link in references(text):
        command = None if is_link else COMMAND.fullmatch(ref.split()[0])
        if command and known_skill(command.group(1), files):
            names.setdefault(command.group(1), number)
    return names


def table_cells(line):
    """Return a table row's cells, whitespace collapsed in each, or None for a line that is no table row."""
    match = TABLE_ROW.match(line)
    if not match:
        return None
    return [" ".join(cell.split()) for cell in match.group(1).split("|")]


def skill_table(text):
    """Return the doc's skill table (the one headed | Skill | ...) as (header, rows), or None.

    The header and each row are (line number, cells)."""
    header, rows = None, []
    for number, line in unfenced_lines(text):
        cells = table_cells(line)
        if header is None:
            if cells and cells[0] == "Skill":
                header = (number, cells)
        elif cells is None:
            break
        elif not TABLE_RULE.match(line):
            rows.append((number, cells))
    return None if header is None else (header, rows)


def check_skill_names(files):
    """Return the errors where the README, AGENTS.md and the usage guide disagree on the skills they name.

    Runs when the repo has the README or the usage guide."""
    texts = {doc: (ROOT / doc).read_text(encoding="utf-8") for doc in SKILL_DOCS if (ROOT / doc).is_file()}
    if README not in texts and USAGE_GUIDE not in texts:
        return []
    errors = [
        f"{doc}: not in the repo, but it is one of the docs that name the skills"
        for doc in SKILL_DOCS
        if doc not in texts
    ]
    names = {doc: named_skills(text, files) for doc, text in texts.items()}
    every_skill = set().union(*names.values())
    for doc in names:
        for skill in sorted(every_skill - names[doc].keys()):
            namers = [f"{other}:{names[other][skill]}" for other in names if skill in names[other]]
            verb = "names" if len(namers) == 1 else "name"
            errors.append(f"{doc}: skill /{skill}: not named here, but {', '.join(namers)} {verb} it")
    tables = {}
    for doc in (README, AGENTS):
        if doc in texts:
            tables[doc] = skill_table(texts[doc])
            if tables[doc] is None:
                errors.append(f"{doc}: no skill table (a table headed | Skill | Purpose |)")
    if tables.get(README) and tables.get(AGENTS):
        errors.extend(compare_skill_tables(tables))
    return errors


def rows_by_skill(doc, rows):
    """Return ({skill: (line number, cells)}, errors) for a skill table's rows.

    A second row for the same skill is an error."""
    by_skill, errors = {}, []
    for number, cells in rows:
        skill = cells[0].strip("`")
        if skill in by_skill:
            errors.append(
                f"{doc}:{number}: skill table row {skill}: a second row for this skill "
                f"(the first is on line {by_skill[skill][0]})"
            )
        else:
            by_skill[skill] = (number, cells)
    return by_skill, errors


def compare_skill_tables(tables):
    """Return the errors where the README's and AGENTS.md's skill tables, {doc: (header, rows)}, differ."""
    errors = []
    (number, cells), (other_number, other_cells) = tables[README][0], tables[AGENTS][0]
    if cells != other_cells:
        errors.append(
            f'{README}:{number}: skill table header "{" | ".join(cells)}" differs from '
            f'{AGENTS}:{other_number}: "{" | ".join(other_cells)}"'
        )
    by_skill = {}
    for doc in (README, AGENTS):
        by_skill[doc], duplicates = rows_by_skill(doc, tables[doc][1])
        errors.extend(duplicates)
    for doc, other in ((README, AGENTS), (AGENTS, README)):
        for skill, (other_number, _) in by_skill[other].items():
            if skill not in by_skill[doc]:
                errors.append(f"{doc}: skill table has no row {skill}, but {other}:{other_number} has one")
    for skill, (number, cells) in by_skill[README].items():
        if skill not in by_skill[AGENTS]:
            continue
        other_number, other_cells = by_skill[AGENTS][skill]
        if cells != other_cells:
            # Show the purpose alone, or the whole row when the skill cell is what differs.
            start = 1 if cells[0] == other_cells[0] else 0
            errors.append(
                f'{README}:{number}: skill table row {skill}: "{" | ".join(cells[start:])}" '
                f'differs from {AGENTS}:{other_number}: "{" | ".join(other_cells[start:])}"'
            )
    # The order of the rows both tables hold; the first place they part is reported.
    order = [skill for skill in by_skill[README] if skill in by_skill[AGENTS]]
    other_order = [skill for skill in by_skill[AGENTS] if skill in by_skill[README]]
    for position, (skill, other_skill) in enumerate(zip(order, other_order), start=1):
        if skill != other_skill:
            number, other_number = by_skill[README][skill][0], by_skill[AGENTS][other_skill][0]
            errors.append(
                f"{README}:{number}: skill table row {position} is {skill}, "
                f"but {AGENTS}:{other_number} has {other_skill} there"
            )
            break
    return errors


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
        if not is_readme(doc):
            for number, path in imports(text):
                problem = check_import(path, doc, files)
                if problem:
                    errors.append(f"{rel}:{number}: {problem}")
    errors.extend(check_skill_names(files))
    for error in errors:
        print(error)
    if errors:
        print(f"Agent doc check FAILED: {len(errors)} problem(s).")
        return 1
    print(f"Agent doc check PASSED: {len(docs)} docs.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
