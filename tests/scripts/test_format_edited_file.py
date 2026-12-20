"""Tests for .claude/hooks/format_edited_file.py: the Claude Code hook that formats a file an agent edited.

Each test makes a project folder with the repo's ruff.toml and .clang-format, runs the hook with the hook's
JSON on stdin and CLAUDE_PROJECT_DIR set, the way Claude Code does, and reads the file afterwards.

The Python tests need ruff and skip without it. The Script tests PR check sets REQUIRE_RUFF=1, which turns a
missing ruff into a failure there, so there they always run: the dev image has ruff. The C tests need
clang-format, and REQUIRE_CLANG_FORMAT=1 does the same for it.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK = REPO_ROOT / ".claude" / "hooks" / "format_edited_file.py"

needs_ruff = unittest.skipIf(
    shutil.which("ruff") is None and os.environ.get("REQUIRE_RUFF") != "1",
    "ruff is not installed (the Script tests PR check sets REQUIRE_RUFF=1 and fails instead)",
)
needs_clang_format = unittest.skipIf(
    shutil.which("clang-format") is None and os.environ.get("REQUIRE_CLANG_FORMAT") != "1",
    "clang-format is not installed (the Script tests PR check sets REQUIRE_CLANG_FORMAT=1 and fails instead)",
)

UNFORMATTED = "x = {  'a':1,'b':2 }\n"
FORMATTED = 'x = {"a": 1, "b": 2}\n'
C_UNFORMATTED = "int   main( ) {return 0;}\n"
# 101 characters: ruff's default line length of 88 would wrap it, the repo's 110 does not.
LONG_LINE = "total = " + " + ".join(f"operand_{n}" for n in range(1, 9)) + "\n"


class FormatEditedFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # resolve(): the hook resolves paths, and a temp folder may sit behind a link.
        self.project = Path(tmp.name).resolve()
        for config in ("ruff.toml", ".clang-format"):
            shutil.copy(REPO_ROOT / config, self.project / config)

    def write(self, rel, text):
        path = self.project / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_hook(self, file_path, env=None, stdin=None):
        event = json.dumps({"tool_input": {"file_path": str(file_path)}}) if stdin is None else stdin
        return subprocess.run(
            [sys.executable, str(HOOK)],
            input=event,
            capture_output=True,
            text=True,
            cwd=self.project,
            env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.project), **(env or {})},
        )

    @needs_ruff
    def test_a_python_file_is_formatted_in_place(self):
        path = self.write("scripts/tool.py", UNFORMATTED)
        result = self.run_hook(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_text(), FORMATTED)
        self.assertEqual(result.stdout + result.stderr, "")

    @needs_ruff
    def test_a_relative_path_is_taken_from_the_project(self):
        path = self.write("scripts/tool.py", UNFORMATTED)
        self.run_hook("scripts/tool.py")
        self.assertEqual(path.read_text(), FORMATTED)

    @needs_ruff
    def test_the_line_length_of_ruff_toml_decides_the_wrapping(self):
        path = self.write("tool.py", UNFORMATTED + LONG_LINE)
        self.run_hook(path)
        self.assertEqual(path.read_text(), FORMATTED + LONG_LINE)

    @needs_ruff
    def test_a_python_file_under_managed_components_is_left_alone(self):
        path = self.write("managed_components/dep/dep.py", UNFORMATTED)
        self.run_hook(path)
        self.assertEqual(path.read_text(), UNFORMATTED)

    @needs_ruff
    def test_a_python_file_outside_the_project_is_left_alone(self):
        with tempfile.TemporaryDirectory() as other:
            path = Path(other) / "tool.py"
            path.write_text(UNFORMATTED)
            self.run_hook(path)
            self.assertEqual(path.read_text(), UNFORMATTED)

    def test_a_missing_ruff_is_silent_and_leaves_the_file(self):
        path = self.write("tool.py", UNFORMATTED)
        result = self.run_hook(path, env={"RUFF": "no-such-ruff"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout + result.stderr, "")
        self.assertEqual(path.read_text(), UNFORMATTED)

    def test_a_python_file_that_does_not_parse_is_left_alone_and_the_hook_is_silent(self):
        path = self.write("tool.py", "def broken(:\n")
        result = self.run_hook(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout + result.stderr, "")
        self.assertEqual(path.read_text(), "def broken(:\n")

    def test_other_files_are_left_alone(self):
        path = self.write("notes.md", "#   Title\n")
        self.run_hook(path)
        self.assertEqual(path.read_text(), "#   Title\n")

    def test_input_that_is_not_json_does_nothing(self):
        result = self.run_hook("tool.py", stdin="not json")
        self.assertEqual(result.returncode, 0)

    @needs_clang_format
    def test_a_c_file_is_still_formatted_and_needs_no_ruff(self):
        path = self.write("main/main.c", C_UNFORMATTED)
        result = self.run_hook(path, env={"RUFF": "no-such-ruff"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(path.read_text(), C_UNFORMATTED)


if __name__ == "__main__":
    unittest.main()
