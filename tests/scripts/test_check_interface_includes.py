"""Tests for scripts/checks/check_interface_includes.py (a module includes only other modules' interfaces).

Each test builds a small git repository with a copy of the check and the given source files, runs the check
there the way CI does, and reads its exit code and report. The last test runs the check on this repository
itself.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_interface_includes.py"

CORE = "components/app_core"

# Two modules: foo has an interface, logger is a free-function API with none.
BASE = {
    f"{CORE}/foo/foo_if.hpp": "// interface\n",
    f"{CORE}/foo/foo.hpp": '#include "foo/foo_if.hpp"\n',
    f"{CORE}/foo/foo.cpp": '#include "foo/foo.hpp"\n',
    f"{CORE}/logger/logger.hpp": "// free functions\n",
    f"{CORE}/common/queue.hpp": "// shared contract\n",
}


def include(header):
    return f'#include "{header}"\n'


class CheckInterfaceIncludesTests(unittest.TestCase):
    def run_check(self, files, base=BASE, gitignore=None, deleted=()):
        """Write base and files (path: text) into a new repository and run the check on it.

        A path in deleted is added to git, then removed from the working tree."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        for rel, text in {**base, **files}.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        if gitignore is not None:
            (repo / ".gitignore").write_text(gitignore, encoding="utf-8")
        (repo / "scripts" / "checks").mkdir(parents=True, exist_ok=True)
        shutil.copy(SCRIPT, repo / "scripts" / "checks" / SCRIPT.name)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        if deleted:
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
            for rel in deleted:
                (repo / rel).unlink()
        return subprocess.run(
            [sys.executable, str(repo / "scripts" / "checks" / SCRIPT.name)],
            cwd=repo,
            capture_output=True,
            text=True,
        )

    # --- What fails ---

    def test_a_module_including_another_modules_concrete_header_fails(self):
        result = self.run_check(
            {f"{CORE}/bar/bar.cpp": "\n" + include("foo/foo.hpp"), f"{CORE}/bar/bar_if.hpp": ""}
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        # The file, the line and the interface to include.
        self.assertIn(
            f'{CORE}/bar/bar.cpp:2: includes "foo/foo.hpp"; include "foo/foo_if.hpp" instead', result.stdout
        )
        self.assertIn("Interface include check FAILED: 1 problem(s).", result.stdout)

    def test_the_report_lists_every_interface_of_the_module(self):
        # An interface may be named for its role, not for its module.
        files = {f"{CORE}/foo/foo_data_if.hpp": "", f"{CORE}/bar/bar.cpp": include("foo/foo.hpp")}
        result = self.run_check(files)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('include "foo/foo_data_if.hpp" or "foo/foo_if.hpp" instead', result.stdout)

    def test_any_other_header_of_a_module_with_an_interface_fails(self):
        files = {f"{CORE}/foo/foo_types.hpp": "", f"{CORE}/bar/bar.cpp": include("foo/foo_types.hpp")}
        result = self.run_check(files)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f'{CORE}/bar/bar.cpp:1: includes "foo/foo_types.hpp"', result.stdout)

    def test_a_test_including_another_modules_concrete_header_fails(self):
        result = self.run_check({"tests/host/bar_tests.cpp": include("foo/foo.hpp")})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('tests/host/bar_tests.cpp:1: includes "foo/foo.hpp"', result.stdout)

    def test_a_test_helper_with_no_module_of_its_own_fails(self):
        result = self.run_check({"tests/host/utils/include/helper.hpp": include("foo/foo.hpp")})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('tests/host/utils/include/helper.hpp:1: includes "foo/foo.hpp"', result.stdout)

    def test_a_header_in_a_module_folder_fails_too(self):
        result = self.run_check({f"{CORE}/bar/bar.hpp": include("foo/foo.hpp")})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f'{CORE}/bar/bar.hpp:1: includes "foo/foo.hpp"', result.stdout)

    def test_every_violation_is_reported(self):
        result = self.run_check(
            {
                f"{CORE}/bar/bar.cpp": include("foo/foo.hpp") + include("foo/foo.hpp"),
                "tests/host/bar_tests.cpp": include("foo/foo.hpp"),
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAILED: 3 problem(s).", result.stdout)

    def test_the_spacing_of_the_include_line_does_not_matter(self):
        result = self.run_check({f"{CORE}/bar/bar.cpp": '  #  include   "foo/foo.hpp"  // why\n'})
        self.assertEqual(result.returncode, 1, result.stdout)

    # --- What passes ---

    def test_the_interface_of_another_module_passes(self):
        result = self.run_check({f"{CORE}/bar/bar.cpp": include("foo/foo_if.hpp")})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Interface include check PASSED", result.stdout)

    def test_main_may_include_anything(self):
        result = self.run_check({"main/main.cpp": include("foo/foo.hpp") + include("logger/logger.hpp")})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_another_main_cpp_is_not_the_composition_root(self):
        result = self.run_check({"tests/esp32/main/main.cpp": include("foo/foo.hpp")})
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_a_test_may_include_the_concrete_header_of_its_own_module(self):
        both = include("foo/foo.hpp") + include("foo/foo_if.hpp")
        result = self.run_check(
            {"tests/host/foo_tests.cpp": both, "tests/esp32/main/foo_tests.cpp": include("foo/foo.hpp")}
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_a_module_may_include_its_own_headers(self):
        both = include("foo/foo.hpp") + include("foo/foo_if.hpp")
        result = self.run_check({f"{CORE}/foo/foo_helper.cpp": both})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_a_free_function_api_is_included_as_it_is(self):
        result = self.run_check(
            {
                f"{CORE}/foo/foo.cpp": include("logger/logger.hpp"),
                "tests/host/foo_tests.cpp": include("logger/logger.hpp"),
            }
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_common_is_included_by_anyone(self):
        result = self.run_check(
            {
                f"{CORE}/foo/foo.cpp": include("common/queue.hpp"),
                "tests/host/bar_tests.cpp": include("common/queue.hpp"),
            }
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_includes_that_name_no_module_are_left_alone(self):
        text = '#include "unity.h"\n#include "sdkconfig.h"\n#include "logger_capture.hpp"\n'
        text += '#include <vector>\n#include "nvs/nvs.h"\n'
        result = self.run_check({f"{CORE}/bar/bar.cpp": text, "tests/host/bar_tests.cpp": text})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_a_commented_out_include_is_not_an_include(self):
        text = '// #include "foo/foo.hpp"\n/* #include "foo/foo.hpp" */\n'
        result = self.run_check({f"{CORE}/bar/bar.cpp": text})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_an_ignored_folder_is_not_checked(self):
        result = self.run_check({"tests/host/build/stray.cpp": include("foo/foo.hpp")}, gitignore="build/\n")
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_a_file_not_yet_added_to_git_is_checked(self):
        # The check runs before the commit too, so it reads the working tree, not git's index.
        result = self.run_check({f"{CORE}/bar/bar.cpp": include("foo/foo.hpp")})
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_a_file_git_lists_but_the_working_tree_lacks_is_skipped(self):
        # As after the template's example strip, which deletes files without telling git.
        bar = f"{CORE}/bar/bar.cpp"
        result = self.run_check({bar: include("foo/foo.hpp")}, deleted=[bar])
        self.assertEqual(result.returncode, 0, result.stdout)

    # --- What it needs ---

    def test_a_repository_without_the_shared_component_fails(self):
        result = self.run_check({"main/main.cpp": ""}, base={})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f"{CORE} not found", result.stdout)

    def test_this_repository_passes(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
