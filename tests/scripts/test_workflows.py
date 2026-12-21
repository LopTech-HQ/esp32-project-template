"""Tests for the GitHub workflows in .github/workflows/: what one workflow keeps in step with another, and
what CONTRIBUTING.md keeps in step with the PR checks.

The release workflow runs the script tests with the REQUIRE_* flags of the Script tests PR check, so a tool
missing from the dev image fails them there too, never skips them. A release is dispatched by hand on any
ref, so nothing makes it run on a commit that passed the PR checks (#157).

Both run the command with espressif/esp-idf-ci-action, whose docker run passes the container no environment
of the step but IDF_TARGET (its action.yml at v1.2.0: the one -e is IDF_TARGET), so the flags are set on the
command line, and the tests read them there.

CONTRIBUTING.md, "Pull Request Checks", gives each check pr_checks.yml runs a row whose Runs column starts
with the check's command, the one a developer copies to run it locally. The table test fails, naming the row
and the job, when a check has no row, a row names no check, or a row's command is not one its check runs: its
matrix entry's command as its job's step passes it on, or a run: line of its job (#164). The workflow is read
by its indentation with the standard library, so the test runs on any Python and names the lines it read; a
value written over several lines is joined as YAML joins it.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import re
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[2]
PR_CHECKS = ".github/workflows/pr_checks.yml"
RELEASE = ".github/workflows/esp32_release.yml"
WORKFLOWS = (PR_CHECKS, RELEASE)

COMMAND = "./scripts/run_all_tests.sh --scripts"
SCRIPT_TESTS = re.compile(rf"{re.escape(COMMAND)}\b")
FLAG = re.compile(r"\bREQUIRE_[A-Z0-9_]+=\S+")


class ScriptTestCommand(NamedTuple):
    line: int
    flags: frozenset


def script_test_command(path, root):
    """The ScriptTestCommand of the one line in path, under root, that runs the script tests: its number, and
    the set of REQUIRE_*=<value> assignments on it."""
    text = (root / path).read_text(encoding="utf-8")
    found = [
        ScriptTestCommand(number, frozenset(FLAG.findall(line)))
        for number, line in enumerate(text.split("\n"), start=1)
        if SCRIPT_TESTS.search(line)
    ]
    if not found:
        raise AssertionError(f"{path}: no line runs {COMMAND}")
    if len(found) > 1:
        places = ", ".join(f"{path}:{command.line}" for command in found)
        raise AssertionError(f"{path}: {len(found)} lines run the script tests, expected one: {places}")
    return found[0]


def flags_report(root=REPO_ROOT):
    """None when the release workflow's script tests set the REQUIRE_* flags of the Script tests PR check,
    else a message that names both files, the line of each command, and the flags that differ."""
    commands = {path: script_test_command(path, root) for path in WORKFLOWS}
    if commands[PR_CHECKS].flags == commands[RELEASE].flags:
        return None
    lines = ["The release workflow's script tests set other REQUIRE_* flags than the Script tests PR check:"]
    lines += [
        f"  {path}:{command.line} sets {' '.join(sorted(command.flags)) or 'none'}"
        for path, command in commands.items()
    ]
    for path, other in [(PR_CHECKS, RELEASE), (RELEASE, PR_CHECKS)]:
        only = sorted(commands[path].flags - commands[other].flags)
        if only:
            lines.append(f"  only in {path}: {' '.join(only)}")
    return "\n".join(lines)


class ScriptTestFlagsTests(unittest.TestCase):
    FLAGS = ["REQUIRE_A=1", "REQUIRE_B=1"]
    # The line of the command in each workflow, counted in the texts make_repo writes.
    LINES = {PR_CHECKS: 3, RELEASE: 4}

    def make_repo(self, flags):
        """A folder holding the two workflows, each running the script tests with the flags that flags gives
        its path ({path: [flag, ...]}). Returns its path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        commands = {path: " ".join([*flags[path], COMMAND]) for path in WORKFLOWS}
        texts = {
            PR_CHECKS: f"check:\n  - name: Script tests\n    command: {commands[PR_CHECKS]}\n",
            RELEASE: f"command: |\n  set -e\n  echo tests\n  {commands[RELEASE]}\n",
        }
        for path, text in texts.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
        return root

    def test_the_release_workflow_sets_the_flags_of_the_script_tests_pr_check(self):
        report = flags_report()
        if report:
            self.fail(report)

    def test_the_same_flags_in_both_pass(self):
        self.assertIsNone(flags_report(self.make_repo(dict.fromkeys(WORKFLOWS, self.FLAGS))))

    def test_a_flag_dropped_from_either_workflow_is_named_with_both_files(self):
        for place, other in [(PR_CHECKS, RELEASE), (RELEASE, PR_CHECKS)]:
            with self.subTest(dropped_from=place):
                report = flags_report(self.make_repo({place: ["REQUIRE_A=1"], other: self.FLAGS}))
                self.assertIsNotNone(report, f"REQUIRE_B=1 dropped from {place} was not reported")
                self.assertIn(f"{place}:{self.LINES[place]} sets REQUIRE_A=1\n", report)
                self.assertIn(f"{other}:{self.LINES[other]} sets REQUIRE_A=1 REQUIRE_B=1\n", report)
                self.assertTrue(report.endswith(f"only in {other}: REQUIRE_B=1"), report)

    def test_a_workflow_runs_the_script_tests_on_exactly_one_line(self):
        # None: no line runs them, so the test cannot pass on a scan that found nothing. Two: which one the
        # check is cannot be told, so the test names both rather than comparing the first.
        for path in WORKFLOWS:
            for count, expected in [
                (0, "no line runs"),
                (2, f"2 lines run the script tests, expected one: {path}:"),
            ]:
                with self.subTest(path=path, lines=count):
                    root = self.make_repo(dict.fromkeys(WORKFLOWS, self.FLAGS))
                    text = (root / path).read_text(encoding="utf-8")
                    text = text.replace(COMMAND, "true") if count == 0 else text + f"  {COMMAND}\n"
                    (root / path).write_text(text, encoding="utf-8")
                    with self.assertRaises(AssertionError) as raised:
                        flags_report(root)
                    self.assertIn(path, str(raised.exception))
                    self.assertIn(expected, str(raised.exception))


# --- The Pull Request Checks table in CONTRIBUTING.md (#164) ---

CONTRIBUTING = "CONTRIBUTING.md"
TABLE_HEADING = "### Pull Request Checks"
MATRIX_NAME = "${{ matrix.check.name }}"
MATRIX_COMMAND = "${{ matrix.check.command }}"
CODE_SPAN = re.compile(r"`([^`]+)`")
PLACEHOLDER = re.compile(r"<[^<>\s]+>")
# One shell word: characters other than a blank, a quote or an operator, and quoted strings.
ONE_ARGUMENT = r"""(?:[^\s"'|&;<>()]|"[^"]*"|'[^']*')+"""


class YamlLine(NamedTuple):
    """A line of a YAML text that is not blank or a comment: its number, its indent and its stripped text."""

    number: int
    indent: int
    text: str


class Check(NamedTuple):
    """A check pr_checks.yml runs: its name, its job's id, the line that names it, and the (line number,
    command) pairs it runs."""

    name: str
    job: str
    line: int
    commands: tuple


class Row(NamedTuple):
    """A row of the table: its line in CONTRIBUTING.md, the check it names, and its command."""

    line: int
    check: str
    command: str


def yaml_lines(text):
    """The YamlLines of a YAML text."""
    lines = []
    for number, line in enumerate(text.split("\n"), start=1):
        if line.strip() and not line.strip().startswith("#"):
            lines.append(YamlLine(number, len(line) - len(line.lstrip(" ")), line.strip()))
    return lines


def block(lines, index, column=None):
    """The lines under lines[index]: those after it indented deeper than column (by default its indent), up to
    the first that is not."""
    column = lines[index].indent if column is None else column
    end = index + 1
    while end < len(lines) and lines[end].indent > column:
        end += 1
    return lines[index + 1 : end]


def child(lines, *keys):
    """The lines under the path keys gives: each key one of the mapping that the lines above it hold at their
    first line's indent. None when a key is missing."""
    for key in keys:
        found = [
            i for i, line in enumerate(lines) if line.indent == lines[0].indent and line.text == f"{key}:"
        ]
        lines = block(lines, found[0]) if found else []
    return lines


def values(lines, key):
    """The (number, text) of each value of key in lines, written key: value or - key: value. Each line of a
    literal block scalar (key: |) is a value of its own. Any other value is one: its lines under the key's
    column joined by spaces, as YAML joins a folded scalar (key: >) and a plain one written over several
    lines, numbered by the key's line. The lines of a value are not read for keys."""
    pattern = re.compile(rf"(-\s+)?{re.escape(key)}:\s*(.*)")
    found = []
    index = 0
    while index < len(lines):
        match = pattern.fullmatch(lines[index].text)
        if match:
            value = match.group(2)
            inside = block(lines, index, lines[index].indent + len(match.group(1) or ""))
            if value.startswith("|"):
                found += [(line.number, line.text) for line in inside]
            else:
                # A plain scalar never starts with |, > or a blank: those mark a block scalar or no value.
                first = [] if value.startswith(">") or not value else [value]
                found.append((lines[index].number, " ".join(first + [line.text for line in inside])))
            index += len(inside)
        index += 1
    return found


def items(lines):
    """The entries of the list that lines hold: each - at their first line's indent with the lines after it,
    up to the next."""
    starts = [
        i for i, line in enumerate(lines) if line.indent == lines[0].indent and line.text.startswith("- ")
    ]
    return [lines[start:end] for start, end in zip(starts, starts[1:] + [len(lines)])]


def workflow_checks(root):
    """The Checks of pr_checks.yml under root, in its order. A job is one check, named by its name: (by its id
    when it has none) and running each line of its run: steps. A job named after matrix.check is one check for
    each entry of its matrix's check list, running that entry's command as each step's command: that holds
    ${{ matrix.check.command }} passes it on."""
    jobs = child(yaml_lines((root / PR_CHECKS).read_text(encoding="utf-8")), "jobs")
    checks = []
    for index, job_line in enumerate(jobs):
        if job_line.indent != jobs[0].indent:
            continue
        job, body = job_line.text.removesuffix(":"), block(jobs, index)
        names = values([line for line in body if line.indent == body[0].indent], "name")
        number, name = names[0] if names else (job_line.number, job)
        if name != MATRIX_NAME:
            checks.append(Check(name, job, number, tuple(values(body, "run"))))
            continue
        steps = [text for _, text in values(child(body, "steps"), "command") if MATRIX_COMMAND in text]
        for entry in items(child(body, "strategy", "matrix", "check")):
            number, name = values(entry, "name")[0]
            commands = [
                (line, step.replace(MATRIX_COMMAND, command))
                for line, command in values(entry, "command")
                for step in steps
            ]
            checks.append(Check(name, job, number, tuple(commands)))
    return checks


def cells(line):
    """The cells of a Markdown table row, split at each | that is not escaped as \\|."""
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def first_code_span(cell):
    """The first code span of a cell, or the whole cell when it has none."""
    match = CODE_SPAN.search(cell)
    return match.group(1) if match else cell


def table_rows(root):
    """The Rows of the first table under CONTRIBUTING.md's Pull Request Checks heading, under root: each row's
    check is the first code span of its Check column, and its command the first of its Runs column."""
    lines = (root / CONTRIBUTING).read_text(encoding="utf-8").split("\n")
    table = []
    if TABLE_HEADING in lines:
        start = lines.index(TABLE_HEADING) + 1
        for number, line in enumerate(lines[start:], start=start + 1):
            if line.startswith("|"):
                table.append((number, cells(line)))
            elif table or line.startswith("#"):
                break
    header = table[0][1] if table else []
    if "Check" not in header or "Runs" not in header:
        raise AssertionError(f'{CONTRIBUTING}: no table with Check and Runs columns under "{TABLE_HEADING}"')
    check_column, runs_column = header.index("Check"), header.index("Runs")
    return [
        Row(number, first_code_span(row[check_column]), first_code_span(row[runs_column]))
        for number, row in table[2:]
    ]


def runs(command, run_line):
    """True when run_line is command, each <placeholder> in command standing for one shell argument."""
    pattern = ONE_ARGUMENT.join(re.escape(part) for part in PLACEHOLDER.split(command))
    return re.fullmatch(pattern, run_line) is not None


def table_report(root=REPO_ROOT):
    """None when the table in CONTRIBUTING.md, "Pull Request Checks", has one row for each check pr_checks.yml
    runs, giving a command that check runs, else a message that names each check without a row, with its job
    and line, each row without a check, and each row whose command its check does not run, with what it runs.
    Two checks of one name are named too, and their row is not compared: which one it means is unknown."""
    rows, checks = table_rows(root), workflow_checks(root)
    by_name = {}
    for check in checks:
        by_name.setdefault(check.name, []).append(check)
    problems = [
        f"  check `{check.name}`, job {check.job} ({PR_CHECKS}:{check.line}): no row"
        for check in checks
        if check.name not in {row.check for row in rows}
    ]
    problems += [
        f"  check `{name}`: {len(same)} checks of that name, jobs "
        + ", ".join(f"{check.job} ({PR_CHECKS}:{check.line})" for check in same)
        for name, same in by_name.items()
        if len(same) > 1
    ]
    for row in rows:
        same = by_name.get(row.check, [])
        if not same:
            problems.append(f"  row `{row.check}` ({CONTRIBUTING}:{row.line}): no check of that name")
            continue
        check = same[0]
        if len(same) == 1 and not any(runs(row.command, command) for _, command in check.commands):
            problems.append(
                f"  row `{row.check}` ({CONTRIBUTING}:{row.line}) runs `{row.command}`; check `{check.name}`,"
                f" job {check.job} ({PR_CHECKS}:{check.line}), runs:"
            )
            problems += [f"    {PR_CHECKS}:{line} {command}" for line, command in check.commands]
    if not problems:
        return None
    return "\n".join([f'{CONTRIBUTING}, "Pull Request Checks", differs from {PR_CHECKS}:', *problems])


class PrChecksTableTests(unittest.TestCase):
    # A workflow in the shape of pr_checks.yml: jobs with a name, a block run: and a step named like the job,
    # and a job whose checks are the entries of its matrix, whose command a step passes to the action.
    WORKFLOW = """\
name: PR checks

jobs:
    lint:
        name: Lint
        runs-on: ubuntu-latest
        steps:
            - name: Install shellcheck
              run: |
                  sudo apt-get install -y shellcheck
                  pipx install ruff
            - name: Lint shell and Python
              run: ./lint.sh
    secrets:
        name: Secrets
        steps:
            - name: Scan the new commits
              env:
                  BASE: ${{ github.event.pull_request.base.sha }}
              run: ./check_secrets.sh "$BASE"
    esp-idf:
        name: ${{ matrix.check.name }}
        strategy:
            matrix:
                # A comment between the keys.
                check:
                    - name: Firmware build
                      command: CI=1 idf.py build
                    - name: Script tests
                      command: REQUIRE_A=1 REQUIRE_B=1 ./run_all_tests.sh --scripts
        steps:
            - name: Download the image
              run: docker pull image
            - name: ${{ matrix.check.name }}
              uses: espressif/esp-idf-ci-action@v1.2.0
              with:
                  command: ${{ matrix.check.command }}
"""
    # The table's rows, from line 15 of the CONTRIBUTING.md that make_repo writes. A table under another
    # heading before it and one after it, which the test never reads.
    ROWS = [
        "| `Lint` | `./lint.sh`: shellcheck and ruff | a finding |",
        "| `Secrets` | `./check_secrets.sh <base>` with gitleaks | a key |",
        "| `Firmware build` | `CI=1 idf.py build` | it does not build |",
        "| `Script tests` | `REQUIRE_A=1 REQUIRE_B=1 ./run_all_tests.sh --scripts` | a test fails |",
    ]

    def make_repo(self, rows=ROWS, workflow=WORKFLOW):
        """A folder holding pr_checks.yml with the text workflow and CONTRIBUTING.md with the table rows.
        Returns its path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        contributing = [
            "# Contributing",
            "",
            "### Commit Messages",
            "",
            "| Check | Runs |",
            "|---|---|",
            "| `Lint` | `nothing` |",
            "",
            "### Pull Request Checks",
            "",
            "Each check is its own job.",
            "",
            "| Check | Runs | Fails when |",
            "|---|---|---|",
            *rows,
            "",
            "### Dev Image",
            "",
            "| Check | Runs | Fails when |",
            "|---|---|---|",
            "| `Other` | `./other.sh` | never |",
            "",
        ]
        (root / PR_CHECKS).parent.mkdir(parents=True)
        (root / PR_CHECKS).write_text(workflow, encoding="utf-8")
        (root / CONTRIBUTING).write_text("\n".join(contributing), encoding="utf-8")
        return root

    def without(self, check):
        """ROWS without the row of check."""
        return [row for row in self.ROWS if not row.startswith(f"| `{check}` |")]

    def test_the_table_has_each_check_of_pr_checks_yml_with_the_command_it_runs(self):
        report = table_report()
        if report:
            self.fail(report)

    def test_a_check_with_no_row_is_named_with_its_job(self):
        for check, job, line in [("Secrets", "secrets", 15), ("Script tests", "esp-idf", 29)]:
            with self.subTest(check=check):
                report = table_report(self.make_repo(rows=self.without(check)))
                self.assertIsNotNone(report, f"the deleted row of {check} was not reported")
                self.assertIn(f"  check `{check}`, job {job} ({PR_CHECKS}:{line}): no row\n", report + "\n")

    def test_a_job_without_a_name_is_the_check_of_its_id(self):
        # GitHub names such a job's check by the job's id.
        report = table_report(self.make_repo(workflow=self.WORKFLOW.replace("        name: Lint\n", "")))
        self.assertIsNotNone(report, "the job lint without a name was not reported")
        self.assertIn(f"  check `lint`, job lint ({PR_CHECKS}:4): no row\n", report + "\n")

    def test_a_renamed_row_is_named_and_so_is_the_check_it_no_longer_names(self):
        rows = [row.replace("`Firmware build`", "`Firmware builds`") for row in self.ROWS]
        report = table_report(self.make_repo(rows=rows))
        self.assertIsNotNone(report, "the renamed row was not reported")
        self.assertIn(f"  check `Firmware build`, job esp-idf ({PR_CHECKS}:27): no row\n", report)
        self.assertIn(f"  row `Firmware builds` ({CONTRIBUTING}:17): no check of that name", report)

    def test_a_table_equal_to_the_workflow_passes(self):
        self.assertIsNone(table_report(self.make_repo()))

    def test_a_flag_dropped_from_a_row_is_named_with_its_matrix_entrys_command(self):
        rows = [row.replace("REQUIRE_A=1 REQUIRE_B=1", "REQUIRE_A=1") for row in self.ROWS]
        report = table_report(self.make_repo(rows=rows))
        self.assertIsNotNone(report, "the flag dropped from the Script tests row was not reported")
        self.assertIn(
            f"  row `Script tests` ({CONTRIBUTING}:18) runs `REQUIRE_A=1 ./run_all_tests.sh --scripts`;"
            f" check `Script tests`, job esp-idf ({PR_CHECKS}:29), runs:\n"
            f"    {PR_CHECKS}:30 REQUIRE_A=1 REQUIRE_B=1 ./run_all_tests.sh --scripts",
            report,
        )

    def test_a_command_over_several_lines_is_one_command(self):
        # YAML joins these lines with spaces: a folded scalar (>-), a plain one continued on deeper lines, as
        # a formatter such as Prettier folds a long one, and a plain one that starts after its key's line.
        # A row that gives only the first line is stale.
        command = "REQUIRE_A=1 REQUIRE_B=1 ./run_all_tests.sh --scripts"
        pad = "\n" + " " * 26
        for form, text in [
            ("folded", f"command: >-{pad}REQUIRE_A=1 REQUIRE_B=1{pad}./run_all_tests.sh --scripts"),
            ("continued", f"command: REQUIRE_A=1 REQUIRE_B=1{pad}./run_all_tests.sh --scripts"),
            ("next line", f"command:{pad}REQUIRE_A=1 REQUIRE_B=1{pad}./run_all_tests.sh --scripts"),
        ]:
            with self.subTest(form=form):
                workflow = self.WORKFLOW.replace(f"command: {command}", text)
                self.assertIsNone(table_report(self.make_repo(workflow=workflow)))
                rows = [row.replace(" ./run_all_tests.sh --scripts`", "`") for row in self.ROWS]
                report = table_report(self.make_repo(rows=rows, workflow=workflow))
                self.assertIsNotNone(report, "a row with the first line of the command was taken for it")
                self.assertIn(f"    {PR_CHECKS}:30 {command}", report)

    def test_a_literal_run_block_ends_at_its_steps_next_key(self):
        # A step that starts with - run: | has its other keys under the run key's column, not the dash's.
        install = "                  pipx install ruff\n"
        workflow = self.WORKFLOW.replace(
            "            - name: Install shellcheck\n              run: |\n", "            - run: |\n"
        ).replace(install, install + "              name: Install\n")
        rows = [row.replace("`./lint.sh`", "`./lint.sh --fix`") for row in self.ROWS]
        report = table_report(self.make_repo(rows=rows, workflow=workflow))
        self.assertIsNotNone(report, "the Lint row's command, which its job does not run, was not reported")
        self.assertIn(f"    {PR_CHECKS}:10 pipx install ruff\n    {PR_CHECKS}:13 ./lint.sh", report)
        self.assertNotIn("name: Install", report)

    def test_a_matrix_check_runs_its_entrys_command_as_the_step_passes_it_on(self):
        workflow = self.WORKFLOW.replace(
            "command: ${{ matrix.check.command }}", "command: CI=1 ${{ matrix.check.command }} -v"
        )
        report = table_report(self.make_repo(workflow=workflow))
        self.assertIsNotNone(report, "a step that wraps the entry's command was not compared")
        self.assertIn(f"  row `Firmware build` ({CONTRIBUTING}:17) runs `CI=1 idf.py build`;", report)
        self.assertIn(f"    {PR_CHECKS}:28 CI=1 CI=1 idf.py build -v", report)

    def test_a_row_whose_command_is_no_run_line_of_its_job_is_named_with_each(self):
        rows = [row.replace("`./lint.sh`", "`./lint.sh --fix`") for row in self.ROWS]
        report = table_report(self.make_repo(rows=rows))
        self.assertIsNotNone(report, "the Lint row's command, which its job does not run, was not reported")
        self.assertIn(
            f"  row `Lint` ({CONTRIBUTING}:15) runs `./lint.sh --fix`;"
            f" check `Lint`, job lint ({PR_CHECKS}:5), runs:\n"
            f"    {PR_CHECKS}:10 sudo apt-get install -y shellcheck\n"
            f"    {PR_CHECKS}:11 pipx install ruff\n"
            f"    {PR_CHECKS}:13 ./lint.sh",
            report,
        )

    def test_a_placeholder_in_a_row_stands_for_one_argument(self):
        # The row runs ./check_secrets.sh <base>.
        for command, passes in [
            ("./check_secrets.sh $BASE", True),
            ("./check_secrets.sh \"$BASE\"'s'/x", True),
            ("./check_secrets.sh", False),
            ('./check_secrets.sh "$BASE" HEAD', False),
            ('./check_secrets.sh "$BASE";true', False),
            ('./check_secret.sh "$BASE"', False),
        ]:
            with self.subTest(command=command):
                workflow = self.WORKFLOW.replace('run: ./check_secrets.sh "$BASE"', f"run: {command}")
                report = table_report(self.make_repo(workflow=workflow))
                if passes:
                    self.assertIsNone(report)
                else:
                    self.assertIsNotNone(report, f"{command} was taken for ./check_secrets.sh <base>")
                    self.assertIn(
                        f"  row `Secrets` ({CONTRIBUTING}:16) runs `./check_secrets.sh <base>`;", report
                    )

    def test_two_checks_of_one_name_are_named_with_both_jobs(self):
        # Which one a row is compared with cannot be told, so the test names both.
        workflow = self.WORKFLOW.replace("        name: Secrets\n", "        name: Lint\n")
        report = table_report(self.make_repo(rows=self.without("Secrets"), workflow=workflow))
        self.assertIsNotNone(report, "two checks named Lint were not reported")
        self.assertIn(
            f"  check `Lint`: 2 checks of that name, jobs lint ({PR_CHECKS}:5), secrets ({PR_CHECKS}:15)\n",
            report + "\n",
        )

    def test_no_table_under_the_heading_fails_naming_the_file(self):
        for heading, rows in [("### Pull Request Checks", []), ("### PR Checks", self.ROWS)]:
            with self.subTest(heading=heading, rows=len(rows)):
                root = self.make_repo(rows=rows)
                text = (root / CONTRIBUTING).read_text(encoding="utf-8")
                if not rows:
                    text = text.replace("| Check | Runs | Fails when |\n|---|---|---|\n\n", "", 1)
                (root / CONTRIBUTING).write_text(text.replace(TABLE_HEADING, heading), encoding="utf-8")
                with self.assertRaises(AssertionError) as raised:
                    table_report(root)
                self.assertIn(
                    f"{CONTRIBUTING}: no table with Check and Runs columns under", str(raised.exception)
                )


if __name__ == "__main__":
    unittest.main()
