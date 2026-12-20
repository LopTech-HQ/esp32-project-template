"""Tests for scripts/setup/strip_template_examples.py (removes the template's example code from a new
project).

Each test builds a small git repository with its own manifest, runs the strip on it and checks the files and
the git index. The last test dry-runs the strip on this template itself.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "setup"))

import strip_template_examples as strip  # noqa: E402

MANIFEST = "scripts/setup/template_examples.txt"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


class StripTestCase(unittest.TestCase):
    def make_repo(self, files, remove=(), names=()):
        """Commit files plus a manifest listing remove and names into a new repository."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        manifest = "# Test manifest\n\n[remove]\n" + "".join(f"{p}\n" for p in remove)
        manifest += "\n[names]\n" + "".join(f"{n}\n" for n in names)
        all_files = {MANIFEST: manifest, **files}
        for path, text in all_files.items():
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "commit.gpgsign", "false")
        git(repo, "config", "core.hooksPath", "/dev/null")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial")
        return repo

    def run_strip(self, repo, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = strip.main([*args, "--repo", str(repo)])
        return code, out.getvalue()

    def read(self, repo, path):
        return (repo / path).read_text(encoding="utf-8")

    def assert_untouched(self, repo):
        self.assertEqual("", git(repo, "status", "--porcelain"), "the strip changed the repository")


class RemoveTests(StripTestCase):
    def test_removes_listed_files_and_folders_and_stages_it(self):
        repo = self.make_repo(
            {"keep.txt": "kept\n", "example/a.cpp": "a\n", "example/sub/b.cpp": "b\n", "one.py": "x = 1\n"},
            remove=["example/", "one.py", MANIFEST],
        )

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertFalse((repo / "example").exists())
        self.assertFalse((repo / "one.py").exists())
        self.assertFalse((repo / MANIFEST).exists())
        self.assertEqual("kept\n", self.read(repo, "keep.txt"))
        staged = git(repo, "diff", "--cached", "--name-status")
        self.assertIn("D\texample/a.cpp", staged)
        self.assertIn("D\texample/sub/b.cpp", staged)
        self.assertIn("D\tone.py", staged)
        self.assertEqual("", git(repo, "diff", "--name-only"), "every change must be staged")

    def test_missing_manifest_path_fails_and_changes_nothing(self):
        repo = self.make_repo({"keep.txt": "kept\n"}, remove=["gone.cpp", "gone_folder/"])

        code, out = self.run_strip(repo)

        self.assertEqual(1, code)
        self.assertIn("gone.cpp", out)
        self.assertIn("gone_folder/", out)
        self.assert_untouched(repo)


class BlockTests(StripTestCase):
    def test_deletes_a_marked_block(self):
        text = (
            "#include <memory>\n"
            "// TEMPLATE-EXAMPLE-BEGIN counter\n"
            '#include "counter/counter.hpp"\n'
            "// TEMPLATE-EXAMPLE-END counter\n"
            "\n"
            "int x = 1;\n"
        )
        repo = self.make_repo({"main/main.cpp": text})

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertEqual("#include <memory>\n\nint x = 1;\n", self.read(repo, "main/main.cpp"))
        self.assertIn("M\tmain/main.cpp", git(repo, "diff", "--cached", "--name-status"))

    def test_else_part_replaces_the_block_keeping_indentation(self):
        text = (
            "void f()\n"
            "{\n"
            "    // TEMPLATE-EXAMPLE-BEGIN counter\n"
            "    auto app = std::make_unique<App>(makeCounter());\n"
            "    // TEMPLATE-EXAMPLE-ELSE counter\n"
            "    // auto app = std::make_unique<App>();\n"
            "    //\n"
            "    //     nested();\n"
            "    // TEMPLATE-EXAMPLE-END counter\n"
            "    app->run();\n"
            "}\n"
        )
        repo = self.make_repo({"main/main.cpp": text})

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertEqual(
            "void f()\n{\n    auto app = std::make_unique<App>();\n\n        nested();\n    app->run();\n}\n",
            self.read(repo, "main/main.cpp"),
        )

    def test_hash_comment_styles(self):
        block = "# TEMPLATE-EXAMPLE-BEGIN counter\n{example}\n# TEMPLATE-EXAMPLE-ELSE counter\n# {other}\n"
        block += "# TEMPLATE-EXAMPLE-END counter\n"
        files = {
            "CMakeLists.txt": ('"counter/counter.cpp"', '"other.cpp"'),
            "sdkconfig.release": ("CONFIG_TEST_HOOK_FAULT_X=n", "CONFIG_OTHER=n"),
            "tests/test_x.py": ("import counter", "import other"),
            ".github/workflows/ci.yml": ("    tree: [template, stripped]", "    tree: [template]"),
            "components/x/Kconfig": ("    config FAULT_X", "    config OTHER"),
        }
        repo = self.make_repo(
            {
                path: "first\n" + block.format(example=ex, other=ot) + "last\n"
                for path, (ex, ot) in files.items()
            }
        )

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        for path, (_, other) in files.items():
            with self.subTest(path=path):
                self.assertEqual(f"first\n{other}\nlast\n", self.read(repo, path))

    def test_markdown_block_and_else(self):
        text = (
            "# Title\n"
            "\n"
            "<!-- TEMPLATE-EXAMPLE-BEGIN counter -->\n"
            "The template's own example is `counter/`.\n"
            "<!-- TEMPLATE-EXAMPLE-ELSE counter\n"
            "See the template repository for a worked example.\n"
            "TEMPLATE-EXAMPLE-END counter -->\n"
            "\n"
            "<!-- TEMPLATE-EXAMPLE-BEGIN strip -->\n"
            "## Start a new project\n"
            "\n"
            "Run the strip.\n"
            "<!-- TEMPLATE-EXAMPLE-END strip -->\n"
            "\n"
            "## Next\n"
        )
        repo = self.make_repo({"docs/guide.md": text})

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertEqual(
            "# Title\n\nSee the template repository for a worked example.\n\n## Next\n",
            self.read(repo, "docs/guide.md"),
        )

    def test_keeps_each_line_ending(self):
        text = "a\r\n// TEMPLATE-EXAMPLE-BEGIN c\r\nb\r\n// TEMPLATE-EXAMPLE-ELSE c\r\n// d\r\n"
        text += "// TEMPLATE-EXAMPLE-END c\r\ne"
        repo = self.make_repo({"x.cpp": text})

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertEqual(b"a\r\nd\r\ne", (repo / "x.cpp").read_bytes())

    def test_removed_block_does_not_leave_two_blank_lines(self):
        text = "a\n\n// TEMPLATE-EXAMPLE-BEGIN counter\nexample\n// TEMPLATE-EXAMPLE-END counter\n\nb\n"
        repo = self.make_repo({"x.cpp": text})

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertEqual("a\n\nb\n", self.read(repo, "x.cpp"))

    def test_marker_named_in_prose_is_not_a_marker(self):
        text = "Mark example lines with `TEMPLATE-EXAMPLE-BEGIN <name>` and `TEMPLATE-EXAMPLE-END <name>`.\n"
        repo = self.make_repo({"CONTRIBUTING.md": text})

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertEqual(text, self.read(repo, "CONTRIBUTING.md"))

    def test_marker_errors_fail_with_the_line_and_change_nothing(self):
        cases = {
            "no END": "// TEMPLATE-EXAMPLE-BEGIN a\nx\n",
            "END without BEGIN": "x\n// TEMPLATE-EXAMPLE-END a\n",
            "ELSE without BEGIN": "x\n// TEMPLATE-EXAMPLE-ELSE a\n",
            "names differ": "// TEMPLATE-EXAMPLE-BEGIN a\nx\n// TEMPLATE-EXAMPLE-END b\n",
            "nested": "// TEMPLATE-EXAMPLE-BEGIN a\n// TEMPLATE-EXAMPLE-BEGIN b\n// TEMPLATE-EXAMPLE-END b\n"
            "// TEMPLATE-EXAMPLE-END a\n",
            "two ELSE": "// TEMPLATE-EXAMPLE-BEGIN a\nx\n// TEMPLATE-EXAMPLE-ELSE a\n// y\n"
            "// TEMPLATE-EXAMPLE-ELSE a\n// z\n// TEMPLATE-EXAMPLE-END a\n",
            "ELSE line not commented": "// TEMPLATE-EXAMPLE-BEGIN a\nx\n// TEMPLATE-EXAMPLE-ELSE a\ny\n"
            "// TEMPLATE-EXAMPLE-END a\n",
            "no name": "// TEMPLATE-EXAMPLE-BEGIN\nx\n// TEMPLATE-EXAMPLE-END\n",
            "not a comment": "TEMPLATE-EXAMPLE-BEGIN a\nx\nTEMPLATE-EXAMPLE-END a\n",
        }
        for label, text in cases.items():
            with self.subTest(label):
                repo = self.make_repo({"keep.txt": "kept\n", "src/x.cpp": text}, remove=["keep.txt"])

                code, out = self.run_strip(repo)

                self.assertEqual(1, code, out)
                self.assertIn("src/x.cpp:", out)
                self.assert_untouched(repo)
                self.assertTrue((repo / "keep.txt").exists())

    def test_blocks_in_removed_files_are_not_parsed(self):
        repo = self.make_repo({"example/x.cpp": "// TEMPLATE-EXAMPLE-BEGIN a\n"}, remove=["example/"])

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)


class SafetyTests(StripTestCase):
    def test_refuses_a_dirty_tree(self):
        repo = self.make_repo({"keep.txt": "kept\n", "one.py": "x = 1\n"}, remove=["one.py"])
        (repo / "keep.txt").write_text("edited\n", encoding="utf-8")

        code, out = self.run_strip(repo)

        self.assertEqual(1, code)
        self.assertIn("uncommitted", out)
        self.assertTrue((repo / "one.py").exists())
        self.assertEqual("edited\n", self.read(repo, "keep.txt"))

    def test_refuses_untracked_files(self):
        repo = self.make_repo({"one.py": "x = 1\n"}, remove=["one.py"])
        (repo / "new.txt").write_text("new\n", encoding="utf-8")

        code, out = self.run_strip(repo)

        self.assertEqual(1, code)
        self.assertTrue((repo / "one.py").exists())

    def test_dry_run_lists_the_changes_and_changes_nothing(self):
        repo = self.make_repo(
            {"one.py": "x = 1\n", "x.cpp": "a\n// TEMPLATE-EXAMPLE-BEGIN c\nb\n// TEMPLATE-EXAMPLE-END c\n"},
            remove=["one.py"],
        )

        code, out = self.run_strip(repo, "--dry-run")

        self.assertEqual(0, code, out)
        self.assertIn("one.py", out)
        self.assertIn("x.cpp", out)
        self.assert_untouched(repo)

    def test_dry_run_works_on_a_dirty_tree(self):
        repo = self.make_repo({"one.py": "x = 1\n"}, remove=["one.py"])
        (repo / "new.txt").write_text("new\n", encoding="utf-8")

        code, out = self.run_strip(repo, "--dry-run")

        self.assertEqual(0, code, out)
        self.assertTrue((repo / "one.py").exists())

    def test_second_run_reports_nothing_to_strip(self):
        repo = self.make_repo({"one.py": "x = 1\n"}, remove=["one.py", MANIFEST])
        self.assertEqual(0, self.run_strip(repo)[0])
        git(repo, "commit", "-q", "-m", "strip")

        code, out = self.run_strip(repo)

        self.assertEqual(0, code, out)
        self.assertIn("Nothing to strip", out)
        self.assert_untouched(repo)

    def test_leftover_name_fails_with_its_place_and_changes_nothing(self):
        repo = self.make_repo(
            {
                "one.py": "x = 1\n",
                "docs/a.md": "Intro\nThe BootCounter counts boots.\n",
                "x.cpp": "// TEMPLATE-EXAMPLE-BEGIN c\nBootCounter c;\n// TEMPLATE-EXAMPLE-END c\n",
            },
            remove=["one.py"],
            names=["BootCounter"],
        )

        code, out = self.run_strip(repo)

        self.assertEqual(1, code)
        self.assertIn("docs/a.md:2", out)
        self.assertIn("BootCounter", out)
        self.assertNotIn("x.cpp", out, "a name inside a marked block is stripped, so it is not left over")
        self.assert_untouched(repo)
        self.assertTrue((repo / "one.py").exists())

    def test_manifest_line_outside_a_section_fails(self):
        repo = self.make_repo({"one.py": "x = 1\n"})
        (repo / MANIFEST).write_text("one.py\n", encoding="utf-8")
        git(repo, "commit", "-q", "-am", "bad manifest")

        code, out = self.run_strip(repo)

        self.assertEqual(1, code)
        self.assertIn(MANIFEST, out)


class TemplateTests(unittest.TestCase):
    def test_the_strip_never_edits_a_workflow_file(self):
        """A new repository strips itself in CI, and GitHub refuses a workflow edit pushed with the default
        token.

        Deleting a workflow file is allowed, so template-only workflows are listed in the manifest instead.
        """
        plan = strip.make_plan(REPO_ROOT, strip.read_manifest(REPO_ROOT))
        edited = [path for path in plan.changed if path.startswith(".github/workflows/")]
        self.assertEqual([], edited)

    def test_this_template_strips_cleanly(self):
        """Dry run on the template itself: manifest paths exist, markers balance, no example name is left."""
        self.assertTrue((REPO_ROOT / MANIFEST).is_file(), f"{MANIFEST} is missing from the template")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = strip.main(["--dry-run", "--repo", str(REPO_ROOT)])
        self.assertEqual(0, code, out.getvalue())


if __name__ == "__main__":
    unittest.main()
