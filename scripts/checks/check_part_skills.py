#!/usr/bin/env python3
"""Check every part skill whose datasheet PDF is committed: the Part skills PR check.

A part skill (.agents/skills/part-<name>/, made with the datasheet-to-part-skill skill) states facts from a
part's datasheet, and ./scripts/dev/datasheet.py check proves them against the PDFs the skill pins. This
script runs that check on each part skill, so a pull request that breaks a fact, or the pin it rests on,
fails.

A private repo commits the PDFs under the part skill's source/, and its part skills are checked here. A public
repo does not, and CI downloads nothing (vendor links move and rate-limit, which would make the check
flaky): a part skill with a pinned PDF that is not committed is listed as not checked, and does not fail the
run. Check it where the PDF is, with ./scripts/dev/datasheet.py check <folder> --pdf <source>=<file>
(docs/standards/definition-of-done.md). A template or project with no part skill passes with nothing to check.

    ./scripts/checks/check_part_skills.py [--skills <folder>]

--skills is the folder that holds the skills, .agents/skills of this repository by default. Every folder in
it named part-* is a part skill. Its facts file, references/facts.json, names the PDF of each source, relative
to the part skill's folder. A part skill is checked when all of them are there. Everything else, a facts file
that is missing or not JSON included, is for ./scripts/dev/datasheet.py to report, and fails the run.

pdftotext, from poppler-utils, reads the PDFs, so the script runs in the dev image, which has it.

Exit code: 0 when every part skill is checked and passes, or not checked for want of a PDF, or there is none;
1 when a part skill fails its check; 2 when a check could not run (pdftotext is missing, a file cannot be
read). Standard library only.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATASHEET = ROOT / "scripts" / "dev" / "datasheet.py"
DEFAULT_SKILLS = ROOT / ".agents" / "skills"
FACTS_FILE = "references/facts.json"


def part_skills(skills):
    """The part skill folders in the skills folder, in name order."""
    if not skills.is_dir():
        return []
    return sorted(
        folder for folder in skills.iterdir() if folder.is_dir() and folder.name.startswith("part-")
    )


def missing_pdfs(folder):
    """The PDFs the part skill's sources pin that are not in the folder, as the pins name them.

    A facts file that cannot be read, or a pin with no pdf, has nothing to name: the check reports it. This
    reads the pins as datasheet.py does (sources, each with a pdf relative to the folder). That duplicates a
    little of datasheet.py on purpose: the check itself runs as a subprocess, so its output is the one
    people know."""
    try:
        data = json.loads((folder / FACTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list):
        return []
    names = [
        source["pdf"]
        for source in sources
        if isinstance(source, dict) and isinstance(source.get("pdf"), str) and source["pdf"].strip()
    ]
    return [name for name in names if not (folder / name).is_file()]


def indented(text):
    return "".join(f"    {line}\n" for line in text.splitlines())


def check(folder):
    """Run the datasheet check on a part skill. Return its exit code and what it printed."""
    result = subprocess.run(
        [sys.executable, str(DATASHEET), "check", str(folder)], capture_output=True, text=True
    )
    return result.returncode, result.stdout + result.stderr


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--skills",
        type=Path,
        default=DEFAULT_SKILLS,
        help="the folder that holds the skills (default: .agents/skills)",
    )
    args = parser.parse_args(argv)

    folders = part_skills(args.skills)
    if not folders:
        print("Part skills check PASSED: no part skills to check.")
        return 0

    checked = not_checked = 0
    failed, worst = [], 0
    for folder in folders:
        missing = missing_pdfs(folder)
        if missing:
            not_checked += 1
            print(f"{folder.name}: NOT CHECKED, its PDF is not committed: {', '.join(missing)}")
            continue
        code, output = check(folder)
        if code == 0:
            checked += 1
            print(f"{folder.name}: checked")
        else:
            failed.append(folder.name)
            worst = max(worst, code)
            print(f"{folder.name}: {'FAILED' if code == 1 else 'ERROR'}")
        sys.stdout.write(indented(output))
    if not_checked:
        print(
            "A part skill not checked here is checked where its PDF is: ./scripts/dev/datasheet.py check "
            "<folder> --pdf <source>=<file>."
        )
    if failed:
        print(
            f"Part skills check FAILED: {len(failed)} of {len(folders)} part skills failed "
            f"({', '.join(failed)}), {not_checked} not checked."
        )
        return 2 if worst > 1 else 1
    print(f"Part skills check PASSED: {checked} checked, {not_checked} not checked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
