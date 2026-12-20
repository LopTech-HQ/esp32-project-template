"""Tests for scripts/project_identity.py (sets the project's name, starting version and code owners).

Each test writes the identity files, as the template ships them, into a temporary folder and runs the script
there. No test writes to this checkout's own files; one reads them, to check that the script still finds
every field in them.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import datetime
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_release_version  # noqa: E402
import project_identity  # noqa: E402

# The identity files as the template ships them, cut to the lines around each placeholder.
TEMPLATE_FILES = {
    "CMakeLists.txt": (
        "cmake_minimum_required(VERSION 3.16)\n"
        "include($ENV{IDF_PATH}/tools/cmake/project.cmake)\n"
        "\n"
        "project(Project)\n"
        "\n"
        "if(PROJECT_RELEASE_BUILD)\n"
        "endif()\n"
    ),
    "README.md": (
        "# Project\n"
        "\n"
        "This is a template for ESP32 based projects.\n"
        "\n"
        "## Start a New Project\n"
        "\n"
        "# Development Environment Setup\n"
    ),
    "docs/requirements.md": (
        "# Software Requirements\n"
        "\n"
        "| Field    | Value            |\n"
        "| -------- | ---------------- |\n"
        "| Project  | `<project name>` |\n"
        "| Revision | 1.2              |\n"
        "| Date     | 2026-12-05       |\n"
        "| Status   | Draft            |\n"
        "\n"
        "This is the single source of truth for what the firmware does.\n"
        "\n"
        "| Version | Date       | Issue | Summary                                   |\n"
        "| ------- | ---------- | ----- | ----------------------------------------- |\n"
        "| 1.2     | 2026-12-05 | #11   | Release ZIPs use the standard flash files |\n"
        "| 1.1     | 2026-12-04 | #7    | Release builds encrypt NVS                |\n"
        "| 1.0     | YYYY-MM-DD | -     | Initial requirements baseline             |\n"
        "\n"
        "## 1. Purpose and Scope\n"
    ),
    "CHANGELOG.md": (
        "# Changelog\n"
        "\n"
        "All notable changes to this firmware are recorded here. The format follows\n"
        "[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).\n"
        "\n"
        "## [Unreleased]\n"
    ),
    "version.txt": "0.0.0\n",
}

CHANGELOG_INTRO = TEMPLATE_FILES["CHANGELOG.md"].split("## [Unreleased]")[0]

# The day every test runs on, unless it sets another: the requirements history starts on the day of the run.
TODAY = datetime.date(2030, 5, 17)


class IdentityTestCase(unittest.TestCase):
    def setUp(self):
        self.set_today(TODAY)

    def set_today(self, day):
        """Makes the script see day as today, for the rest of the test."""
        patcher = mock.patch.object(project_identity, "today", return_value=day)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_project(self, files=None):
        """Writes the identity files into a new temporary folder and returns it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for path, text in (TEMPLATE_FILES if files is None else files).items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return root

    def run_script(self, root, *args):
        """Runs the script on root and returns its exit code, stdout and stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = project_identity.main([*args[:1], "--repo", str(root), *args[1:]])
        return code, out.getvalue(), err.getvalue()

    def read(self, root, path):
        return (root / path).read_text(encoding="utf-8")

    def snapshot(self, root):
        """Every file under root and its content."""
        return {str(path.relative_to(root)): path.read_text(encoding="utf-8")
                for path in sorted(root.rglob("*")) if path.is_file()}


class ShowTests(IdentityTestCase):
    def test_shows_the_placeholders_of_a_fresh_copy(self):
        root = self.make_project()

        code, out, err = self.run_script(root, "show")

        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), [
            "CMakeLists.txt: project(Project) (placeholder)",
            "README.md: # Project (placeholder)",
            'README.md: "This is a template for ESP32 based projects." (placeholder)',
            "docs/requirements.md: Project `<project name>` (placeholder)",
            "docs/requirements.md: the template's changelog (placeholder)",
            "CHANGELOG.md: an empty [Unreleased] (placeholder)",
            "version.txt: 0.0.0 (placeholder)",
            ".github/CODEOWNERS: no file (placeholder)",
        ])

    def test_shows_the_identity_once_set(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--start-version", "0.1.0",
                                         "--owner", "alice", "--description", "A smart plug.")[0], 0)

        code, out, err = self.run_script(root, "show")

        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), [
            "CMakeLists.txt: project(smart_plug)",
            "README.md: # smart_plug",
            'README.md: "A smart plug."',
            "docs/requirements.md: Project `smart_plug`",
            "docs/requirements.md: the changelog from 1.0 on 2030-05-17",
            "CHANGELOG.md: the entry for `smart_plug`",
            "version.txt: 0.1.0",
            ".github/CODEOWNERS: * @alice",
        ])

    def test_reads_every_field_of_this_checkout(self):
        # The template's own files hold the placeholders, a project's hold its identity: both read cleanly.
        paths = ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt",
                 ".github/CODEOWNERS")
        root = self.make_project({path: (REPO_ROOT / path).read_text(encoding="utf-8")
                                  for path in paths if (REPO_ROOT / path).is_file()})

        code, out, err = self.run_script(root, "show")

        self.assertEqual(code, 0, err)
        self.assertEqual([line.split(":", 1)[0] for line in out.splitlines()], [
            "CMakeLists.txt", "README.md", "README.md", "docs/requirements.md", "docs/requirements.md",
            "CHANGELOG.md", "version.txt", ".github/CODEOWNERS"])


class DryRunTests(IdentityTestCase):
    def test_a_dry_run_lists_every_change_and_writes_nothing(self):
        root = self.make_project()
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--start-version", "0.1.0",
                                         "--owner", "alice", "--description", "A smart plug.", "--dry-run")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.snapshot(root), before)
        self.assertEqual(out.splitlines(), [
            "Would set: CMakeLists.txt: project(smart_plug)",
            "Would set: README.md: # smart_plug",
            'Would set: README.md: "A smart plug."',
            "Would set: docs/requirements.md: Project `smart_plug`",
            "Would set: docs/requirements.md: the changelog from 1.0 on 2030-05-17",
            "Would set: CHANGELOG.md: the entry for `smart_plug`",
            "Would set: version.txt: 0.1.0",
            "Would set: .github/CODEOWNERS: * @alice",
        ])


class SecondRunTests(IdentityTestCase):
    def test_a_second_run_with_the_same_values_changes_nothing(self):
        root = self.make_project()
        args = ["set", "smart_plug", "--start-version", "1.4.0", "--owner", "alice", "--description",
                "A smart plug."]
        self.assertEqual(self.run_script(root, *args)[0], 0)
        after_first = self.snapshot(root)

        code, out, err = self.run_script(root, *args)

        self.assertEqual(code, 0, err)
        self.assertEqual(self.snapshot(root), after_first)
        for path in ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt",
                     ".github/CODEOWNERS"):
            self.assertIn(f"Already set: {path}", out)
        self.assertIn('Already set: README.md: "A smart plug."', out)
        self.assertIn("Already set: docs/requirements.md: the changelog from 1.0 on 2030-05-17", out)

    def test_a_second_run_with_other_values_is_refused_and_changes_nothing(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--start-version", "1.4.0",
                                         "--owner", "alice")[0], 0)
        after_first = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_lamp", "--start-version", "0.1.0",
                                         "--owner", "bob")

        self.assertEqual(code, 1, out + err)
        self.assertEqual(self.snapshot(root), after_first)
        for path in ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt",
                     ".github/CODEOWNERS"):
            self.assertIn(path, err)
        self.assertIn("project(smart_plug)", err)

    def test_a_second_run_on_a_later_day_leaves_the_requirements_history(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug")[0], 0)
        after_first = self.snapshot(root)
        self.set_today(datetime.date(2031, 1, 4))

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.snapshot(root), after_first)
        self.assertIn("Already set: docs/requirements.md: the changelog from 1.0 on 2030-05-17", out)

    def test_rows_the_project_adds_to_its_requirements_history_keep_it_set(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug")[0], 0)
        path = root / "docs/requirements.md"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "| 1.0     | 2030-05-17 |", "| 1.1     | 2031-01-04 | #3    | Sleep after a minute idle     |\n"
            "| 1.0     | 2030-05-17 |").replace("| Revision | 1.0 ", "| Revision | 1.1 "), encoding="utf-8")
        before = self.snapshot(root)
        self.set_today(datetime.date(2031, 1, 5))

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "alice")

        self.assertEqual(code, 0, out + err)
        self.assertIn("Already set: docs/requirements.md: the changelog from 1.0 on 2030-05-17", out)
        self.assertEqual(self.read(root, "docs/requirements.md"), before["docs/requirements.md"])

    def test_a_requirements_baseline_with_another_date_refuses_the_run(self):
        requirements = TEMPLATE_FILES["docs/requirements.md"].replace("| YYYY-MM-DD |", "| TBD        |")
        root = self.make_project(dict(TEMPLATE_FILES, **{"docs/requirements.md": requirements}))
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 1, out + err)
        self.assertIn("docs/requirements.md holds a 1.0 changelog row dated TBD, not the changelog from 1.0 "
                      "on 2030-05-17", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_run_after_a_partial_one_sets_the_rest(self):
        readme = TEMPLATE_FILES["README.md"].replace("# Project", "# smart_plug")
        files = dict(TEMPLATE_FILES, **{"README.md": readme})
        root = self.make_project(files)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertIn("Already set: README.md", out)
        self.assertIn("project(smart_plug)", self.read(root, "CMakeLists.txt"))

    def test_one_field_with_another_value_refuses_the_whole_run(self):
        readme = TEMPLATE_FILES["README.md"].replace("# Project", "# Garden")
        files = dict(TEMPLATE_FILES, **{"README.md": readme})
        root = self.make_project(files)
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 1, out + err)
        self.assertIn("README.md holds # Garden", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_readme_description_of_its_own_refuses_another_one(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")[0], 0)
        path = root / "README.md"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("A smart plug.", "A plug that measures power."), encoding="utf-8")
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")

        self.assertEqual(code, 1, out + err)
        self.assertIn('README.md holds "A plug that measures power.", not "A smart plug."', err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_run_without_a_description_leaves_a_refined_one(self):
        # /new-project's description is only a start: the user refines it in the README.
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")[0], 0)
        path = root / "README.md"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "A smart plug.", "A smart plug that measures\nthe power it switches."), encoding="utf-8")
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_readme_without_a_description_line_refuses_one(self):
        readme = TEMPLATE_FILES["README.md"].replace("This is a template for ESP32 based projects.\n\n", "")
        root = self.make_project(dict(TEMPLATE_FILES, **{"README.md": readme}))
        before = self.snapshot(root)

        shown = self.run_script(root, "show")
        code, out, err = self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")

        self.assertEqual(shown[0], 0, shown[2])
        self.assertIn("README.md: no description line under the title\n", shown[1])
        self.assertEqual(code, 1, out + err)
        self.assertIn('README.md holds no description line under the title, not "A smart plug."', err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_changelog_with_entries_of_its_own_refuses_the_run(self):
        changelog = TEMPLATE_FILES["CHANGELOG.md"] + "\n### Fixed\n\n- A crash at boot.\n"
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 1, out + err)
        self.assertIn("CHANGELOG.md holds [Unreleased] with entries of its own", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_changelog_with_only_empty_category_headings_counts_as_empty(self):
        changelog = TEMPLATE_FILES["CHANGELOG.md"] + "\n### Fixed\n\n## [0.1.0] - 2026-12-01\n"
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, "CHANGELOG.md"), CHANGELOG_INTRO + (
            "## [Unreleased]\n"
            "\n"
            "### Added\n"
            "\n"
            "- `smart_plug`, a firmware project made from the ESP32 project template.\n"
            "\n"
            "### Fixed\n"
            "\n"
            "## [0.1.0] - 2026-12-01\n"))

    def test_an_empty_added_heading_takes_the_entry(self):
        changelog = TEMPLATE_FILES["CHANGELOG.md"] + "\n### Added\n\n### Fixed\n"
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, "CHANGELOG.md"), CHANGELOG_INTRO + (
            "## [Unreleased]\n"
            "\n"
            "### Added\n"
            "\n"
            "- `smart_plug`, a firmware project made from the ESP32 project template.\n"
            "\n"
            "### Fixed\n"))

    def test_an_unreleased_heading_spelled_another_way_takes_the_entry(self):
        # The release check reads "## [ unreleased ]" as [Unreleased] too.
        changelog = TEMPLATE_FILES["CHANGELOG.md"].replace("## [Unreleased]", "## [ unreleased ]")
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.read(root, "CHANGELOG.md").endswith(
            "## [ unreleased ]\n\n### Added\n\n"
            "- `smart_plug`, a firmware project made from the ESP32 project template.\n"))

    def test_a_readme_that_is_only_its_title_takes_the_name(self):
        root = self.make_project(dict(TEMPLATE_FILES, **{"README.md": "# Project"}))

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(root, "README.md"), "# smart_plug")

    def test_a_run_without_a_start_version_leaves_version_txt_as_it_is(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--start-version", "0.3.0")[0], 0)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(root, "version.txt"), "0.3.0\n")

    def test_the_same_owners_in_another_order_or_case_count_as_already_set(self):
        root = self.make_project()
        first = self.run_script(root, "set", "smart_plug", "--owner", "alice", "--owner", "bob")
        self.assertEqual(first[0], 0)

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "Bob", "--owner", "alice")

        self.assertEqual(code, 0, out + err)
        self.assertIn("Already set: .github/CODEOWNERS", out)

    def test_folder_rules_added_to_codeowners_keep_it_set(self):
        # The file invites them: a folder gets its own owners from a line below the * rule.
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--owner", "alice")[0], 0)
        path = root / ".github/CODEOWNERS"
        path.write_text(path.read_text(encoding="utf-8") + "/components/ @bob\n", encoding="utf-8")
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "alice")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.snapshot(root), before)

    def test_codeowners_with_other_owners_of_everything_refuses_the_run(self):
        root = self.make_project(dict(TEMPLATE_FILES, **{".github/CODEOWNERS": "/docs/ @carol\n* @dave\n"}))
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "alice")

        self.assertEqual(code, 1, out + err)
        self.assertIn(".github/CODEOWNERS holds * @dave, not * @alice", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_run_without_owners_leaves_codeowners_as_it_is(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--owner", "alice")[0], 0)
        codeowners = self.read(root, ".github/CODEOWNERS")

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, ".github/CODEOWNERS"), codeowners)


class NotATemplateCopyTests(IdentityTestCase):
    def assert_setup_error(self, files, message):
        root = self.make_project(files)
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--start-version", "0.1.0",
                                         "--owner", "alice")

        self.assertEqual(code, 2, out + err)
        self.assertIn(message, err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_missing_file_stops_before_anything_is_written(self):
        for path in ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt"):
            with self.subTest(path=path):
                files = {name: text for name, text in TEMPLATE_FILES.items() if name != path}
                self.assert_setup_error(files, f"{path} not found")

    def test_a_missing_placeholder_line_stops_before_anything_is_written(self):
        broken = {
            "CMakeLists.txt": ("cmake_minimum_required(VERSION 3.16)\n", "project(<name>)"),
            "README.md": ("Project\n", "# <title>"),
            "docs/requirements.md": ("# Software Requirements\n", "| Project | `<name>` |"),
            "CHANGELOG.md": ("# Changelog\n", "## [Unreleased]"),
        }
        for path, (text, message) in broken.items():
            with self.subTest(path=path):
                self.assert_setup_error(dict(TEMPLATE_FILES, **{path: text}), message)

    def test_requirements_without_their_history_rows_stop_before_anything_is_written(self):
        requirements = TEMPLATE_FILES["docs/requirements.md"]
        broken = {
            "| Revision | <value> |": requirements.replace("| Revision | 1.2              |\n", ""),
            "| Date | <value> |": requirements.replace("| Date     | 2026-12-05       |\n", ""),
            "changelog tables": requirements.replace("| Version | Date ", "| Release | Date "),
            "changelog rows for version 1.0": requirements.replace("| 1.0     | YYYY", "| 0.9     | YYYY"),
        }
        for message, text in broken.items():
            with self.subTest(message=message):
                self.assert_setup_error(dict(TEMPLATE_FILES, **{"docs/requirements.md": text}), message)


class RefusedInputTests(IdentityTestCase):
    def assert_refused(self, args, message):
        root = self.make_project()
        before = self.snapshot(root)

        code, out, err = self.run_script(root, *args)

        self.assertEqual(code, 2, out + err)
        self.assertIn(message, err)
        self.assertEqual(self.snapshot(root), before, "a refused run changed files")

    def test_refuses_a_name_the_build_or_the_docs_cannot_take(self):
        too_long = "a" * 32  # ESP-IDF keeps 31 characters of the name in the image
        for name in ("smart plug", "plug(2)", "plug.v2", "smärt", "`plug`", "[plug]", "-plug", "_plug", "",
                     "plug\n", too_long):
            with self.subTest(name=name):
                self.assert_refused(["set", "--", name], "project name")

    def test_takes_a_name_of_31_characters(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "A" * 30 + "9")

        self.assertEqual(code, 0, err)

    def test_refuses_a_version_the_release_check_would_refuse(self):
        too_long = "1.0.0-" + "a" * 26  # 32 characters
        for version in ("1.0", "v1.0.0", "01.0.0", "1.0.0 ", "1.0.0\n", too_long):
            with self.subTest(version=version):
                self.assert_refused(["set", "smart_plug", "--start-version", version], "version")

    def test_refuses_a_description_that_is_not_one_line_of_text(self):
        # A heading or a comment would not read back as the description; the template's own says nothing new.
        for description in ("", "  ", "Two\nlines", "# A heading", "<!-- a comment -->", "<div>A plug</div>",
                            "```fenced", "~~~fenced", "> A quote", "- A list item", "* A list item",
                            "+ A list item", "1. A list item", "---", "===", "| A | table |",
                            "This is a template for ESP32 based projects."):
            with self.subTest(description=description):
                self.assert_refused(["set", "smart_plug", f"--description={description}"], "description")

    def test_refuses_a_handle_that_is_no_github_user_or_team(self):
        too_long = "a" * 40  # GitHub user names have at most 39 characters
        for handle in ("two words", "-alice", "alice-", "al--ice", "alice@example.com", "org/", "org/team/x",
                       "@", too_long):
            with self.subTest(handle=handle):
                self.assert_refused(["set", "smart_plug", "--owner", "bob", f"--owner={handle}"], "handle")


class SetTests(IdentityTestCase):
    def test_sets_every_field_of_this_checkout(self):
        # This checkout's own history and description, whatever rows the template has by now, all reset.
        paths = ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt",
                 ".github/CODEOWNERS")
        root = self.make_project({path: (REPO_ROOT / path).read_text(encoding="utf-8")
                                  for path in paths if (REPO_ROOT / path).is_file()})

        code, out, err = self.run_script(root, "show")

        self.assertEqual(code, 0, err)
        self.assertEqual([line.split(":", 1)[0] for line in out.splitlines()], [
            "CMakeLists.txt", "README.md", "README.md", "docs/requirements.md", "docs/requirements.md",
            "CHANGELOG.md", "version.txt", ".github/CODEOWNERS"])


class DryRunTests(IdentityTestCase):
    def test_a_dry_run_lists_every_change_and_writes_nothing(self):
        root = self.make_project()
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--start-version", "0.1.0",
                                         "--owner", "alice", "--description", "A smart plug.", "--dry-run")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.snapshot(root), before)
        self.assertEqual(out.splitlines(), [
            "Would set: CMakeLists.txt: project(smart_plug)",
            "Would set: README.md: # smart_plug",
            'Would set: README.md: "A smart plug."',
            "Would set: docs/requirements.md: Project `smart_plug`",
            "Would set: docs/requirements.md: the changelog from 1.0 on 2030-05-17",
            "Would set: CHANGELOG.md: the entry for `smart_plug`",
            "Would set: version.txt: 0.1.0",
            "Would set: .github/CODEOWNERS: * @alice",
        ])


class SecondRunTests(IdentityTestCase):
    def test_a_second_run_with_the_same_values_changes_nothing(self):
        root = self.make_project()
        args = ["set", "smart_plug", "--start-version", "1.4.0", "--owner", "alice", "--description",
                "A smart plug."]
        self.assertEqual(self.run_script(root, *args)[0], 0)
        after_first = self.snapshot(root)

        code, out, err = self.run_script(root, *args)

        self.assertEqual(code, 0, err)
        self.assertEqual(self.snapshot(root), after_first)
        for path in ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt",
                     ".github/CODEOWNERS"):
            self.assertIn(f"Already set: {path}", out)
        self.assertIn('Already set: README.md: "A smart plug."', out)
        self.assertIn("Already set: docs/requirements.md: the changelog from 1.0 on 2030-05-17", out)

    def test_a_second_run_with_other_values_is_refused_and_changes_nothing(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--start-version", "1.4.0",
                                         "--owner", "alice")[0], 0)
        after_first = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_lamp", "--start-version", "0.1.0",
                                         "--owner", "bob")

        self.assertEqual(code, 1, out + err)
        self.assertEqual(self.snapshot(root), after_first)
        for path in ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt",
                     ".github/CODEOWNERS"):
            self.assertIn(path, err)
        self.assertIn("project(smart_plug)", err)

    def test_a_second_run_on_a_later_day_leaves_the_requirements_history(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug")[0], 0)
        after_first = self.snapshot(root)
        self.set_today(datetime.date(2031, 1, 4))

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.snapshot(root), after_first)
        self.assertIn("Already set: docs/requirements.md: the changelog from 1.0 on 2030-05-17", out)

    def test_rows_the_project_adds_to_its_requirements_history_keep_it_set(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug")[0], 0)
        path = root / "docs/requirements.md"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "| 1.0     | 2030-05-17 |", "| 1.1     | 2031-01-04 | #3    | Sleep after a minute idle     |\n"
            "| 1.0     | 2030-05-17 |").replace("| Revision | 1.0 ", "| Revision | 1.1 "), encoding="utf-8")
        before = self.snapshot(root)
        self.set_today(datetime.date(2031, 1, 5))

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "alice")

        self.assertEqual(code, 0, out + err)
        self.assertIn("Already set: docs/requirements.md: the changelog from 1.0 on 2030-05-17", out)
        self.assertEqual(self.read(root, "docs/requirements.md"), before["docs/requirements.md"])

    def test_a_requirements_baseline_with_another_date_refuses_the_run(self):
        requirements = TEMPLATE_FILES["docs/requirements.md"].replace("| YYYY-MM-DD |", "| TBD        |")
        root = self.make_project(dict(TEMPLATE_FILES, **{"docs/requirements.md": requirements}))
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 1, out + err)
        self.assertIn("docs/requirements.md holds a 1.0 changelog row dated TBD, not the changelog from 1.0 "
                      "on 2030-05-17", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_run_after_a_partial_one_sets_the_rest(self):
        readme = TEMPLATE_FILES["README.md"].replace("# Project", "# smart_plug")
        files = dict(TEMPLATE_FILES, **{"README.md": readme})
        root = self.make_project(files)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertIn("Already set: README.md", out)
        self.assertIn("project(smart_plug)", self.read(root, "CMakeLists.txt"))

    def test_one_field_with_another_value_refuses_the_whole_run(self):
        readme = TEMPLATE_FILES["README.md"].replace("# Project", "# Garden")
        files = dict(TEMPLATE_FILES, **{"README.md": readme})
        root = self.make_project(files)
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 1, out + err)
        self.assertIn("README.md holds # Garden", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_readme_description_of_its_own_refuses_another_one(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")[0], 0)
        path = root / "README.md"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("A smart plug.", "A plug that measures power."), encoding="utf-8")
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")

        self.assertEqual(code, 1, out + err)
        self.assertIn('README.md holds "A plug that measures power.", not "A smart plug."', err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_run_without_a_description_leaves_a_refined_one(self):
        # /new-project's description is only a start: the user refines it in the README.
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")[0], 0)
        path = root / "README.md"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "A smart plug.", "A smart plug that measures\nthe power it switches."), encoding="utf-8")
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_readme_without_a_description_line_refuses_one(self):
        readme = TEMPLATE_FILES["README.md"].replace("This is a template for ESP32 based projects.\n\n", "")
        root = self.make_project(dict(TEMPLATE_FILES, **{"README.md": readme}))
        before = self.snapshot(root)

        shown = self.run_script(root, "show")
        code, out, err = self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")

        self.assertEqual(shown[0], 0, shown[2])
        self.assertIn("README.md: no description line under the title\n", shown[1])
        self.assertEqual(code, 1, out + err)
        self.assertIn('README.md holds no description line under the title, not "A smart plug."', err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_changelog_with_entries_of_its_own_refuses_the_run(self):
        changelog = TEMPLATE_FILES["CHANGELOG.md"] + "\n### Fixed\n\n- A crash at boot.\n"
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 1, out + err)
        self.assertIn("CHANGELOG.md holds [Unreleased] with entries of its own", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_changelog_with_only_empty_category_headings_counts_as_empty(self):
        changelog = TEMPLATE_FILES["CHANGELOG.md"] + "\n### Fixed\n\n## [0.1.0] - 2026-12-01\n"
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, "CHANGELOG.md"), CHANGELOG_INTRO + (
            "## [Unreleased]\n"
            "\n"
            "### Added\n"
            "\n"
            "- `smart_plug`, a firmware project made from the ESP32 project template.\n"
            "\n"
            "### Fixed\n"
            "\n"
            "## [0.1.0] - 2026-12-01\n"))

    def test_an_empty_added_heading_takes_the_entry(self):
        changelog = TEMPLATE_FILES["CHANGELOG.md"] + "\n### Added\n\n### Fixed\n"
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, "CHANGELOG.md"), CHANGELOG_INTRO + (
            "## [Unreleased]\n"
            "\n"
            "### Added\n"
            "\n"
            "- `smart_plug`, a firmware project made from the ESP32 project template.\n"
            "\n"
            "### Fixed\n"))

    def test_an_unreleased_heading_spelled_another_way_takes_the_entry(self):
        # The release check reads "## [ unreleased ]" as [Unreleased] too.
        changelog = TEMPLATE_FILES["CHANGELOG.md"].replace("## [Unreleased]", "## [ unreleased ]")
        root = self.make_project(dict(TEMPLATE_FILES, **{"CHANGELOG.md": changelog}))

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.read(root, "CHANGELOG.md").endswith(
            "## [ unreleased ]\n\n### Added\n\n"
            "- `smart_plug`, a firmware project made from the ESP32 project template.\n"))

    def test_a_readme_that_is_only_its_title_takes_the_name(self):
        root = self.make_project(dict(TEMPLATE_FILES, **{"README.md": "# Project"}))

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(root, "README.md"), "# smart_plug")

    def test_a_run_without_a_start_version_leaves_version_txt_as_it_is(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--start-version", "0.3.0")[0], 0)

        code, out, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(root, "version.txt"), "0.3.0\n")

    def test_the_same_owners_in_another_order_or_case_count_as_already_set(self):
        root = self.make_project()
        first = self.run_script(root, "set", "smart_plug", "--owner", "alice", "--owner", "bob")
        self.assertEqual(first[0], 0)

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "Bob", "--owner", "alice")

        self.assertEqual(code, 0, out + err)
        self.assertIn("Already set: .github/CODEOWNERS", out)

    def test_folder_rules_added_to_codeowners_keep_it_set(self):
        # The file invites them: a folder gets its own owners from a line below the * rule.
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--owner", "alice")[0], 0)
        path = root / ".github/CODEOWNERS"
        path.write_text(path.read_text(encoding="utf-8") + "/components/ @bob\n", encoding="utf-8")
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "alice")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.snapshot(root), before)

    def test_codeowners_with_other_owners_of_everything_refuses_the_run(self):
        root = self.make_project(dict(TEMPLATE_FILES, **{".github/CODEOWNERS": "/docs/ @carol\n* @dave\n"}))
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--owner", "alice")

        self.assertEqual(code, 1, out + err)
        self.assertIn(".github/CODEOWNERS holds * @dave, not * @alice", err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_run_without_owners_leaves_codeowners_as_it_is(self):
        root = self.make_project()
        self.assertEqual(self.run_script(root, "set", "smart_plug", "--owner", "alice")[0], 0)
        codeowners = self.read(root, ".github/CODEOWNERS")

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, ".github/CODEOWNERS"), codeowners)


class NotATemplateCopyTests(IdentityTestCase):
    def assert_setup_error(self, files, message):
        root = self.make_project(files)
        before = self.snapshot(root)

        code, out, err = self.run_script(root, "set", "smart_plug", "--start-version", "0.1.0",
                                         "--owner", "alice")

        self.assertEqual(code, 2, out + err)
        self.assertIn(message, err)
        self.assertEqual(self.snapshot(root), before)

    def test_a_missing_file_stops_before_anything_is_written(self):
        for path in ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt"):
            with self.subTest(path=path):
                files = {name: text for name, text in TEMPLATE_FILES.items() if name != path}
                self.assert_setup_error(files, f"{path} not found")

    def test_a_missing_placeholder_line_stops_before_anything_is_written(self):
        broken = {
            "CMakeLists.txt": ("cmake_minimum_required(VERSION 3.16)\n", "project(<name>)"),
            "README.md": ("Project\n", "# <title>"),
            "docs/requirements.md": ("# Software Requirements\n", "| Project | `<name>` |"),
            "CHANGELOG.md": ("# Changelog\n", "## [Unreleased]"),
        }
        for path, (text, message) in broken.items():
            with self.subTest(path=path):
                self.assert_setup_error(dict(TEMPLATE_FILES, **{path: text}), message)

    def test_requirements_without_their_history_rows_stop_before_anything_is_written(self):
        requirements = TEMPLATE_FILES["docs/requirements.md"]
        broken = {
            "| Revision | <value> |": requirements.replace("| Revision | 1.2              |\n", ""),
            "| Date | <value> |": requirements.replace("| Date     | 2026-12-05       |\n", ""),
            "changelog tables": requirements.replace("| Version | Date ", "| Release | Date "),
            "changelog rows for version 1.0": requirements.replace("| 1.0     | YYYY", "| 0.9     | YYYY"),
        }
        for message, text in broken.items():
            with self.subTest(message=message):
                self.assert_setup_error(dict(TEMPLATE_FILES, **{"docs/requirements.md": text}), message)


class RefusedInputTests(IdentityTestCase):
    def assert_refused(self, args, message):
        root = self.make_project()
        before = self.snapshot(root)

        code, out, err = self.run_script(root, *args)

        self.assertEqual(code, 2, out + err)
        self.assertIn(message, err)
        self.assertEqual(self.snapshot(root), before, "a refused run changed files")

    def test_refuses_a_name_the_build_or_the_docs_cannot_take(self):
        too_long = "a" * 32  # ESP-IDF keeps 31 characters of the name in the image
        for name in ("smart plug", "plug(2)", "plug.v2", "smärt", "`plug`", "[plug]", "-plug", "_plug", "",
                     "plug\n", too_long):
            with self.subTest(name=name):
                self.assert_refused(["set", "--", name], "project name")

    def test_takes_a_name_of_31_characters(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "A" * 30 + "9")

        self.assertEqual(code, 0, err)

    def test_refuses_a_version_the_release_check_would_refuse(self):
        too_long = "1.0.0-" + "a" * 26  # 32 characters
        for version in ("1.0", "v1.0.0", "01.0.0", "1.0.0 ", "1.0.0\n", too_long):
            with self.subTest(version=version):
                self.assert_refused(["set", "smart_plug", "--start-version", version], "version")

    def test_refuses_a_description_that_is_not_one_line_of_text(self):
        # A heading or a comment would not read back as the description; the template's own says nothing new.
        for description in ("", "  ", "Two\nlines", "# A heading", "<!-- a comment -->", "<div>A plug</div>",
                            "```fenced", "~~~fenced", "> A quote", "- A list item", "* A list item",
                            "+ A list item", "1. A list item", "---", "===", "| A | table |",
                            "This is a template for ESP32 based projects."):
            with self.subTest(description=description):
                self.assert_refused(["set", "smart_plug", f"--description={description}"], "description")

    def test_refuses_a_handle_that_is_no_github_user_or_team(self):
        too_long = "a" * 40  # GitHub user names have at most 39 characters
        for handle in ("two words", "-alice", "alice-", "al--ice", "alice@example.com", "org/", "org/team/x",
                       "@", too_long):
            with self.subTest(handle=handle):
                self.assert_refused(["set", "smart_plug", "--owner", "bob", f"--owner={handle}"], "handle")


class SetTests(IdentityTestCase):
    def test_sets_every_field_of_this_checkout(self):
        # This checkout's own history and description, whatever rows the template has by now, all reset.
        # A project's files hold its identity and `set` refuses a different one, so there is nothing to
        # set. The project's name is what tells: the setup writes it to all three places at once, so the
        # test skips only when none of them holds a placeholder. A template whose one name line was
        # changed still runs, and fails.
        names = [field for field in project_identity.FIELDS
                 if isinstance(field, (project_identity.CmakeName, project_identity.ReadmeTitle,
                                       project_identity.RequirementsProject))]
        values = [project_identity.current(field, project_identity.read_file(REPO_ROOT, field))
                  for field in names]
        if all(value != field.placeholder for field, value in zip(names, values)):
            self.skipTest(f"this checkout is the project {values[0]}: its identity is already set, and "
                          "only the template's files, which hold the placeholders, can be set")
        paths = ("CMakeLists.txt", "README.md", "docs/requirements.md", "CHANGELOG.md", "version.txt")
        root = self.make_project({path: (REPO_ROOT / path).read_text(encoding="utf-8") for path in paths})

        code, out, err = self.run_script(root, "set", "smart_plug", "--description", "A smart plug.")

        self.assertEqual(code, 0, out + err)
        readme = self.read(root, "README.md")
        self.assertTrue(readme.startswith("# smart_plug\n\nA smart plug.\n\n"), readme[:200])
        requirements = self.read(root, "docs/requirements.md")
        changelog = [line for line in requirements.splitlines() if line.startswith("| 1.")]
        self.assertEqual(changelog, ["| 1.0     | 2030-05-17 | -     | Initial requirements baseline |"])
        self.assertIn("| Revision | 1.0          |\n| Date     | 2030-05-17   |\n", requirements)

    def test_names_the_cmake_project(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        cmake = self.read(root, "CMakeLists.txt")
        self.assertIn("\nproject(smart_plug)\n", cmake)
        self.assertNotIn("project(Project)", cmake)

    def test_titles_the_readme_and_leaves_its_other_headings(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        readme = self.read(root, "README.md")
        self.assertTrue(readme.startswith("# smart_plug\n\nThis is a template"), readme)
        self.assertIn("\n# Development Environment Setup\n", readme)

    def test_replaces_the_readme_description_with_the_one_given(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug", "--description",
                                       "Firmware for a Wi-Fi smart plug.")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, "README.md"), (
            "# smart_plug\n"
            "\n"
            "Firmware for a Wi-Fi smart plug.\n"
            "\n"
            "## Start a New Project\n"
            "\n"
            "# Development Environment Setup\n"))

    def test_takes_the_description_without_the_spaces_around_it(self):
        root = self.make_project()

        code, out, err = self.run_script(root, "set", "smart_plug", "--description", "  A smart plug. ")

        self.assertEqual(code, 0, err)
        self.assertIn('Set: README.md: "A smart plug."', out)
        self.assertIn("\n\nA smart plug.\n\n", self.read(root, "README.md"))

    def test_names_the_project_in_the_requirements_header_and_keeps_the_table_aligned(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertTrue(self.read(root, "docs/requirements.md").startswith(
            "# Software Requirements\n"
            "\n"
            "| Field    | Value        |\n"
            "| -------- | ------------ |\n"
            "| Project  | `smart_plug` |\n"), self.read(root, "docs/requirements.md"))

    def test_starts_the_requirements_at_1_0_on_the_day_of_the_run(self):
        # The template's rows describe its own changes and point at its issues: however many, they all go.
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.read(root, "docs/requirements.md"),
            "# Software Requirements\n"
            "\n"
            "| Field    | Value        |\n"
            "| -------- | ------------ |\n"
            "| Project  | `smart_plug` |\n"
            "| Revision | 1.0          |\n"
            "| Date     | 2030-05-17   |\n"
            "| Status   | Draft        |\n"
            "\n"
            "This is the single source of truth for what the firmware does.\n"
            "\n"
            "| Version | Date       | Issue | Summary                       |\n"
            "| ------- | ---------- | ----- | ----------------------------- |\n"
            "| 1.0     | 2030-05-17 | -     | Initial requirements baseline |\n"
            "\n"
            "## 1. Purpose and Scope\n")

    def test_opens_the_changelog_with_an_entry_that_names_the_project(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        changelog = self.read(root, "CHANGELOG.md")
        self.assertEqual(changelog, CHANGELOG_INTRO + (
            "## [Unreleased]\n"
            "\n"
            "### Added\n"
            "\n"
            "- `smart_plug`, a firmware project made from the ESP32 project template.\n"))
        # The release gate reads it as one entry under [Unreleased], to move into the first release.
        unreleased, releases = check_release_version.parse_changelog(changelog)
        self.assertEqual(check_release_version.unreleased_content(unreleased),
                         ["- `smart_plug`, a firmware project made from the ESP32 project template."])
        self.assertEqual(releases, [])

    def test_sets_the_starting_version(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug", "--start-version", "1.4.0-rc.1")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, "version.txt"), "1.4.0-rc.1\n")

    def test_starts_at_0_0_0_when_no_version_is_given(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(root, "version.txt"), "0.0.0\n")

    def test_writes_codeowners_with_every_handle_once_as_owner_of_everything(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug", "--owner", "alice",
                                       "--owner", "@Example-Org/firmware-team", "--owner", "@alice")

        self.assertEqual(code, 0, err)
        codeowners = self.read(root, ".github/CODEOWNERS")
        rules = [line for line in codeowners.splitlines() if line and not line.startswith("#")]
        self.assertEqual(rules, ["* @alice @Example-Org/firmware-team"])

    def test_owners_count_once_whatever_their_case(self):
        # GitHub handles ignore case: @Alice and @alice are one user.
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug", "--owner", "alice", "--owner", "Alice",
                                       "--owner", "@example-org/Firmware-Team",
                                       "--owner", "@Example-Org/firmware-team")

        self.assertEqual(code, 0, err)
        rules = [line for line in self.read(root, ".github/CODEOWNERS").splitlines()
                 if line and not line.startswith("#")]
        self.assertEqual(rules, ["* @alice @example-org/Firmware-Team"])

    def test_writes_no_codeowners_without_handles(self):
        root = self.make_project()

        code, _, err = self.run_script(root, "set", "smart_plug")

        self.assertEqual(code, 0, err)
        self.assertFalse((root / ".github/CODEOWNERS").exists())


if __name__ == "__main__":
    unittest.main()
