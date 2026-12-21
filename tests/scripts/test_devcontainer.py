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
# The VS Code language IDs of C and C++ files.
C_LANGUAGES = ("c", "cpp")


def read_devcontainer():
    return json.loads(code_nav.strip_jsonc((REPO_ROOT / code_nav.DEVCONTAINER).read_text()))


def values_for_language(settings, language, key):
    """The values of a setting that VS Code may apply to the files of one language.

    A block of the language's own wins, then a block of several languages that names it ("[c][cpp]"), then
    the value set for every language (code.visualstudio.com/docs/configure/settings, "Multiple
    language-specific editor settings"). Which of several such blocks VS Code takes is not modelled: all of
    them are returned, so a test holds each to its rule.
    """
    own = settings.get(f"[{language}]", {})
    if key in own:
        return [own[key]]
    shared = [
        block[key]
        for name, block in settings.items()
        if re.fullmatch(r"(\[[^\]]+\]){2,}", name) and f"[{language}]" in name and key in block
    ]
    return shared or [settings.get(key)]


def assert_formatted_on_save(test, settings, language):
    """Fails the test unless saving a file of the language formats all of it.

    VS Code's format on save skips an auto save after a delay, and any mode but "file" formats only the lines
    changed since the last commit (microsoft/vscode, src/vs/workbench/contrib/codeEditor/browser/
    saveParticipants.ts, FormatOnSaveParticipant).
    """
    for on_save in values_for_language(settings, language, "editor.formatOnSave"):
        test.assertIs(on_save, True)
    for mode in values_for_language(settings, language, "editor.formatOnSaveMode"):
        test.assertIn(mode, (None, "file"), "format on save formats only the changed lines")
    for auto_save in values_for_language(settings, language, "files.autoSave"):
        test.assertNotEqual(auto_save, "afterDelay", "an auto save after a delay is not formatted")


class PythonFormatOnSaveTest(unittest.TestCase):
    """Saving a Python file in the dev container formats it as ./scripts/checks/check_format.sh --fix does."""

    def setUp(self):
        self.vscode = read_devcontainer()["customizations"]["vscode"]
        self.settings = self.vscode["settings"]

    def test_the_ruff_extension_is_installed_in_the_dev_container(self):
        self.assertIn(RUFF_EXTENSION, self.vscode["extensions"])

    def test_ruff_is_the_default_formatter_of_python_files(self):
        for default in values_for_language(self.settings, "python", "editor.defaultFormatter"):
            self.assertEqual(default, RUFF_EXTENSION)

    def test_python_files_are_formatted_on_save(self):
        assert_formatted_on_save(self, self.settings, "python")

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

    def test_clang_format_takes_its_style_from_the_repos_clang_format(self):
        # "file", the default, loads the nearest .clang-format of the file's folder or a parent, as the Format
        # check does; a style name does not, file:<path> loads one named file instead, and
        # C_Cpp.clang_format_sortIncludes overrides its SortIncludes (vscode-cpptools,
        # Extension/package.nls.json).
        self.assertEqual(self.settings.get("C_Cpp.clang_format_style", "file"), "file")
        self.assertIsNone(self.settings.get("C_Cpp.clang_format_sortIncludes"))

    def test_c_and_cpp_files_are_formatted_on_save(self):
        for language in C_LANGUAGES:
            with self.subTest(language=language):
                assert_formatted_on_save(self, self.settings, language)

    def test_the_cpp_extension_is_the_default_formatter_of_c_and_cpp_files(self):
        # With no default named and a second extension that formats C or C++ installed, VS Code formats
        # neither on save (microsoft/vscode, src/vs/workbench/contrib/format/browser/formatActionsMultiple.ts,
        # DefaultFormatter).
        for language in C_LANGUAGES:
            with self.subTest(language=language):
                for default in values_for_language(self.settings, language, "editor.defaultFormatter"):
                    self.assertEqual(default, CPPTOOLS_EXTENSION)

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
