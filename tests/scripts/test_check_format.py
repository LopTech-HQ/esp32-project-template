"""Tests for scripts/checks/check_format.sh: the format check of C, C++ and Python files, and its --fix.

Each test builds a small git repository with a copy of the script, the repo's ruff.toml and the given files,
runs the script there the way CI does, and reads its exit code, its report and the files afterwards.

The Python tests need ruff and skip without it. The Script tests PR check sets REQUIRE_RUFF=1, which turns a
missing ruff into a failure there, so there they always run: the dev image has ruff.

The ruff pin tests keep every ruff version the repo names equal to the dev image's: CI's installs, the install
hints and the prose, so a bump that misses one place fails and names it.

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

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_format.sh"

# REQUIRE_RUFF=1, set by the Script tests PR check, turns a missing ruff into failures, never skips.
needs_ruff = unittest.skipIf(
    shutil.which("ruff") is None and os.environ.get("REQUIRE_RUFF") != "1",
    "ruff is not installed (the Script tests PR check sets REQUIRE_RUFF=1 and fails instead)",
)
needs_clang_format = unittest.skipIf(shutil.which("clang-format") is None, "clang-format is not installed")

# Misformatted, and what ruff format makes of it.
UNFORMATTED = "x = {  'a':1,'b':2 }\n"
FORMATTED = 'x = {"a": 1, "b": 2}\n'
# 101 characters: ruff's default line length of 88 would wrap it, the repo's 110 does not.
LONG_LINE = "total = " + " + ".join(f"operand_{n}" for n in range(1, 9)) + "\n"

C_UNFORMATTED = "int   main( ) {return 0;}\n"

DOCKERFILE = ".devcontainer/Dockerfile"
PR_CHECKS = ".github/workflows/pr_checks.yml"
# The one source of the ruff version: the dev image's ARG. Its install line, ruff==${RUFF_VERSION}, names no
# version.
RUFF_PIN = re.compile(r"^ARG RUFF_VERSION=(\S+)$", re.MULTILINE)
# A named ruff version, in any case: an install pin (ruff==<version>) or prose (ruff <version>).
RUFF_MENTION = re.compile(r"\bruff(?:==| )(\d+\.\d+\.\d+)", re.IGNORECASE)


def dev_image_ruff_pin(root=REPO_ROOT):
    """The line number and the version of the one ARG RUFF_VERSION line in root's dev image Dockerfile."""
    text = (root / DOCKERFILE).read_text(encoding="utf-8")
    pins = [(text.count("\n", 0, match.start()) + 1, match.group(1)) for match in RUFF_PIN.finditer(text)]
    if len(pins) != 1:
        raise AssertionError(f"{DOCKERFILE}: expected one ARG RUFF_VERSION=<version> line, found {len(pins)}")
    return pins[0]


def ruff_mentions(root):
    """(path, line, version) for each ruff version named in the files git tracks under root."""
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
            mentions.extend((rel, number, match.group(1)) for match in RUFF_MENTION.finditer(line))
    return mentions


def ruff_pin_report(root):
    """None when every ruff version named under root is the dev image's, else a message that names each one
    that differs, with its file and line, so one run lists every place a bump has to change."""
    line, version = dev_image_ruff_pin(root)
    differing = [(path, number, found) for path, number, found in ruff_mentions(root) if found != version]
    if not differing:
        return None
    return "\n".join(
        [f"ruff versions differ from the dev image's ({DOCKERFILE}:{line}: ARG RUFF_VERSION={version}):"]
        + [f"  {path}:{number}: ruff {found}" for path, number, found in differing]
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
        _, version = dev_image_ruff_pin()
        self.assertIn(f"ruff=={version}", result.stderr)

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


class RuffPinTests(unittest.TestCase):
    """The ruff of the dev image, which the commit hook and the editor run, is the ruff of the Format and Lint
    checks and of every install hint and mention in the docs: other versions format some code differently."""

    # A small repo naming ruff in each kind of place the real one does, and the line of each place's version.
    PLACES = {DOCKERFILE: 2, PR_CHECKS: 2, "scripts/lint.sh": 1, "CONTRIBUTING.md": 3}
    SAME, OTHER = "1.2.3", "1.2.4"

    def make_repo(self, versions, extra=None):
        """A new git repository with the files of PLACES, each naming the version versions gives it, and the
        files of extra ({path: text}), all tracked. Returns its path."""
        files = {
            DOCKERFILE: (
                f"FROM base\nARG RUFF_VERSION={versions[DOCKERFILE]}\n"
                'RUN pip install "ruff==${RUFF_VERSION}"\n'
            ),
            PR_CHECKS: f"steps:\n  - run: pipx install ruff=={versions[PR_CHECKS]}\n",
            "scripts/lint.sh": f'echo "Install: pipx install ruff=={versions["scripts/lint.sh"]}"\n',
            "CONTRIBUTING.md": f"# Contributing\n\nFormat uses ruff {versions['CONTRIBUTING.md']}.\n",
            **(extra or {}),
        }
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
        report = ruff_pin_report(repo)
        self.assertIsNotNone(report, "no ruff version was reported as differing")
        return report.splitlines()

    def test_every_ruff_version_the_repo_names_is_the_dev_images(self):
        mentions = ruff_mentions(REPO_ROOT)
        # The CI installs are among them, so the test cannot pass on a scan that found nothing.
        self.assertIn(
            PR_CHECKS, {path for path, _, _ in mentions}, f"no ruff==<version> found in {PR_CHECKS}"
        )
        report = ruff_pin_report(REPO_ROOT)
        if report:
            self.fail(report)

    def test_the_same_version_everywhere_passes(self):
        self.assertIsNone(ruff_pin_report(self.make_repo(dict.fromkeys(self.PLACES, self.SAME))))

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


if __name__ == "__main__":
    unittest.main()
