"""Tests for scripts/checks/check_format.sh: the format check of C, C++ and Python files, and its --fix.

Each test builds a small git repository with a copy of the script, the repo's ruff.toml and the given files,
runs the script there the way CI does, and reads its exit code, its report and the files afterwards.

The Python tests need ruff and skip without it. The Script tests PR check sets REQUIRE_RUFF=1, which turns a
missing ruff into a failure there, so there they always run: the dev image has ruff.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import os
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
        self.assertIn("ruff==0.17.6", result.stderr)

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


if __name__ == "__main__":
    unittest.main()
