#!/usr/bin/env python3
"""Remove the template's example code from a project made from this template.

Usage:
    ./scripts/setup/strip_template_examples.py              # strip, and stage the result in git
    ./scripts/setup/strip_template_examples.py --dry-run    # list what would change; change nothing
    ./scripts/setup/strip_template_examples.py --repo DIR   # strip another checkout

What is an example is written down in scripts/setup/template_examples.txt (the manifest):

- [remove] lists whole files and folders (a folder ends with /). They are deleted.
- Lines inside a shared file are marked in that file's own comment style. A block from
  TEMPLATE-EXAMPLE-BEGIN <name> to TEMPLATE-EXAMPLE-END <name> is deleted. When the block has a
  TEMPLATE-EXAMPLE-ELSE <name> part, the lines kept commented out there are uncommented and take the block's
  place. Markdown opens an HTML comment on the ELSE line and closes it on the END line.
- [names] lists text that must not be left anywhere afterwards. A name still found fails the strip, so an
  example mention that has no markers is caught.

Run it once, first thing in a new project (/new-project does when the Template cleanup workflow did not). It
refuses a git tree with uncommitted changes or untracked files, checks everything before it changes anything,
and stages the result for one commit. The manifest, this script and its tests are examples too: the strip
removes them, so a second run reports that there is nothing to strip.

Exit code: 0 when stripped (or nothing to strip, or a dry run that found no problem),
1 on any problem (nothing is changed then), 2 on a usage error. Standard library only.
"""

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

MANIFEST = "scripts/setup/template_examples.txt"
SECTIONS = ("remove", "names")

# A line that starts like a marker must be a whole, valid marker line.
MARKER_START = re.compile(r"^\s*(?://|#|<!--)?\s*TEMPLATE-EXAMPLE-")
MARKER = re.compile(
    r"^(?P<indent>\s*)(?P<open>//|#|<!--)?\s*TEMPLATE-EXAMPLE-(?P<kind>BEGIN|ELSE|END)"
    r"(?:\s+(?P<name>[A-Za-z0-9_-]+))?\s*(?P<close>-->)?\s*$"
)
LINE_COMMENTS = ("//", "#")


class StripError(Exception):
    """A problem found before anything was changed."""


@dataclass
class Manifest:
    remove: list = field(default_factory=list)
    names: list = field(default_factory=list)


@dataclass
class Plan:
    remove: list
    changed: dict  # path -> new text
    blocks: dict  # path -> number of blocks
    problems: list


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise StripError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def read_manifest(repo):
    manifest = Manifest()
    section = None
    problems = []
    for number, raw in enumerate((repo / MANIFEST).read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        heading = re.fullmatch(r"\[(\w+)\]", line)
        if heading:
            section = heading.group(1)
            if section not in SECTIONS:
                problems.append(f"{MANIFEST}:{number}: unknown section [{section}]")
                section = None
            continue
        if section is None:
            problems.append(f"{MANIFEST}:{number}: '{line}' is outside a [remove] or [names] section")
            continue
        getattr(manifest, section).append(line)
    if problems:
        raise StripError("\n".join(problems))
    return manifest


def is_removed(path, remove):
    return any(path == entry or (entry.endswith("/") and path.startswith(entry)) for entry in remove)


def uncomment(line, token, where):
    """Return an ELSE line without its comment token, or raise when it has none."""
    match = re.match(rf"^(\s*){re.escape(token)} ?(.*)$", line)
    if match:
        rest = match.group(2)
        return match.group(1) + rest if rest else ""
    if not line.strip():
        return ""
    raise StripError(f"{where}: a line in an ELSE part must start with '{token}'")


def strip_blocks(text, path):
    """Return (new text, number of blocks) with every marked block resolved, or raise StripError."""
    out = []
    blocks = 0
    block = None  # dict: name, begin line, part ("example" or "else"), token, kept lines
    skip_blank = False

    for number, raw in enumerate(text.splitlines(keepends=True), start=1):
        line = raw.rstrip("\r\n")
        ending = raw[len(line) :]
        where = f"{path}:{number}"
        if skip_blank:
            skip_blank = False
            if not line.strip():
                continue
        if not MARKER_START.match(line):
            if block is None:
                out.append(raw)
            elif block["part"] == "else":
                token = block["token"]
                kept = line if token == "<!--" else uncomment(line, token, where)
                block["kept"].append(kept + ending)
            continue

        marker = MARKER.match(line)
        if not marker or not marker.group("name"):
            raise StripError(f"{where}: not a valid marker line (TEMPLATE-EXAMPLE-BEGIN|ELSE|END <name>)")
        kind, name = marker.group("kind"), marker.group("name")
        opener, closer = marker.group("open"), marker.group("close")

        if kind == "BEGIN":
            if block is not None:
                raise StripError(f"{where}: BEGIN {name} inside block {block['name']} (line {block['line']})")
            if opener is None:
                raise StripError(f"{where}: a marker must be a comment (//, # or <!-- -->)")
            if (opener == "<!--") != (closer is not None):
                raise StripError(f"{where}: a Markdown BEGIN marker is one whole comment, <!-- ... -->")
            block = {"name": name, "line": number, "part": "example", "token": opener, "kept": []}
            continue

        if block is None:
            raise StripError(f"{where}: {kind} {name} without a BEGIN")
        if name != block["name"]:
            raise StripError(
                f"{where}: {kind} {name} does not match BEGIN {block['name']} (line {block['line']})"
            )

        if kind == "ELSE":
            if block["part"] == "else":
                raise StripError(f"{where}: a second ELSE in block {name}")
            if opener != block["token"]:
                raise StripError(f"{where}: ELSE must use the same comment style as BEGIN")
            if opener == "<!--" and closer is not None:
                raise StripError(f"{where}: a Markdown ELSE opens a comment that the END line closes")
            block["part"] = "else"
            continue

        # END
        markdown_else = block["token"] == "<!--" and block["part"] == "else"
        if markdown_else:
            if opener is not None or closer is None:
                raise StripError(f"{where}: after a Markdown ELSE, the END line closes the comment with -->")
        elif opener != block["token"] or (opener == "<!--") != (closer is not None):
            raise StripError(f"{where}: END must use the same comment style as BEGIN")
        out.extend(block["kept"])
        if not block["kept"] and (not out or not out[-1].strip()):
            skip_blank = True
        block = None
        blocks += 1

    if block is not None:
        raise StripError(f"{path}:{block['line']}: BEGIN {block['name']} has no END")

    return "".join(out), blocks


def tracked_files(repo):
    return [path for path in git(repo, "ls-files", "-z").split("\0") if path]


def read_text(repo, path):
    try:
        with open(repo / path, encoding="utf-8", newline="") as file:
            return file.read()
    except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
        return None


def make_plan(repo, manifest):
    files = tracked_files(repo)
    problems = []

    for entry in manifest.remove:
        if entry.endswith("/"):
            if not any(path.startswith(entry) for path in files):
                problems.append(f"{MANIFEST}: {entry} has no tracked file")
        elif entry not in files:
            problems.append(f"{MANIFEST}: {entry} is not a tracked file")

    changed, blocks, texts = {}, {}, {}
    for path in files:
        if is_removed(path, manifest.remove):
            continue
        text = read_text(repo, path)
        if text is None:
            continue
        try:
            new_text, count = strip_blocks(text, path)
        except StripError as error:
            problems.append(str(error))
            continue
        texts[path] = new_text
        if count:
            changed[path] = new_text
            blocks[path] = count

    if not problems:
        for path, text in texts.items():
            if path == MANIFEST:
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                for name in manifest.names:
                    if name in line:
                        problems.append(f"{path}:{number}: example name '{name}' is left: {line.strip()}")

    return Plan(manifest.remove, changed, blocks, problems)


def print_plan(plan, dry_run):
    removed, changed = ("Would remove", "Would change") if dry_run else ("Removed", "Changed")
    print(f"{removed} {len(plan.remove)} files and folders:")
    for entry in plan.remove:
        print(f"  {entry}")
    print(f"{changed} {len(plan.changed)} files with marked blocks:")
    for path in sorted(plan.changed):
        count = plan.blocks[path]
        print(f"  {path} ({count} {'block' if count == 1 else 'blocks'})")


def apply(repo, plan):
    for path, text in plan.changed.items():
        with open(repo / path, "w", encoding="utf-8", newline="") as file:
            file.write(text)
    if plan.changed:
        git(repo, "add", "--", *sorted(plan.changed))
    if plan.remove:
        git(repo, "rm", "-r", "-q", "--", *plan.remove)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Remove the template's example code (see the manifest).")
    parser.add_argument("--dry-run", action="store_true", help="list what would change; change nothing")
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="the checkout to strip (default: the one this script is in)",
    )
    args = parser.parse_args(argv)
    repo = args.repo.resolve()

    try:
        git(repo, "rev-parse", "--is-inside-work-tree")
        if not (repo / MANIFEST).is_file():
            print(f"Nothing to strip: {MANIFEST} is not there, so the examples are already gone.")
            return 0
        if not args.dry_run and git(repo, "status", "--porcelain"):
            raise StripError(
                "The git tree has uncommitted changes or untracked files. Commit or stash them first, so the "
                "strip is one change you can review."
            )
        plan = make_plan(repo, read_manifest(repo))
    except StripError as error:
        print(f"Error: {error}", file=sys.stderr)
        print("strip_template_examples: FAILED, nothing changed.", file=sys.stderr)
        return 1

    if plan.problems:
        for problem in plan.problems:
            print(f"Error: {problem}", file=sys.stderr)
        print("strip_template_examples: FAILED, nothing changed.", file=sys.stderr)
        return 1

    if args.dry_run:
        print_plan(plan, dry_run=True)
        print("Dry run: nothing changed.")
        return 0

    apply(repo, plan)
    print_plan(plan, dry_run=False)
    print(
        "strip_template_examples: PASSED. The result is staged: review it with git diff --cached, "
        "then commit."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
