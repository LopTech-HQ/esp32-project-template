#!/usr/bin/env python3
"""Check that every shared skill's SKILL.md starts with frontmatter that parses as YAML.

A skill lives in .agents/skills/<name>/ (docs/adr/0004-agent-setup-works-with-any-coding-agent.md). Its
SKILL.md opens with a frontmatter block: a --- line, YAML with at least name and description, and a closing
--- line. A loader that reads the YAML strictly may skip a skill whose frontmatter does not parse, or drop its
other fields, while a lenient one still lists it; an unquoted ": " in a description is the usual cause.

It fails, naming the file and the problem, when a skill folder:

- has no SKILL.md, or a SKILL.md that is not UTF-8 text or starts with a byte order mark;
- has no frontmatter block, or one with no closing --- line;
- has frontmatter that PyYAML cannot parse, or that is not a mapping of keys to values; a tag whose value
  PyYAML cannot convert, such as `name: !!int abc`, is one that it cannot parse, and names its line;
- gives a key twice or more in one mapping, at any level, which PyYAML's safe_load accepts and resolves by
  keeping the last value; the check names the key and every line it is on, for each key repeated;
- has no name or no description, or either is not a non-empty string;
- has a name that is not its folder's name.

A plain file directly in .agents/skills/, such as a README.md, is not a skill and is left alone. It reads the
working tree.

It parses with PyYAML, which ESP-IDF's Python environment always has (esptool needs it), so it runs there:
the dev container, or the dev image from the host (docs/standards/definition-of-done.md, "Where the Commands
Run"). A system Python may lack PyYAML, or have another version.

Usage: ./scripts/checks/check_skill_frontmatter.py. Exit code: 0 when every frontmatter is right, 1 otherwise,
2 when PyYAML cannot be imported.
"""

import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print(
        "Error: PyYAML is missing. Run this check in ESP-IDF's Python environment: the dev container, or "
        'the dev image (docs/standards/definition-of-done.md, "Where the Commands Run").',
        file=sys.stderr,
    )
    sys.exit(2)

ROOT = Path(__file__).resolve().parents[2]

SKILLS = ".agents/skills"
SKILL_FILE = "SKILL.md"
# The line that opens and closes the frontmatter block.
FENCE = "---"
BYTE_ORDER_MARK = "\ufeff"
# The line of SKILL.md where the YAML starts, below the opening fence; PyYAML's marks count from 0 within it.
FIRST_FRONTMATTER_LINE = 2
YAML_TAG_PREFIX = "tag:yaml.org,2002:"
MAP_TAG = YAML_TAG_PREFIX + "map"
MERGE_TAG = YAML_TAG_PREFIX + "merge"
REQUIRED_KEYS = ("name", "description")


def frontmatter_text(text):
    """Return (the frontmatter's YAML text, None), or (None, the problem) when there is no closed block."""
    if text.startswith(BYTE_ORDER_MARK):
        return None, "starts with a byte order mark; save it as UTF-8 without one"
    lines = text.split("\n")
    if lines[0].rstrip() != FENCE:
        return None, (
            f"no frontmatter; start the file with a {FENCE} line, then name and description, "
            f"then a {FENCE} line"
        )
    for end, line in enumerate(lines[1:], start=1):
        if line.rstrip() == FENCE:
            return "\n".join(lines[1:end]), None
    return None, f"frontmatter has no closing {FENCE} line"


def file_line(mark):
    """Return the line of SKILL.md a PyYAML mark is on."""
    return mark.line + FIRST_FRONTMATTER_LINE


def repeat_problem(key, lines):
    """Return the report of a key, as written, that is given on each of lines (two or more)."""
    count = "twice" if len(lines) == 2 else f"{len(lines)} times"
    where = f"{', '.join(map(str, lines[:-1]))} and {lines[-1]}"
    return f"frontmatter gives the key {key} {count}, on lines {where}"


class RepeatedKeyError(yaml.YAMLError):
    """One or more keys given twice or more in one mapping; problems holds one report for each."""

    def __init__(self, repeats):
        self.problems = [repeat_problem(key, lines) for key, lines in repeats]
        super().__init__("; ".join(self.problems))


class UniqueKeyLoader(yaml.SafeLoader):
    """PyYAML's safe loader, except that it refuses a key given twice while it builds a mapping.

    PyYAML has no switch for this: safe_load keeps the last value of a repeated key without a word. The
    loader notes every repeat while it builds, so one run reports them all, and load_frontmatter refuses the
    block when it is built.

    It also turns a value that a constructor cannot convert into a YAMLError: PyYAML lets the ValueError of
    `!!int abc`, the AttributeError of `!!timestamp abc` or the KeyError of `!!bool maybe` out as it is.
    """

    def __init__(self, stream):
        super().__init__(stream)
        # Each mapping's (key node, value node) pairs as written: building a mapping that merges another
        # with "<<" rewrites that one's pairs, merged keys first, before its own turn comes.
        self.written_pairs = {}
        # (the first one's text as written, the lines it is on) for each key given twice or more.
        self.repeats = []

    def compose_mapping_node(self, anchor):
        node = super().compose_mapping_node(anchor)
        self.written_pairs[node] = list(node.value)
        return node

    def construct_object(self, node, deep=False):
        try:
            return super().construct_object(node, deep=deep)
        except yaml.YAMLError:
            raise
        except Exception as error:
            # A constructor lets the error of its conversion out as it is (ValueError, AttributeError,
            # KeyError): it is the value's problem, which the line of its node shows. Only a scalar gets here,
            # as PyYAML refuses a tag on a node of another kind with a ConstructorError of its own.
            tag = node.tag.replace(YAML_TAG_PREFIX, "!!")
            raise yaml.constructor.ConstructorError(
                None, None, f"cannot convert {node.value!r} with the tag {tag}", node.start_mark
            ) from error

    def construct_mapping(self, node, deep=False):
        # A !!set is built here too; a member given twice is not a repeated key, and it passed before.
        if node.tag == MAP_TAG and isinstance(node, yaml.MappingNode):
            self.note_repeats(self.written_pairs[node])
        return super().construct_mapping(node, deep=deep)

    def note_repeats(self, pairs):
        """Add to repeats each key that pairs gives more than once."""
        given = {}
        for key_node, _ in pairs:
            # The merge key has no constructor of its own, and may be given more than once.
            if key_node.tag == MERGE_TAG:
                continue
            key = self.construct_object(key_node, deep=True)
            try:
                hash(key)
            except TypeError:
                # PyYAML refuses it below, in its own words.
                continue
            given.setdefault(key, (key_node.value, []))[1].append(file_line(key_node.start_mark))
        self.repeats += [(text, lines) for text, lines in given.values() if len(lines) > 1]


def load_frontmatter(yaml_text):
    """Return what the frontmatter's YAML holds; raise YAMLError if it is wrong or repeats a key."""
    loader = UniqueKeyLoader(yaml_text)
    try:
        fields = loader.get_single_data()
        if loader.repeats:
            # Mappings are built shallowest first: sort the report back into file order.
            raise RepeatedKeyError(sorted(loader.repeats, key=lambda repeat: repeat[1]))
        return fields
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
        return error.problems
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
