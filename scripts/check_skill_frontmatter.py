#!/usr/bin/env python3
"""Check that every shared skill's SKILL.md starts with frontmatter that parses as YAML.

A skill lives in .agents/skills/<name>/ (docs/adr/0004-agent-setup-works-with-any-coding-agent.md). Its
SKILL.md opens with a frontmatter block: a --- line, YAML with at least name and description, and a closing
--- line. A loader that reads the YAML strictly may skip a skill whose frontmatter does not parse, or drop its
other fields, while a lenient one still lists it; an unquoted ": " in a description is the usual cause.

It fails, naming the file and the problem, when a skill folder:

- has no SKILL.md, or a SKILL.md that is not UTF-8 text or starts with a byte order mark;
- has no frontmatter block, or one with no closing --- line;
- has frontmatter that PyYAML cannot parse, or that is not a mapping of keys to values;
- gives a key twice in one mapping, at any level, which PyYAML's safe_load accepts and resolves by keeping the
  last value; the check names the key and both lines;
- has no name or no description, or either is not a non-empty string;
- has a name that is not its folder's name.

A plain file directly in .agents/skills/, such as a README.md, is not a skill and is left alone. It reads the
working tree.

It parses with PyYAML, which ESP-IDF's Python environment always has (esptool needs it), so it runs there:
the dev container, or the dev image from the host (docs/standards/definition-of-done.md, "Where the Commands
Run"). A system Python may lack PyYAML, or have another version.

Usage: ./scripts/check_skill_frontmatter.py. Exit code: 0 when every frontmatter is right, 1 otherwise, 2 when
PyYAML cannot be imported.
"""

import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print("Error: PyYAML is missing. Run this check in ESP-IDF's Python environment: the dev container, or "
          "the dev image (docs/standards/definition-of-done.md, \"Where the Commands Run\").",
          file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent

SKILLS = ".agents/skills"
SKILL_FILE = "SKILL.md"
# The line that opens and closes the frontmatter block.
FENCE = "---"
BYTE_ORDER_MARK = "\ufeff"
REQUIRED_KEYS = ("name", "description")


def frontmatter_text(text):
    """Return (the frontmatter's YAML text, None), or (None, the problem) when there is no closed block."""
    if text.startswith(BYTE_ORDER_MARK):
        return None, "starts with a byte order mark; save it as UTF-8 without one"
    lines = text.split("\n")
    if lines[0].rstrip() != FENCE:
        return None, (f"no frontmatter; start the file with a {FENCE} line, then name and description, "
                      f"then a {FENCE} line")
    for end, line in enumerate(lines[1:], start=1):
        if line.rstrip() == FENCE:
            return "\n".join(lines[1:end]), None
    return None, f"frontmatter has no closing {FENCE} line"


def file_line(mark):
    """Return the line of SKILL.md a PyYAML mark is on. A mark counts from 0 within the frontmatter, which
    starts below the opening --- line."""
    return mark.line + 2


class RepeatedKeyError(yaml.YAMLError):
    """A key given twice in one mapping: what it is, and the lines of SKILL.md of its two appearances."""

    def __init__(self, key, first_line, second_line):
        super().__init__(f"repeated key {key}")
        self.key = key
        self.first_line = first_line
        self.second_line = second_line


class UniqueKeyLoader(yaml.SafeLoader):
    """PyYAML's safe loader, except that it refuses a key given twice while it builds a mapping.

    PyYAML has no switch for this: safe_load keeps the last value of a repeated key without a word.
    """

    def construct_mapping(self, node, deep=False):
        seen = {}
        for key_node, _ in node.value:
            try:
                key = self.construct_object(key_node, deep=True)
                hash(key)
            except (yaml.YAMLError, TypeError):
                # A key PyYAML cannot build or hash, such as a list or a "<<" merge key: the parent's
                # construction below builds the mapping as it always did, or refuses it in its own words.
                continue
            line = file_line(key_node.start_mark)
            if key in seen:
                shown = key_node.value if isinstance(key_node, yaml.ScalarNode) else key
                raise RepeatedKeyError(shown, seen[key], line)
            seen[key] = line
        return super().construct_mapping(node, deep=deep)


def load_frontmatter(yaml_text):
    """Return the mapping (or other value) the frontmatter's YAML holds; raise YAMLError if it is wrong."""
    loader = UniqueKeyLoader(yaml_text)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


def yaml_error_text(error):
    """Return PyYAML's problem and the line of SKILL.md it is on, or all of PyYAML's text without a line."""
    problem = getattr(error, "problem", None)
    mark = getattr(error, "problem_mark", None)
    if problem is None or mark is None:
        return " ".join(str(error).split())
    return f"{problem} (line {file_line(mark)})"


def skill_problems(text, folder):
    """Return the problems with the text of the SKILL.md in folder; an empty list when it is right."""
    yaml_text, problem = frontmatter_text(text)
    if problem:
        return [problem]
    try:
        fields = load_frontmatter(yaml_text)
    except RepeatedKeyError as error:
        return [f"frontmatter gives the key {error.key} twice, on lines {error.first_line} and "
                f"{error.second_line}"]
    except yaml.YAMLError as error:
        return [f"frontmatter is not valid YAML: {yaml_error_text(error)}"]
    if not isinstance(fields, dict):
        return ["frontmatter is not a mapping of keys to values"]
    found = []
    for key in REQUIRED_KEYS:
        if key not in fields:
            found.append(f"no {key} in the frontmatter")
        elif not isinstance(fields[key], str) or not fields[key].strip():
            found.append(f"{key} is not text: give it a non-empty string")
    name = fields.get("name")
    if isinstance(name, str) and name.strip() and name != folder:
        found.append(f"name {name} is not the folder's name, {folder}")
    return found


def skill_folders(root):
    """Return the folders directly inside the shared skills folder, by name; none when it is missing."""
    skills = root / SKILLS
    if not skills.is_dir():
        return []
    return sorted((path for path in skills.iterdir() if path.is_dir()), key=lambda path: path.name)


def problems(root, folders):
    """Return one line per problem found, in a stable order; an empty list when every frontmatter is right."""
    found = []
    for folder in folders:
        skill_file = folder / SKILL_FILE
        skill_path = skill_file.relative_to(root).as_posix()
        if not skill_file.is_file():
            found.append(f"{folder.relative_to(root).as_posix()}: no {SKILL_FILE}")
            continue
        try:
            text = skill_file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            found.append(f"{skill_path}: not UTF-8 text")
            continue
        found += [f"{skill_path}: {problem}" for problem in skill_problems(text, folder.name)]
    return found


def main():
    folders = skill_folders(ROOT)
    found = problems(ROOT, folders)
    for problem in found:
        print(problem)
    if found:
        print(f"Skill frontmatter check FAILED: {len(found)} problem(s).")
        return 1
    print(f"Skill frontmatter check PASSED: {len(folders)} skills.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
