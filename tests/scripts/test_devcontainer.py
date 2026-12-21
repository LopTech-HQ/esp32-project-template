"""Tests for .devcontainer/devcontainer.json: the editor settings the dev container gives VS Code.

The file is read the way scripts/dev/code_nav.py reads it, as JSON with comments. No editor runs here: a
person opening the dev container sees the settings work, these tests keep them set.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import json
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "dev"))

import code_nav  # noqa: E402

# The ruff extension's ID on the VS Code Marketplace (docs.astral.sh/ruff/editors/setup/, "VS Code").
RUFF_EXTENSION = "charliermarsh.ruff"
# The C/C++ extension's ID: its publisher and name (vscode-cpptools, Extension/package.json).
CPPTOOLS_EXTENSION = "ms-vscode.cpptools"


def read_devcontainer():
    return json.loads(code_nav.strip_jsonc((REPO_ROOT / code_nav.DEVCONTAINER).read_text()))


class PythonFormatOnSaveTest(unittest.TestCase):
    """Saving a Python file in the dev container formats it as ./scripts/checks/check_format.sh --fix does."""

    def setUp(self):
        self.vscode = read_devcontainer()["customizations"]["vscode"]
        self.settings = self.vscode["settings"]

    def test_the_ruff_extension_is_installed_in_the_dev_container(self):
        self.assertIn(RUFF_EXTENSION, self.vscode["extensions"])

    def test_ruff_is_the_default_formatter_of_python_files(self):
        self.assertEqual(self.settings.get("[python]", {}).get("editor.defaultFormatter"), RUFF_EXTENSION)

    def test_python_files_are_formatted_on_save(self):
        # Format on save is on for the workspace; a [python] value would override it.
        python = self.settings.get("[python]", {})
        self.assertIs(python.get("editor.formatOnSave", self.settings.get("editor.formatOnSave")), True)

    def test_the_extension_runs_the_ruff_the_dev_image_pins_not_its_bundled_one(self):
        # The Dockerfile installs the pinned ruff and links it onto PATH. ruff.path wins over the extension's
        # importStrategy, and its first entry that exists is used (docs.astral.sh/ruff/editors/settings/,
        # "path"), so that link comes first.
        dockerfile = (REPO_ROOT / ".devcontainer" / "Dockerfile").read_text()
        link = re.search(r"\bln -s\w* \S+ (\S+/ruff)\b", dockerfile)
        self.assertIsNotNone(link, "the Dockerfile no longer links ruff onto PATH")
        self.assertEqual(self.settings.get("ruff.path", [None])[0], link.group(1))


class CppFormatOnSaveTest(unittest.TestCase):
    """Saving a C or C++ file in the dev container formats it as scripts/checks/check_format.sh --fix does."""

    def setUp(self):
        self.vscode = read_devcontainer()["customizations"]["vscode"]
        self.settings = self.vscode["settings"]

    def test_the_cpp_extension_is_installed_in_the_dev_container(self):
        self.assertIn(CPPTOOLS_EXTENSION, self.vscode["extensions"])

    def test_the_extension_formats_with_clang_format(self):
        # vcFormat formats with the Visual C++ engine, and the default does too when an .editorconfig with C++
        # settings is nearer the file (vscode-cpptools, Extension/package.nls.json, "C_Cpp.formatting").
        self.assertEqual(self.settings.get("C_Cpp.formatting"), "clangFormat")

    def test_c_and_cpp_files_are_formatted_on_save(self):
        # Format on save is on for the workspace; a [c] or [cpp] value would override it.
        for language in ("[c]", "[cpp]"):
            with self.subTest(language=language):
                on_save = self.settings.get(language, {}).get(
                    "editor.formatOnSave", self.settings.get("editor.formatOnSave")
                )
                self.assertIs(on_save, True)

    def test_no_other_formatter_is_the_default_of_c_and_cpp_files(self):
        # The dev container names none, so the C/C++ extension formats C and C++. Another extension named as
        # the default formatter, for [c], [cpp] or every language, would format them on save instead.
        for language in ("[c]", "[cpp]"):
            with self.subTest(language=language):
                default = self.settings.get(language, {}).get(
                    "editor.defaultFormatter", self.settings.get("editor.defaultFormatter")
                )
                self.assertIn(default, (None, CPPTOOLS_EXTENSION))

    def test_the_extension_runs_the_clang_format_the_dev_image_links_not_its_bundled_one(self):
        # The Dockerfile links ESP-IDF's esp-clang clang-format onto PATH. Without C_Cpp.clang_format_path the
        # C/C++ extension takes the one on PATH "unless the version bundled with the extension is newer"
        # (vscode-cpptools, Extension/package.nls.json), so the setting names that link.
        dockerfile = (REPO_ROOT / ".devcontainer" / "Dockerfile").read_text()
        link = re.search(r"\bln -s\w* \S+ (\S+/clang-format)\b", dockerfile)
        self.assertIsNotNone(link, "the Dockerfile no longer links clang-format onto PATH")
        self.assertEqual(self.settings.get("C_Cpp.clang_format_path"), link.group(1))


if __name__ == "__main__":
    unittest.main()
