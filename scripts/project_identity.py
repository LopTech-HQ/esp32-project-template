#!/usr/bin/env python3
"""The project identity: the project's name, starting version and code owners.

The template ships placeholders, and a project made from it sets them once, here. /new-project asks for the
values and passes them to this script, which asks nothing.

  show         Print each field's value, marking the ones that still hold the template's placeholder.
  set <name>   Set the identity:
                 CMakeLists.txt         project(Project)        becomes project(<name>)
                 README.md              # Project (first line)  becomes # <name>
                 docs/requirements.md   Project `<project name>` in the header table becomes `<name>`
                 CHANGELOG.md           an empty [Unreleased] gets an Added entry that names the project
                 version.txt            0.0.0                   becomes --start-version, if one is given
                 .github/CODEOWNERS     written with one rule, `* <every --owner>`, if any is given
               It prints one line per field: "Set:", "Already set:", or with --dry-run "Would set:", and
               then writes nothing. Every field is read before anything is written. A field that already
               holds the value asked for is left as it is, so a second run with the same values changes
               nothing. A field that holds a third value, neither the placeholder nor the one asked for,
               refuses the whole run: nothing is written and each such field is named. The identity is set
               once, on a fresh copy; renaming a project later is a change of its own.

The name becomes the CMake project, the firmware's file names (<name>.elf, <name>.bin), the release ZIP's name
(<name>_<version>.zip) and the app description in the image, where ESP-IDF keeps 31 characters. So it is 1 to
31 letters, digits, '_' and '-', starting with a letter or a digit: CMake, file names, C strings and Markdown
all take it as it is.

--start-version follows the release check's rule (scripts/check_release_version.py): MAJOR.MINOR.PATCH or
MAJOR.MINOR.PATCH-PRERELEASE, at most 31 characters. version.txt holds the newest released version, so the
template's 0.0.0 means nothing is released yet (docs/release_process.md, "Versions and changelog"); without
--start-version, version.txt is left as it is.

--owner, repeated, takes GitHub users (alice or @alice) and teams (@org/team). With none, no CODEOWNERS is
written: a project with one developer has nobody else to review its pull requests.

Exit code: 0 when the identity is set or already set, 1 when a field already holds another value, 2 on a
usage error or when a file or a placeholder line is missing.
"""

import argparse
import re
import sys
from pathlib import Path

import check_release_version

ROOT = Path(__file__).resolve().parent.parent

# A name CMake takes as a project and target name, that file names, a C string and Markdown take as they are,
# and that ESP-IDF keeps whole in the image's app description (31 characters).
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,30}")
# A GitHub user name (at most 39 letters, digits and single hyphens inside), or a team: @<org>/<team>.
USER = r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}"
HANDLE = re.compile(rf"@{USER}(?:/[A-Za-z0-9][A-Za-z0-9_-]*)?")


class SetupError(Exception):
    """The arguments, or the checkout, are not what the command needs."""


class RefusedError(Exception):
    """The identity is already set to other values."""


class CmakeName:
    path = "CMakeLists.txt"
    placeholder = "Project"
    _LINE = re.compile(r"^project\(([^)\s]*)\)[ \t]*$", re.MULTILINE)

    def read(self, text):
        found = self._LINE.findall(text)
        if len(found) != 1:
            raise SetupError(f"{self.path} has {len(found)} project(<name>) lines; the template has one.")
        return found[0]

    def value(self, name):
        return name

    def write(self, text, name):
        return self._LINE.sub(f"project({name})", text, count=1)

    def describe(self, value):
        return f"project({value})"


class ReadmeTitle:
    path = "README.md"
    placeholder = "Project"

    def read(self, text):
        first = text.split("\n", 1)[0]
        if not first.startswith("# "):
            raise SetupError(f"{self.path} does not start with a '# <title>' line.")
        return first[2:]

    def value(self, name):
        return name

    def write(self, text, name):
        return f"# {name}\n" + text.split("\n", 1)[1]

    def describe(self, value):
        return f"# {value}"


def align_table(lines):
    """A Markdown table's lines with every column padded to its widest cell, as Prettier writes them."""
    rows = [[cell.strip() for cell in line.strip()[1:-1].split("|")] for line in lines]
    widths = [max(3, *(len(row[column]) for row in rows if not set(row[column]) <= {"-"}))
              for column in range(len(rows[0]))]
    out = []
    for row in rows:
        cells = ["-" * width if set(cell) <= {"-"} else cell.ljust(width) for cell, width in zip(row, widths)]
        out.append("| " + " | ".join(cells) + " |")
    return out


class RequirementsProject:
    path = "docs/requirements.md"
    placeholder = "<project name>"
    _ROW = re.compile(r"^\|\s*Project\s*\|\s*`([^`]*)`\s*\|\s*$")

    def _row(self, lines):
        rows = [index for index, line in enumerate(lines) if self._ROW.match(line)]
        if len(rows) != 1:
            raise SetupError(f"{self.path} has {len(rows)} '| Project | `<name>` |' header rows; the template "
                             "has one.")
        return rows[0]

    def read(self, text):
        lines = text.split("\n")
        return self._ROW.match(lines[self._row(lines)]).group(1)

    def value(self, name):
        return name

    def write(self, text, name):
        lines = text.split("\n")
        row = self._row(lines)
        lines[row] = f"| Project | `{name}` |"
        start = row
        while start > 0 and lines[start - 1].startswith("|"):
            start -= 1
        end = row + 1
        while end < len(lines) and lines[end].startswith("|"):
            end += 1
        lines[start:end] = align_table(lines[start:end])
        return "\n".join(lines)

    def describe(self, value):
        return f"Project `{value}`"


class ChangelogEntry:
    path = "CHANGELOG.md"
    placeholder = ""  # an empty [Unreleased], read by the release check's own rule
    OTHER_ENTRIES = "[Unreleased] with entries of its own"
    _ENTRY = "- `{}`, a firmware project made from the ESP32 project template."
    _FOUND = re.compile("^" + re.escape(_ENTRY).replace(r"\{\}", "([^`]*)") + "$", re.MULTILINE)
    _UNRELEASED = re.compile(r"^## \[unreleased\]", re.IGNORECASE)

    def read(self, text):
        found = self._FOUND.search(text)
        if found:
            return found.group(1)
        unreleased, _ = check_release_version.parse_changelog(text)
        if unreleased is None:
            raise SetupError(f"{self.path} has no '## [Unreleased]' section.")
        return self.OTHER_ENTRIES if check_release_version.unreleased_content(unreleased) else self.placeholder

    def value(self, name):
        return name

    def write(self, text, name):
        lines = text.split("\n")
        heading = next(index for index, line in enumerate(lines) if self._UNRELEASED.match(line))
        added = ["", "### Added", "", self._ENTRY.format(name)]
        after = heading + 1 + len(added)
        lines[heading + 1:heading + 1] = added
        if after < len(lines) and lines[after].strip():
            lines.insert(after, "")
        return "\n".join(lines)

    def describe(self, value):
        if value == self.placeholder:
            return "an empty [Unreleased]"
        if value == self.OTHER_ENTRIES:
            return value
        return f"the entry for `{value}`"


class VersionFile:
    path = "version.txt"
    placeholder = "0.0.0"

    def read(self, text):
        return text.strip()

    def value(self, version):
        return version

    def write(self, text, version):
        return f"{version}\n"

    def describe(self, value):
        return value or "nothing"


class CodeOwners:
    path = ".github/CODEOWNERS"
    placeholder = ""  # no file

    def read(self, text):
        return text

    def value(self, handles):
        return self.write("", handles)

    def write(self, text, handles):
        return ("# Code owners: GitHub asks them to review every pull request.\n"
                "# The last line that matches a path wins, so a folder gets its own owners from a line below\n"
                "# this one, such as: /components/ @<handle>\n"
                f"* {' '.join(handles)}\n")

    def describe(self, value):
        if value == self.placeholder:
            return "no file"
        rules = [line.strip() for line in value.splitlines() if line.strip() and not line.startswith("#")]
        return "; ".join(rules) or "no rules"


def check_name(name):
    if not NAME.fullmatch(name):
        raise SetupError(f"{name!r} cannot be the project name. Use 1 to 31 letters, digits, '_' and '-', "
                         "starting with a letter or a digit: the name becomes the CMake project, the firmware's "
                         "file names (<name>.bin) and the release ZIP's, and ESP-IDF keeps 31 characters of it "
                         "in the image.")


def check_version(version):
    if (not check_release_version.VERSION_RE.fullmatch(version)
            or len(version) > check_release_version.MAX_VERSION_LENGTH):
        raise SetupError(f"{version!r} cannot be the starting version. Use MAJOR.MINOR.PATCH or "
                         "MAJOR.MINOR.PATCH-PRERELEASE, at most 31 characters, as the release check does "
                         "(scripts/check_release_version.py). 0.0.0 means nothing is released yet.")


def owner_handles(handles):
    """The handles with one leading @ each, every handle once, in the order given."""
    out = []
    for handle in handles:
        handle = "@" + handle.removeprefix("@")
        if not HANDLE.fullmatch(handle):
            raise SetupError(f"{handle.removeprefix('@')!r} is not a GitHub handle. Use a user name (alice or "
                             "@alice) or a team (@org/team).")
        if handle not in out:
            out.append(handle)
    return out


def read_file(root, field):
    """The field's file, or None when it is missing: then only CODEOWNERS is fine."""
    path = root / field.path
    if path.is_file():
        return path.read_text(encoding="utf-8")
    if isinstance(field, CodeOwners):
        return None
    raise SetupError(f"{field.path} not found in {root}. Run this in a project made from the template.")


FIELDS = (CmakeName(), ReadmeTitle(), RequirementsProject(), ChangelogEntry(), VersionFile(), CodeOwners())


def cmd_show(root, args):
    for field in FIELDS:
        text = read_file(root, field)
        current = field.placeholder if text is None else field.read(text)
        mark = " (placeholder)" if current == field.placeholder else ""
        print(f"{field.path}: {field.describe(current)}{mark}")
    return 0


def cmd_set(root, args):
    check_name(args.name)
    if args.start_version is not None:
        check_version(args.start_version)
    owners = owner_handles(args.owner)
    wanted = [(CmakeName(), args.name), (ReadmeTitle(), args.name), (RequirementsProject(), args.name),
              (ChangelogEntry(), args.name)]
    if args.start_version is not None:
        wanted.append((VersionFile(), args.start_version))
    if owners:
        wanted.append((CodeOwners(), owners))

    plan, conflicts = [], []
    for field, wish in wanted:
        text = read_file(root, field)
        current = field.placeholder if text is None else field.read(text)
        target = field.value(wish)
        if current == target:
            plan.append((field, None, wish))
        elif current == field.placeholder:
            plan.append((field, text or "", wish))
        else:
            conflicts.append(f"  {field.path} holds {field.describe(current)}, not {field.describe(target)}")
    if conflicts:
        raise RefusedError("The project identity is already set to other values, so nothing was changed:\n"
                           + "\n".join(conflicts) + "\n"
                           "It is set once, on a fresh copy of the template. To set other values before the "
                           "setup is committed, restore these files (git checkout -- <file>) and run this "
                           "again.")

    for field, text, wish in plan:
        shown = f"{field.path}: {field.describe(field.value(wish))}"
        if text is None:
            print(f"Already set: {shown}")
        elif args.dry_run:
            print(f"Would set: {shown}")
        else:
            path = root / field.path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(field.write(text, wish), encoding="utf-8")
            print(f"Set: {shown}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="The project identity: name, starting version, code owners.",
                                     epilog="Full description: the comment at the top of this file.")
    repo = argparse.ArgumentParser(add_help=False)
    repo.add_argument("--repo", default=str(ROOT), metavar="<folder>",
                      help="the checkout to work on (default: the one this script is in)")
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")
    set_parser = commands.add_parser("set", parents=[repo], help="set the identity",
                                     epilog="Full description: the comment at the top of this file.")
    set_parser.add_argument("name", help="the project name: 1 to 31 letters, digits, '_' and '-'")
    set_parser.add_argument("--start-version", metavar="<version>",
                            help="the version for version.txt (default: leave it; the template's 0.0.0 means "
                                 "nothing is released yet)")
    set_parser.add_argument("--owner", action="append", default=[], metavar="<handle>",
                            help="a GitHub user or @org/team for CODEOWNERS; repeat for more")
    set_parser.add_argument("--dry-run", action="store_true", help="print what would change, change nothing")
    commands.add_parser("show", parents=[repo], help="print the identity, marking each placeholder",
                        epilog="Full description: the comment at the top of this file.")
    args = parser.parse_args(argv)
    try:
        return {"set": cmd_set, "show": cmd_show}[args.command](Path(args.repo), args)
    except SetupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except RefusedError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
