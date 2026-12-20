"""Tests for scripts/checks/check_format.sh: the format check of C, C++ and Python files, and its --fix.

Each test builds a small git repository with a copy of the script, the repo's ruff.toml and the given files,
runs the script there the way CI does, and reads its exit code, its report and the files afterwards.

The Python tests need ruff and skip without it. The Script tests PR check sets REQUIRE_RUFF=1, which turns a
missing ruff into a failure there, so there they always run: the dev image has ruff. The C tests need
clang-format, and REQUIRE_CLANG_FORMAT=1 does the same for it.

The pin tests keep every ruff and clang-format version the repo names equal to the one place that sets it, the
dev image's ARG for ruff and the Format job's install for clang-format: CI's installs, the install hints and
the prose, so a bump that misses one place fails and names it. With REQUIRE_CLANG_FORMAT=1 one more test
checks that the installed clang-format, the dev image's in the Script tests check, is the Format job's
version.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_format.sh"

# REQUIRE_RUFF=1 and REQUIRE_CLANG_FORMAT=1, set by the Script tests PR check, turn a missing ruff or
# clang-format into failures, never skips.
needs_ruff = unittest.skipIf(
    shutil.which("ruff") is None and os.environ.get("REQUIRE_RUFF") != "1",
    "ruff is not installed (the Script tests PR check sets REQUIRE_RUFF=1 and fails instead)",
)
REQUIRE_CLANG_FORMAT = os.environ.get("REQUIRE_CLANG_FORMAT") == "1"
needs_clang_format = unittest.skipIf(
    shutil.which("clang-format") is None and not REQUIRE_CLANG_FORMAT,
    "clang-format is not installed (the Script tests PR check sets REQUIRE_CLANG_FORMAT=1 and fails instead)",
)

# Misformatted, and what ruff format makes of it.
UNFORMATTED = "x = {  'a':1,'b':2 }\n"
FORMATTED = 'x = {"a": 1, "b": 2}\n'
# 101 characters: ruff's default line length of 88 would wrap it, the repo's 110 does not.
LONG_LINE = "total = " + " + ".join(f"operand_{n}" for n in range(1, 9)) + "\n"

C_UNFORMATTED = "int   main( ) {return 0;}\n"

DOCKERFILE = ".devcontainer/Dockerfile"
PR_CHECKS = ".github/workflows/pr_checks.yml"
# The one place that sets each tool's version: the file, and the line there that sets it. ruff's is the dev
# image's ARG; its install line, ruff==${RUFF_VERSION}, names no version. clang-format's is the Format job's
# install, because the dev image's clang-format is ESP-IDF's esp-clang, whose version comes with IDF_VERSION.
VERSION_PINS = {
    "ruff": (DOCKERFILE, re.compile(r"^ARG RUFF_VERSION=(\S+)$", re.MULTILINE)),
    "clang-format": (PR_CHECKS, re.compile(r"pipx install clang-format==(\d+\.\d+\.\d+)(?![.\d])")),
}


class VersionPin(NamedTuple):
    path: str
    line: int
    text: str
    version: str


def version_pin(tool, root=REPO_ROOT):
    """The VersionPin that sets tool's version under root: the one match of its VERSION_PINS pattern."""
    path, pattern = VERSION_PINS[tool]
    text = (root / path).read_text(encoding="utf-8")
    pins = [
        VersionPin(path, text.count("\n", 0, match.start()) + 1, match.group(0).strip(), match.group(1))
        for match in pattern.finditer(text)
    ]
    if len(pins) != 1:
        raise AssertionError(f"{path}: expected one line that sets the {tool} version, found {len(pins)}")
    return pins[0]


def version_mentions(tool, root):
    """(path, line, version) for each version of tool named in the files git tracks under root, in any case:
    an install pin (<tool>==<version>) or prose (<tool> <version>)."""
    mention = re.compile(rf"\b{re.escape(tool)}(?:==| )(\d+\.\d+\.\d+)", re.IGNORECASE)
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], check=True, capture_output=True, text=True
    ).stdout
    mentions = []
    for rel in filter(None, listed.split("\0")):
        path = root / rel
        if path.is_symlink() or not path.is_file():
            continue  # a link to a skill folder, or a file deleted from the work tree
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # a binary file, such as a PDF
        for number, line in enumerate(text.split("\n"), start=1):
            mentions.extend((rel, number, match.group(1)) for match in mention.finditer(line))
    return mentions


def version_report(tool, root):
    """None when every version of tool named under root is the pinned one, else a message that names each one
    that differs, with its file and line, so one run lists every place a bump has to change."""
    pin = version_pin(tool, root)
    mentions = version_mentions(tool, root)
    differing = [(path, number, found) for path, number, found in mentions if found != pin.version]
    if not differing:
        return None
    return "\n".join(
        [f"{tool} versions differ from the version pin ({pin.path}:{pin.line}: {pin.text}):"]
        + [f"  {path}:{number}: {tool} {found}" for path, number, found in differing]
    )


def installed_clang_format_report(path, printed, pin):
    """None when printed, what the clang-format at path printed for --version, names pin's version, else a
    message that names the version printed (or says it could not be read), pin's version and its file and
    line."""
    found = re.search(r"clang-format version (\d+\.\d+\.\d+)", printed)
    if found and found.group(1) == pin.version:
        return None
    return (
        f"{path} is clang-format {found.group(1) if found else 'of an unknown version'}, but the Format job"
        f" installs {pin.version} ({pin.path}:{pin.line}: {pin.text}). check_format.sh, the commit hook and"
        f" the editor hook run {path}, so they may format differently from CI."
        f" --version printed: {printed.strip()}"
    )


class CheckFormatTests(unittest.TestCase):
    def make_repo(self, files):
        """A new git repository holding the script, ruff.toml, .clang-format and files ({path: text}), all
        tracked. Returns its path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        (repo / "scripts" / "checks").mkdir(parents=True, exist_ok=True)
        shutil.copy(SCRIPT, repo / "scripts" / "checks" / SCRIPT.name)
        for config in ("ruff.toml", ".clang-format"):
            shutil.copy(REPO_ROOT / config, repo / config)
        for rel, text in files.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        return repo

    def run_check(self, repo, *args, env=None):
        return subprocess.run(
            ["bash", str(repo / "scripts" / "checks" / SCRIPT.name), *args],
            cwd=repo,
            capture_output=True,
            text=True,
            env={**os.environ, **(env or {})},
        )

    @needs_ruff
    def test_a_misformatted_python_file_fails_and_is_named(self):
        repo = self.make_repo({"tool.py": UNFORMATTED})
        result = self.run_check(repo)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("tool.py", result.stdout + result.stderr)
        self.assertIn("check_format.sh --fix", result.stderr)
        self.assertEqual((repo / "tool.py").read_text(), UNFORMATTED)

    @needs_ruff
    def test_fix_formats_a_python_file_and_the_check_then_passes(self):
        repo = self.make_repo({"tool.py": UNFORMATTED})
        fixed = self.run_check(repo, "--fix")
        self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
        self.assertEqual((repo / "tool.py").read_text(), FORMATTED)
        checked = self.run_check(repo)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertIn("Format check PASSED", checked.stdout)

    @needs_ruff
    def test_a_second_fix_changes_nothing(self):
        repo = self.make_repo({"tool.py": UNFORMATTED})
        self.run_check(repo, "--fix")
        self.assertEqual((repo / "tool.py").read_text(), FORMATTED)
        self.run_check(repo, "--fix")
        self.assertEqual((repo / "tool.py").read_text(), FORMATTED)

    @needs_ruff
    def test_the_line_length_of_ruff_toml_decides_the_wrapping(self):
        repo = self.make_repo({"tool.py": LONG_LINE})
        result = self.run_check(repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # With a file that needs formatting too, so the test cannot pass for a check that does nothing.
        repo = self.make_repo({"tool.py": UNFORMATTED + LONG_LINE})
        self.run_check(repo, "--fix")
        self.assertEqual((repo / "tool.py").read_text(), FORMATTED + LONG_LINE)

    @needs_ruff
    def test_a_python_file_under_managed_components_is_not_checked(self):
        repo = self.make_repo({"tool.py": FORMATTED, "managed_components/dep/dep.py": UNFORMATTED})
        result = self.run_check(repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @needs_ruff
    def test_a_tree_of_python_files_needs_no_clang_format(self):
        repo = self.make_repo({"tool.py": FORMATTED})
        result = self.run_check(repo, env={"CLANG_FORMAT": "no-such-clang-format"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @needs_ruff
    def test_a_missing_ruff_is_an_error_that_names_the_pinned_version(self):
        repo = self.make_repo({"tool.py": FORMATTED})
        result = self.run_check(repo, env={"RUFF": "no-such-ruff"})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"ruff=={version_pin('ruff').version}", result.stderr)

    @needs_clang_format
    def test_a_tree_of_c_files_needs_no_ruff(self):
        repo = self.make_repo({"main.c": C_UNFORMATTED})
        result = self.run_check(repo, "--fix", env={"RUFF": "no-such-ruff"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotEqual((repo / "main.c").read_text(), C_UNFORMATTED)

    @needs_ruff
    @needs_clang_format
    def test_a_misformatted_file_of_either_language_fails_the_check(self):
        for files in (
            {"main.c": C_UNFORMATTED, "tool.py": FORMATTED},
            {"main.c": "int main() { return 0; }\n", "tool.py": UNFORMATTED},
        ):
            with self.subTest(files=sorted(files)):
                repo = self.make_repo(files)
                result = self.run_check(repo)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_a_tree_with_no_c_c_plus_plus_or_python_file_is_an_error(self):
        repo = self.make_repo({"notes.txt": "nothing to format\n"})
        result = self.run_check(repo)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("no tracked C, C++ or Python files", result.stderr)


class VersionPinTestCase(unittest.TestCase):
    """What the pin tests share: a small git repository to scan, and the report on it for TOOL."""

    TOOL = None
    SAME, OTHER = "1.2.3", "1.2.4"

    def tracked_repo(self, files):
        """A new git repository holding files ({path: text}), all tracked. Returns its path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        for rel, text in files.items():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(text, encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        return repo

    def report_lines(self, repo):
        """The lines of the report on repo, which must name a version that differs."""
        report = version_report(self.TOOL, repo)
        self.assertIsNotNone(report, f"no {self.TOOL} version was reported as differing")
        return report.splitlines()


class RuffPinTests(VersionPinTestCase):
    """The ruff of the dev image, which the commit hook and the editor run, is the ruff of the Format and Lint
    checks and of every install hint and mention in the docs: other versions format some code differently."""

    TOOL = "ruff"
    # A small repo naming ruff in each kind of place the real one does, and the line of each place's version.
    PLACES = {DOCKERFILE: 2, PR_CHECKS: 2, "scripts/lint.sh": 1, "CONTRIBUTING.md": 3}

    def make_repo(self, versions, extra=None):
        """A repository with the files of PLACES, each naming the version versions gives it, and the files of
        extra ({path: text}). Returns its path."""
        return self.tracked_repo(
            {
                DOCKERFILE: (
                    f"FROM base\nARG RUFF_VERSION={versions[DOCKERFILE]}\n"
                    'RUN pip install "ruff==${RUFF_VERSION}"\n'
                ),
                PR_CHECKS: f"steps:\n  - run: pipx install ruff=={versions[PR_CHECKS]}\n",
                "scripts/lint.sh": f'echo "Install: pipx install ruff=={versions["scripts/lint.sh"]}"\n',
                "CONTRIBUTING.md": f"# Contributing\n\nFormat uses ruff {versions['CONTRIBUTING.md']}.\n",
                **(extra or {}),
            }
        )

    def test_every_ruff_version_the_repo_names_is_the_dev_images(self):
        mentions = version_mentions(self.TOOL, REPO_ROOT)
        # The CI installs are among them, so the test cannot pass on a scan that found nothing.
        self.assertIn(
            PR_CHECKS, {path for path, _, _ in mentions}, f"no ruff==<version> found in {PR_CHECKS}"
        )
        report = version_report(self.TOOL, REPO_ROOT)
        if report:
            self.fail(report)

    def test_the_same_version_everywhere_passes(self):
        self.assertIsNone(version_report(self.TOOL, self.make_repo(dict.fromkeys(self.PLACES, self.SAME))))

    def test_a_version_changed_in_one_place_is_named_with_its_file_and_line(self):
        for place in [path for path in self.PLACES if path != DOCKERFILE]:
            with self.subTest(place):
                versions = {**dict.fromkeys(self.PLACES, self.SAME), place: self.OTHER}
                lines = self.report_lines(self.make_repo(versions))
                self.assertIn(f"{DOCKERFILE}:2: ARG RUFF_VERSION={self.SAME}", lines[0])
                self.assertEqual(lines[1:], [f"  {place}:{self.PLACES[place]}: ruff {self.OTHER}"])

    def test_a_changed_dev_image_version_lists_every_other_place(self):
        versions = {**dict.fromkeys(self.PLACES, self.SAME), DOCKERFILE: self.OTHER}
        lines = self.report_lines(self.make_repo(versions))
        self.assertIn(f"{DOCKERFILE}:2: ARG RUFF_VERSION={self.OTHER}", lines[0])
        others = [path for path in self.PLACES if path != DOCKERFILE]
        self.assertEqual(
            sorted(lines[1:]), sorted(f"  {path}:{self.PLACES[path]}: ruff {self.SAME}" for path in others)
        )

    def test_a_capitalised_ruff_at_the_start_of_a_sentence_is_checked_too(self):
        prose = {"README.md": f"Python layout.\n\nRuff {self.OTHER} formats it.\n"}
        lines = self.report_lines(self.make_repo(dict.fromkeys(self.PLACES, self.SAME), extra=prose))
        self.assertEqual(lines[1:], [f"  README.md:3: ruff {self.OTHER}"])


class ClangFormatPinTests(VersionPinTestCase):
    """The clang-format the Format check installs is the one every install hint and mention in the docs
    names: other versions format some code differently."""

    TOOL = "clang-format"
    HOOK = ".githooks/pre-commit"
    # A small repo naming clang-format in each kind of place the real one does, and the line of each version.
    PLACES = {PR_CHECKS: 2, HOOK: 2, "CONTRIBUTING.md": 1}

    def make_repo(self, versions):
        """A repository with the files of PLACES, each naming the version versions gives it. Returns its
        path."""
        return self.tracked_repo(
            {
                PR_CHECKS: f"steps:\n  - run: pipx install clang-format=={versions[PR_CHECKS]}\n",
                self.HOOK: f'#!/bin/bash\nskip "pipx install clang-format=={versions[self.HOOK]}"\n',
                "CONTRIBUTING.md": f"The Format check uses clang-format {versions['CONTRIBUTING.md']}.\n",
            }
        )

    def test_every_clang_format_version_the_repo_names_is_the_format_jobs(self):
        mentions = version_mentions(self.TOOL, REPO_ROOT)
        # Places beyond the CI install itself, so the test cannot pass on a scan that found only its source.
        self.assertTrue(
            {path for path, _, _ in mentions} - {PR_CHECKS}, f"no clang-format version beyond {PR_CHECKS}"
        )
        report = version_report(self.TOOL, REPO_ROOT)
        if report:
            self.fail(report)

    def test_a_version_changed_in_one_place_is_named_with_its_file_and_line(self):
        for place in [path for path in self.PLACES if path != PR_CHECKS]:
            with self.subTest(place):
                versions = {**dict.fromkeys(self.PLACES, self.SAME), place: self.OTHER}
                lines = self.report_lines(self.make_repo(versions))
                self.assertIn(f"{PR_CHECKS}:2: pipx install clang-format=={self.SAME}", lines[0])
                self.assertEqual(lines[1:], [f"  {place}:{self.PLACES[place]}: clang-format {self.OTHER}"])

    def test_a_changed_ci_install_lists_every_other_place(self):
        versions = {**dict.fromkeys(self.PLACES, self.SAME), PR_CHECKS: self.OTHER}
        lines = self.report_lines(self.make_repo(versions))
        self.assertIn(f"{PR_CHECKS}:2: pipx install clang-format=={self.OTHER}", lines[0])
        others = [path for path in self.PLACES if path != PR_CHECKS]
        expected = [f"  {path}:{self.PLACES[path]}: clang-format {self.SAME}" for path in others]
        self.assertEqual(sorted(lines[1:]), sorted(expected))

    def test_the_ci_install_version_ends_at_its_last_digit(self):
        # A shell line can go on right after the version; the version pin is still the X.Y.Z alone.
        repo = self.make_repo(dict.fromkeys(self.PLACES, self.SAME))
        ci = f"steps:\n  - run: pipx install clang-format=={self.SAME}; true\n"
        (repo / PR_CHECKS).write_text(ci, encoding="utf-8")
        self.assertEqual(version_pin(self.TOOL, repo).version, self.SAME)
        self.assertIsNone(version_report(self.TOOL, repo))


class InstalledClangFormatTests(unittest.TestCase):
    """The clang-format that check_format.sh, the commit hook and the editor hook run (CLANG_FORMAT, else
    clang-format on PATH) is the Format job's. The dev image's is ESP-IDF's esp-clang, so a new ESP-IDF can
    bring another one, and then those may format differently from CI."""

    # Made-up versions, filled in at run time so the pin tests do not read them as versions the repo names.
    # OTHER starts with SAME, so a check that compared only a prefix would pass it.
    SAME, OTHER = "1.2.3", "1.2.30"
    PIN = VersionPin(PR_CHECKS, 7, f"pipx install clang-format=={SAME}", SAME)
    # What --version prints, for a version X.Y.Z, from each build of clang-format the repo meets.
    PRINTED = {
        "pipx": "clang-format version {0}\n",
        "Ubuntu": "Ubuntu clang-format version {0} (1ubuntu1)\n",
        "ESP-IDF": "Espressif clang-format version {0} (https://github.com/espressif/llvm-project.git)\n",
    }

    def test_each_build_at_the_pinned_version_passes(self):
        for build, printed in self.PRINTED.items():
            with self.subTest(build):
                report = installed_clang_format_report("/bin/cf", printed.format(self.SAME), self.PIN)
                self.assertIsNone(report)

    def test_another_version_is_named_with_the_pins_file_and_line(self):
        for build, printed in self.PRINTED.items():
            with self.subTest(build):
                report = installed_clang_format_report("/bin/cf", printed.format(self.OTHER), self.PIN)
                self.assertIsNotNone(report)
                found = f"/bin/cf is clang-format {self.OTHER}, but the Format job installs {self.SAME}"
                self.assertIn(found, report)
                self.assertIn(f"({PR_CHECKS}:7: pipx install clang-format=={self.SAME})", report)

    def test_a_version_that_cannot_be_read_fails(self):
        report = installed_clang_format_report("/bin/cf", f"LLVM version {self.SAME}\n", self.PIN)
        self.assertIsNotNone(report)
        self.assertIn("/bin/cf is clang-format of an unknown version", report)

    @unittest.skipUnless(
        REQUIRE_CLANG_FORMAT,
        "checked only with REQUIRE_CLANG_FORMAT=1, which the Script tests PR check sets in the dev image: "
        "another host may have another clang-format, or none",
    )
    def test_the_installed_clang_format_is_the_format_jobs(self):
        binary = os.environ.get("CLANG_FORMAT", "clang-format")
        path = shutil.which(binary)
        self.assertIsNotNone(path, f"{binary} is not installed")
        printed = subprocess.run([path, "--version"], check=True, capture_output=True, text=True).stdout
        report = installed_clang_format_report(path, printed, version_pin("clang-format"))
        if report:
            self.fail(report)


if __name__ == "__main__":
    unittest.main()
