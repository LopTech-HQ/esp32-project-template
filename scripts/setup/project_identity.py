#!/usr/bin/env python3
"""The project identity: the project's name, description, starting version and code owners.

The template ships placeholders, and a project made from it sets them once, here. /new-project asks for the
values and passes them to this script, which asks nothing.

  show         Print each field's value, marking the ones that still hold the template's placeholder. The
               version's 0.0.0 is marked "(nothing released yet)": it is right for a project with no release.
  set <name>   Set the identity:
                 CMakeLists.txt         project(Project)        becomes project(<name>)
                 README.md              # Project (first line)  becomes # <name>
                 README.md              the template's line under the title becomes --description, if given
                 docs/requirements.md   Project `<project name>` in the header table becomes `<name>`
                 docs/requirements.md   Revision becomes 1.0; Date and the 1.0 row's date become the day of
                                        the run; every other changelog row goes
                 CHANGELOG.md           an empty [Unreleased] gets an Added entry that names the project
                 version.txt            0.0.0                   becomes --start-version, if one is given
                 .github/CODEOWNERS     written with one rule, `* <every --owner>`, if any is given
               It prints one line per field: "Set:" or "Already set:". With --dry-run it prints "Would set:"
               instead of "Set:" and writes nothing.

Every field is read, and every new file worked out, before anything is written. A field that already holds
the value asked for is left as it is, so a second run with the same values changes nothing. A field that holds
a third value, neither the placeholder nor the one asked for, refuses the whole run: nothing is written and
each such field is named. The identity is set once, on a fresh copy; renaming a project later is a change of
its own. For CODEOWNERS the value is the set of owners of the `*` rule, in any order or case, so rules added
below it for single folders keep it set.

The name becomes the CMake project, the firmware's file names (<name>.elf, <name>.bin), the release ZIP's name
(<name>_<version>.zip) and the app description in the image, where ESP-IDF keeps 31 characters. So it is 1 to
31 letters, digits, '_' and '-', starting with a letter or a digit: CMake, file names, C strings and Markdown
all take it as it is.

--start-version follows the release check's rule (scripts/release/check_release_version.py): MAJOR.MINOR.PATCH
or MAJOR.MINOR.PATCH-PRERELEASE, at most 31 characters. version.txt holds the newest released version, so the
template's 0.0.0 means nothing is released yet (docs/release_process.md, "Versions and changelog"). Without
--start-version, version.txt is left as it is; after a release, a second run must leave the option out.

The requirements history is the template's while the changelog's 1.0 baseline row is dated YYYY-MM-DD, and
the project's own once that row holds a date. However many rows the template has, they describe its own
changes and point at its issues, so they all go. Rows the project adds above the baseline later keep the
history set, so a later run, on any day, leaves it.

--description is one line on what the project is: a start, for the user to refine in the README later. It
replaces the paragraph under the README's title. Without it the paragraph is left as it is, and `show` marks
the template's line as a placeholder.

--owner, repeated, takes GitHub users (alice or @alice) and teams (@org/team), each once whatever its case.
With none, no CODEOWNERS is written: a project with one developer has nobody else to review its pull requests.

Exit code: 0 when the identity is set or already set, 1 when a field already holds another value, 2 on a
usage error or when a file or a placeholder line is missing.
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "release"))  # check_release_version: the version rule

import check_release_version  # noqa: E402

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


class Field:
    """One placeholder of the identity: its file, how to read the value there, and how to write a new one."""

    path = ""
    placeholder = ""
    argument = "name"  # the key of cmd_set's answers that gives the value: a `set` argument, or the day
    optional = False  # True: a missing file reads as the placeholder, not as a setup error
    mark = "placeholder"  # what `show` appends, in brackets, when the value is the placeholder

    def read(self, text):
        """The value the file's text holds."""
        raise NotImplementedError

    def write(self, text, wanted):
        """The file's text with the value set to wanted."""
        raise NotImplementedError

    def expected(self, wanted):
        """The value read() returns once wanted is written."""
        return wanted

    def holds(self, now, target):
        """True when the value read, now, counts as target already set."""
        return now == target

    def describe(self, value):
        return value


class CmakeName(Field):
    path = "CMakeLists.txt"
    placeholder = "Project"
    _LINE = re.compile(r"^project\(([^)\s]*)\)[ \t]*$", re.MULTILINE)

    def read(self, text):
        found = self._LINE.findall(text)
        if len(found) != 1:
            raise SetupError(f"{self.path} has {len(found)} project(<name>) lines; the template has one.")
        return found[0]

    def write(self, text, wanted):
        return self._LINE.sub(f"project({wanted})", text, count=1)

    def describe(self, value):
        return f"project({value})"


class ReadmeTitle(Field):
    path = "README.md"
    placeholder = "Project"

    def read(self, text):
        first = text.split("\n", 1)[0]
        if not first.startswith("# "):
            raise SetupError(f"{self.path} does not start with a '# <title>' line.")
        return first[2:]

    def write(self, text, wanted):
        _, newline, rest = text.partition("\n")
        return f"# {wanted}{newline}{rest}"

    def describe(self, value):
        return f"# {value}"


class ReadmeDescription(Field):
    """The paragraph under the README's title, which the template uses to say what it is."""

    path = "README.md"
    placeholder = "This is a template for ESP32 based projects."
    argument = "description"
    NONE = "no description line under the title"
    # A line that opens a Markdown block other than a paragraph: a heading, HTML or a comment, a code fence, a
    # quote, a list item, a rule or a setext underline, a table row.
    BLOCK = re.compile(r"(#|<|>|\||```|~~~|[-*+]\s|\d+[.)]\s|[-=*_]{3,}$)")

    @staticmethod
    def _paragraph(lines):
        """The index of the paragraph's first line and of the line after it, or None when there is none."""
        start = next((index for index in range(1, len(lines)) if lines[index].strip()), None)
        if start is None or ReadmeDescription.BLOCK.match(lines[start].strip()):
            return None
        end = next((index for index in range(start, len(lines)) if not lines[index].strip()), len(lines))
        return start, end

    def read(self, text):
        lines = text.split("\n")
        found = self._paragraph(lines)
        if found is None:
            return self.NONE
        return " ".join(line.strip() for line in lines[found[0] : found[1]])

    def write(self, text, wanted):
        lines = text.split("\n")
        start, end = self._paragraph(lines)
        lines[start:end] = [wanted]
        return "\n".join(lines)

    def describe(self, value):
        return value if value == self.NONE else f'"{value}"'


def table_at(lines, row):
    """The index of the first line of the Markdown table that holds lines[row], and of the line after it."""
    start = row
    while start > 0 and lines[start - 1].startswith("|"):
        start -= 1
    end = row + 1
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    return start, end


def cells(line):
    """The stripped cells of a Markdown table row."""
    return [cell.strip() for cell in line.strip()[1:-1].split("|")]


def align_table(lines):
    """A Markdown table's lines with every column padded to its widest cell, as Prettier writes them.

    The second line is the delimiter row. A cell of the others may be a dash too, such as an Issue of '-'.
    """
    rows = [cells(line) for line in lines]
    body = rows[:1] + rows[2:]
    widths = [max(3, *(len(row[column]) for row in body)) for column in range(len(rows[0]))]
    out = ["| " + " | ".join(cell.ljust(width) for cell, width in zip(row, widths)) + " |" for row in body]
    out.insert(1, "| " + " | ".join("-" * width for width in widths) + " |")
    return out


class RequirementsProject(Field):
    path = "docs/requirements.md"
    placeholder = "<project name>"
    _ROW = re.compile(r"^\|\s*Project\s*\|\s*`([^`]*)`\s*\|\s*$")

    def _row(self, lines):
        rows = [index for index, line in enumerate(lines) if self._ROW.match(line)]
        if len(rows) != 1:
            raise SetupError(
                f"{self.path} has {len(rows)} '| Project | `<name>` |' header rows; the template has one."
            )
        return rows[0]

    def read(self, text):
        lines = text.split("\n")
        return self._ROW.match(lines[self._row(lines)]).group(1)

    def write(self, text, wanted):
        lines = text.split("\n")
        row = self._row(lines)
        lines[row] = f"| Project | `{wanted}` |"
        start, end = table_at(lines, row)
        lines[start:end] = align_table(lines[start:end])
        return "\n".join(lines)

    def describe(self, value):
        return f"Project `{value}`"


class RequirementsHistory(Field):
    """The history in docs/requirements.md: Revision and Date in the header table, and the changelog table.

    The template's history is its own: rows for its changes, numbered by its issues, above a 1.0 baseline row
    dated YYYY-MM-DD. A project starts its own on the day it sets its identity: Revision 1.0, that day as the
    Date, and the baseline row alone, dated that day. The value read is the baseline row's date, so the rows a
    project adds above the baseline later keep the history set, whatever day a later run is on.
    """

    path = "docs/requirements.md"
    placeholder = "YYYY-MM-DD"
    argument = "today"
    _HEADER_ROW = re.compile(r"^\|\s*(Revision|Date)\s*\|")
    _CHANGELOG_HEADING = re.compile(r"^\|\s*Version\s*\|\s*Date\s*\|\s*Issue\s*\|\s*Summary\s*\|\s*$")
    _DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

    def _header_row(self, lines, name):
        rows = [
            index
            for index, line in enumerate(lines)
            if (match := self._HEADER_ROW.match(line)) and match[1] == name
        ]
        if len(rows) != 1:
            raise SetupError(
                f"{self.path} has {len(rows)} '| {name} | <value> |' header rows; the template has one."
            )
        return rows[0]

    def _changelog(self, lines):
        """The index of the changelog table's heading row, and of its 1.0 row."""
        headings = [index for index, line in enumerate(lines) if self._CHANGELOG_HEADING.match(line)]
        if len(headings) != 1:
            raise SetupError(
                f"{self.path} has {len(headings)} '| Version | Date | Issue | Summary |' "
                "changelog tables; the template has one."
            )
        _, end = table_at(lines, headings[0])
        rows = [index for index in range(headings[0] + 2, end) if cells(lines[index])[0] == "1.0"]
        if len(rows) != 1 or len(cells(lines[rows[0]])) != 4:
            raise SetupError(
                f"{self.path} has {len(rows)} changelog rows for version 1.0; the template has "
                "one, with a Date, an Issue and a Summary."
            )
        return headings[0], rows[0]

    def read(self, text):
        lines = text.split("\n")
        return cells(lines[self._changelog(lines)[1]])[1]

    def write(self, text, wanted):
        lines = text.split("\n")
        for name, value in (("Revision", "1.0"), ("Date", wanted)):
            row = self._header_row(lines, name)
            lines[row] = f"| {name} | {value} |"
            start, end = table_at(lines, row)
            lines[start:end] = align_table(lines[start:end])
        heading, baseline = self._changelog(lines)
        row = cells(lines[baseline])
        row[1] = wanted
        _, end = table_at(lines, heading)
        lines[heading:end] = align_table([lines[heading], lines[heading + 1], "| " + " | ".join(row) + " |"])
        return "\n".join(lines)

    def holds(self, now, target):
        return self.is_date(now)

    def is_date(self, value):
        if not self._DATE.fullmatch(value):
            return False
        try:
            datetime.date.fromisoformat(value)
        except ValueError:
            return False
        return True

    def describe(self, value):
        if value == self.placeholder:
            return "the template's changelog"
        if self.is_date(value):
            return f"the changelog from 1.0 on {value}"
        return f"a 1.0 changelog row dated {value}"


class ChangelogEntry(Field):
    path = "CHANGELOG.md"
    placeholder = ""  # an empty [Unreleased], by the release check's own rule
    OTHER_ENTRIES = "[Unreleased] with entries of its own"
    _ENTRY = "- `{}`, a firmware project made from the ESP32 project template."
    _FOUND = re.compile("^" + re.escape(_ENTRY).replace(r"\{\}", "([^`]*)") + "$", re.MULTILINE)

    @staticmethod
    def _heading(line):
        """The name of a '## [<name>]' heading, as the release check reads it, or None."""
        match = check_release_version.HEADING_RE.match(line)
        return match.group(1).strip().lower() if match else None

    def read(self, text):
        found = self._FOUND.search(text)
        if found:
            return found.group(1)
        unreleased, _ = check_release_version.parse_changelog(text)
        if unreleased is None:
            raise SetupError(f"{self.path} has no '## [Unreleased]' section.")
        if check_release_version.unreleased_content(unreleased):
            return self.OTHER_ENTRIES
        return self.placeholder

    def write(self, text, wanted):
        lines = text.split("\n")
        start = next(index for index, line in enumerate(lines) if self._heading(line) == "unreleased")
        end = next(
            (index for index in range(start + 1, len(lines)) if self._heading(lines[index])), len(lines)
        )
        added = next((index for index in range(start + 1, end) if lines[index].strip() == "### Added"), None)
        if added is None:
            after, insert = start, ["", "### Added", "", self._ENTRY.format(wanted)]
        else:
            after, insert = added, ["", self._ENTRY.format(wanted)]
        lines[after + 1 : after + 1] = insert
        following = after + 1 + len(insert)
        if following < len(lines) and lines[following].strip():
            lines.insert(following, "")
        return "\n".join(lines)

    def describe(self, value):
        if value == self.placeholder:
            return "an empty [Unreleased]"
        if value == self.OTHER_ENTRIES:
            return value
        return f"the entry for `{value}`"


class VersionFile(Field):
    path = "version.txt"
    placeholder = "0.0.0"
    argument = "start_version"
    mark = "nothing released yet"  # 0.0.0 stays on purpose until the first release: no step is left to do

    def read(self, text):
        return text.strip()

    def write(self, text, wanted):
        return f"{wanted}\n"

    def describe(self, value):
        return value or "nothing"


class CodeOwners(Field):
    """The owners of the `*` rule, as a tuple of handles in the case and order the file holds them.

    GitHub ignores the case of a handle, so `holds` compares the handles in lower case, in any order.
    """

    path = ".github/CODEOWNERS"
    placeholder = ()  # no file
    argument = "owner"
    optional = True
    NO_RULE = "a file without a '*' rule"

    def read(self, text):
        rules = [line.split() for line in text.splitlines() if line.strip() and not line.startswith("#")]
        everything = [rule[1:] for rule in rules if rule[0] == "*"]
        # The last rule that matches a path wins.
        return tuple(everything[-1]) if everything else self.NO_RULE

    def write(self, text, wanted):
        return (
            "# Code owners: GitHub asks them to review every pull request.\n"
            "# The last line that matches a path wins, so a folder gets its own owners from a line\n"
            "# below this one, such as: /components/ @<handle>\n"
            f"* {' '.join(wanted)}\n"
        )

    def expected(self, wanted):
        return tuple(wanted)

    def holds(self, now, target):
        if isinstance(now, str) or isinstance(target, str):
            return now == target
        return sorted(owner.lower() for owner in now) == sorted(owner.lower() for owner in target)

    def describe(self, value):
        if value == self.placeholder:
            return "no file"
        if value == self.NO_RULE:
            return value
        return "* " + " ".join(value)


FIELDS = (
    CmakeName(),
    ReadmeTitle(),
    ReadmeDescription(),
    RequirementsProject(),
    RequirementsHistory(),
    ChangelogEntry(),
    VersionFile(),
    CodeOwners(),
)


def today():
    """The day of the run, in the local time zone."""
    return datetime.date.today()


def check_name(name):
    if not NAME.fullmatch(name):
        raise SetupError(
            f"{name!r} cannot be the project name. Use 1 to 31 letters, digits, '_' and '-', "
            "starting with a letter or a digit: the name becomes the CMake project, the "
            "firmware's file names (<name>.bin) and the release ZIP's, and ESP-IDF keeps 31 "
            "characters of it in the image."
        )


def check_version(version):
    if (
        not check_release_version.VERSION_RE.fullmatch(version)
        or len(version) > check_release_version.MAX_VERSION_LENGTH
    ):
        raise SetupError(
            f"{version!r} cannot be the starting version. Use MAJOR.MINOR.PATCH or "
            "MAJOR.MINOR.PATCH-PRERELEASE, at most 31 characters, as the release check does "
            "(scripts/release/check_release_version.py). 0.0.0 means nothing is released yet."
        )


def check_description(description):
    """The description without the spaces around it, once it is one line the README reads back as it is."""
    text = description.strip()
    if not text or "\n" in text or "\r" in text or ReadmeDescription.BLOCK.match(text):
        raise SetupError(
            f"{description!r} cannot be the description. Use one line of plain text: the "
            "README shows it under the title, where a heading, a list, a fence, a quote, a "
            "table or HTML would not read as a paragraph."
        )
    if text == ReadmeDescription.placeholder:
        raise SetupError("That is the template's own description. Say in one line what the project is.")
    return text


def owner_handles(handles):
    """The handles with one leading @ each, every handle once whatever its case, in the order given."""
    out = []
    for handle in handles:
        handle = "@" + handle.removeprefix("@")
        if not HANDLE.fullmatch(handle):
            raise SetupError(
                f"{handle.removeprefix('@')!r} is not a GitHub handle. Use a user name (alice "
                "or @alice) or a team (@org/team)."
            )
        if handle.lower() not in (seen.lower() for seen in out):
            out.append(handle)
    return out


def read_file(root, field):
    """The field's file, or None when an optional file is missing."""
    path = root / field.path
    if path.is_file():
        return path.read_text(encoding="utf-8")
    if field.optional:
        return None
    raise SetupError(f"{field.path} not found in {root}. Run this in a project made from the template.")


def current(field, text):
    """The value the field holds now: its placeholder when an optional file is missing."""
    return field.placeholder if text is None else field.read(text)


def cmd_show(root, args):
    for field in FIELDS:
        value = current(field, read_file(root, field))
        mark = f" ({field.mark})" if value == field.placeholder else ""
        print(f"{field.path}: {field.describe(value)}{mark}")
    return 0


def cmd_set(root, args):
    check_name(args.name)
    if args.start_version is not None:
        check_version(args.start_version)
    if args.description is not None:
        args.description = check_description(args.description)
    answers = {
        "name": args.name,
        "start_version": args.start_version,
        "owner": owner_handles(args.owner),
        "description": args.description,
        "today": today().isoformat(),
    }

    changes, unchanged, conflicts = [], [], []
    new_texts = {}  # path: the file's text with every change to it so far, as several fields share a file
    for field in FIELDS:
        wanted = answers[field.argument]
        if not wanted:
            continue  # an option not given: the field stays as it is
        text = read_file(root, field)
        now, target = current(field, text), field.expected(wanted)
        if field.holds(now, target):
            unchanged.append((field, now))
        elif now == field.placeholder:
            new_texts[field.path] = field.write(new_texts.get(field.path, text or ""), wanted)
            changes.append((field, target))
        else:
            conflicts.append(f"  {field.path} holds {field.describe(now)}, not {field.describe(target)}")
    if conflicts:
        raise RefusedError(
            "The project identity is already set to other values, so nothing was changed:\n"
            + "\n".join(conflicts)
            + "\n"
            "It is set once, on a fresh copy of the template. To set other values before the "
            "setup is committed, restore these files (git checkout -- <file>) and run this "
            "again."
        )

    for field, now in unchanged:
        print(f"Already set: {field.path}: {field.describe(now)}")
    if not args.dry_run:
        for name, new_text in new_texts.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(new_text, encoding="utf-8")
    for field, target in changes:
        print(f"{'Would set' if args.dry_run else 'Set'}: {field.path}: {field.describe(target)}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="The project identity: name, description, starting version, code owners.",
        epilog="Full description: the comment at the top of this file.",
    )
    repo = argparse.ArgumentParser(add_help=False)
    repo.add_argument(
        "--repo",
        default=str(ROOT),
        metavar="<folder>",
        help="the checkout to work on (default: the one this script is in)",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")
    commands.add_parser(
        "show",
        parents=[repo],
        help="print the identity, marking each placeholder",
        epilog="Full description: the comment at the top of this file.",
    )
    set_parser = commands.add_parser(
        "set",
        parents=[repo],
        help="set the identity",
        epilog="Full description: the comment at the top of this file.",
    )
    set_parser.add_argument("name", help="the project name: 1 to 31 letters, digits, '_' and '-'")
    set_parser.add_argument(
        "--start-version",
        metavar="<version>",
        help="the version for version.txt (default: leave it; the template's 0.0.0 "
        "means nothing is released yet)",
    )
    set_parser.add_argument(
        "--description",
        metavar="<text>",
        help="one line on what the project is, for the line under the README's title "
        "(default: leave the template's)",
    )
    set_parser.add_argument(
        "--owner",
        action="append",
        default=[],
        metavar="<handle>",
        help="a GitHub user or @org/team for CODEOWNERS; repeat for more",
    )
    set_parser.add_argument("--dry-run", action="store_true", help="print what would change, change nothing")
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
