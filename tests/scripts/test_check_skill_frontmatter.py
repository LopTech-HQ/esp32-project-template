"""Tests for scripts/checks/check_skill_frontmatter.py (every shared skill's SKILL.md frontmatter parses).

Each test builds a small tree with a copy of the check and the given files, runs the check there the way CI
does, and reads its exit code and report.

The check parses with PyYAML, which ESP-IDF's Python environment has. The tests that need it are skipped, with
the reason, under a Python without PyYAML outside ESP-IDF's environment, such as a bare host. In ESP-IDF's
environment (IDF_PATH set: the dev container, the dev image, CI) they always run, so a missing PyYAML there
fails them instead of hiding them.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_skill_frontmatter.py"

NEEDS_YAML = unittest.skipIf(
    importlib.util.find_spec("yaml") is None and "IDF_PATH" not in os.environ,
    "needs PyYAML: run in ESP-IDF's Python environment (dev container or dev image)",
)


def skill_md(folder, text):
    """The SKILL.md of the skill folder named folder, holding text."""
    return {f".agents/skills/{folder}/SKILL.md": text}


def skill(name, description=None):
    """A skill folder named name, with a right frontmatter."""
    description = description or f"Does {name}."
    return skill_md(name, f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n")


class CheckSkillFrontmatterTests(unittest.TestCase):
    def run_check(self, files, env=None):
        """Write files ({path: text or bytes}) in a new tree and run the check on it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8")
        (root / "scripts" / "checks").mkdir(parents=True, exist_ok=True)
        shutil.copy(SCRIPT, root / "scripts" / "checks" / SCRIPT.name)
        return subprocess.run(
            [sys.executable, str(root / "scripts" / "checks" / SCRIPT.name)],
            cwd=root,
            capture_output=True,
            text=True,
            env=env,
        )

    @NEEDS_YAML
    def test_an_unquoted_colon_in_the_description_fails(self):
        # The #60 case: a loader that reads YAML strictly may skip such a skill.
        result = self.run_check(skill("build", description="Build it: the firmware and the tests."))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(".agents/skills/build/SKILL.md: frontmatter is not valid YAML", result.stdout)
        # The line of SKILL.md where PyYAML found the problem: the description's.
        self.assertIn("mapping values are not allowed here (line 3)", result.stdout)

    @NEEDS_YAML
    def test_a_skill_without_frontmatter_fails(self):
        result = self.run_check({**skill("build"), **skill_md("deploy", "# Deploy\n\nname: deploy\n")})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/deploy/SKILL.md: no frontmatter; start the file with a --- line, then "
            "name and description, then a --- line",
            result.stdout,
        )
        self.assertNotIn(".agents/skills/build/", result.stdout)

    @NEEDS_YAML
    def test_frontmatter_without_its_closing_line_fails(self):
        result = self.run_check(skill_md("build", "---\nname: build\ndescription: Does build.\n\n# Build\n"))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(".agents/skills/build/SKILL.md: frontmatter has no closing --- line", result.stdout)

    @NEEDS_YAML
    def test_frontmatter_that_is_not_a_mapping_fails(self):
        # A list, and an empty block, which reads as null.
        result = self.run_check(
            {**skill_md("build", "---\n- name: build\n---\n"), **skill_md("deploy", "---\n---\n")}
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for folder in ("build", "deploy"):
            self.assertIn(
                f".agents/skills/{folder}/SKILL.md: frontmatter is not a mapping of keys to values",
                result.stdout,
            )

    @NEEDS_YAML
    def test_yaml_that_pyyaml_cannot_read_fails_with_pyyamls_text(self):
        # A control character: PyYAML's reader refuses it before parsing, with no line in its error.
        result = self.run_check(skill_md("build", "---\nname: build\x07\ndescription: Does build.\n---\n"))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: frontmatter is not valid YAML: unacceptable character #x0007",
            result.stdout,
        )

    @NEEDS_YAML
    def test_a_key_given_twice_fails_with_its_own_message(self):
        # The #103 case: PyYAML's safe_load keeps the last value, so name: deploy passes in folder deploy,
        # while a loader that refuses a repeated key (ruamel.yaml's, for one) skips the skill.
        text = "---\nname: build\nname: deploy\ndescription: Does it.\n---\n"
        result = self.run_check(skill_md("deploy", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/deploy/SKILL.md: frontmatter gives the key name twice, on lines 2 and 3",
            result.stdout,
        )
        # The block is refused as a whole, so no other check speaks about its fields.
        self.assertNotIn("not the folder's name", result.stdout)
        self.assertNotIn("not valid YAML", result.stdout)
        self.assertIn("Skill frontmatter check FAILED: 1 problem(s).", result.stdout)

    @NEEDS_YAML
    def test_a_key_given_twice_in_a_nested_mapping_fails_the_same_way(self):
        text = (
            "---\nname: build\ndescription: Does build.\nmetadata:\n  owner: a\n  tag: x\n  owner: b\n---\n"
        )
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: frontmatter gives the key owner twice, on lines 5 and 7",
            result.stdout,
        )

    @NEEDS_YAML
    def test_a_key_that_is_not_text_given_twice_fails_too(self):
        text = "---\nname: build\ndescription: Does build.\n1: a\n1: b\n---\n"
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: frontmatter gives the key 1 twice, on lines 4 and 5",
            result.stdout,
        )

    @NEEDS_YAML
    def test_a_key_in_two_different_mappings_is_not_repeated(self):
        # The same key at the top and under metadata, and under two sibling mappings, is allowed.
        text = (
            "---\nname: build\ndescription: Does build.\nmetadata:\n  name: x\n  owner: a\n"
            "extra:\n  owner: b\n  name: y\n---\n"
        )
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @NEEDS_YAML
    def test_a_merge_key_given_twice_is_not_a_repeated_key(self):
        # PyYAML merges every << entry of a mapping; this passed before the repeated-key check and still does.
        text = (
            "---\nname: build\ndescription: Does build.\nbase: &base {a: 1}\nmore: &more {b: 2}\n"
            "metadata:\n  <<: *base\n  <<: *more\n---\n"
        )
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @NEEDS_YAML
    def test_a_merge_that_is_overridden_by_an_explicit_key_is_not_a_repeat(self):
        # m merges base and sets k itself, which is legal. m sits deeper than top, which merges m, and PyYAML
        # builds the shallower mapping first, rewriting m's pairs: the check must read them as written.
        text = (
            "---\nname: build\ndescription: Does build.\nbase: &b {k: 1}\nnested:\n"
            "  m: &m {<<: *b, k: 2}\ntop: {<<: *m}\n---\n"
        )
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @NEEDS_YAML
    def test_a_set_with_a_member_twice_is_not_a_repeated_key(self):
        # PyYAML builds a !!set through the mapping code; it passed before and is not a repeated key.
        text = "---\nname: build\ndescription: Does build.\ntags: !!set {a, a}\n---\n"
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @NEEDS_YAML
    def test_a_key_with_an_unknown_tag_fails_with_pyyamls_own_message(self):
        text = "---\nname: build\ndescription: Does build.\n!foo a: b\n---\n"
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: frontmatter is not valid YAML: could not determine a "
            "constructor for the tag '!foo' (line 4)",
            result.stdout,
        )

    @NEEDS_YAML
    def test_a_key_given_three_times_lists_every_line(self):
        text = "---\nname: build\nname: build\ndescription: Does build.\nname: build\n---\n"
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: frontmatter gives the key name 3 times, on lines 2, 3 and 5",
            result.stdout,
        )

    @NEEDS_YAML
    def test_every_repeated_key_is_reported_in_file_order(self):
        # The second repeat is nested deeper, which PyYAML builds later: the report still follows the file.
        text = (
            "---\nname: build\nmetadata:\n  owner: a\n  owner: b\nname: build\n"
            "description: Does build.\n---\n"
        )
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        lines = [line for line in result.stdout.splitlines() if "gives the key" in line]
        self.assertEqual(
            lines,
            [
                ".agents/skills/build/SKILL.md: frontmatter gives the key name twice, on lines 2 and 6",
                ".agents/skills/build/SKILL.md: frontmatter gives the key owner twice, on lines 4 and 5",
            ],
        )
        self.assertIn("Skill frontmatter check FAILED: 2 problem(s).", result.stdout)

    @NEEDS_YAML
    def test_keys_that_read_as_equal_count_as_one_key(self):
        # YAML 1.1: yes and true are both the boolean true, which PyYAML would collapse into one entry.
        text = "---\nname: build\ndescription: Does build.\nyes: a\ntrue: b\n---\n"
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: frontmatter gives the key yes twice, on lines 4 and 5",
            result.stdout,
        )

    @NEEDS_YAML
    def test_a_key_that_cannot_be_hashed_still_fails_as_invalid_yaml(self):
        # A list as a key: PyYAML refuses it, and the repeated-key check must not turn that into a traceback.
        text = "---\nname: build\ndescription: Does build.\n? [a, b]\n: x\n---\n"
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(".agents/skills/build/SKILL.md: frontmatter is not valid YAML", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    @NEEDS_YAML
    def test_a_tag_with_a_value_it_cannot_convert_fails_as_invalid_yaml(self):
        # PyYAML's constructors raise ValueError, AttributeError or KeyError, not YAMLError, for these: each
        # must end in a problem line with the line of SKILL.md, never in a traceback.
        for tag, value in (
            ("int", "abc"),
            ("float", "abc"),
            ("timestamp", "abc"),
            ("timestamp", "2024-13-45"),
            ("bool", "maybe"),
        ):
            with self.subTest(tag=tag, value=value):
                text = f"---\nname: !!{tag} {value}\ndescription: Does build.\n---\n"
                result = self.run_check(skill_md("build", text))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(
                    ".agents/skills/build/SKILL.md: frontmatter is not valid YAML: cannot convert "
                    f"'{value}' with the tag !!{tag} (line 2)",
                    result.stdout,
                )
                self.assertIn("Skill frontmatter check FAILED: 1 problem(s).", result.stdout)

    @NEEDS_YAML
    def test_a_tag_with_a_bad_value_in_a_key_or_a_nested_value_fails_as_invalid_yaml(self):
        key = "---\nname: build\ndescription: Does build.\n!!int abc: x\n---\n"
        nested = "---\nname: build\ndescription: Does build.\nowners:\n  - !!float abc\n---\n"
        for folder, text, line in (("key", key, 4), ("nested", nested, 5)):
            with self.subTest(folder=folder):
                result = self.run_check(skill_md(folder, text.replace("name: build", f"name: {folder}")))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(
                    f".agents/skills/{folder}/SKILL.md: frontmatter is not valid YAML: cannot "
                    f"convert 'abc' with the tag",
                    result.stdout,
                )
                self.assertIn(f"(line {line})", result.stdout)

    @NEEDS_YAML
    def test_a_map_tag_on_a_value_that_is_not_a_mapping_fails_as_invalid_yaml(self):
        # PyYAML builds a !!map in a generator: the loader must not take any !!map for a mapping node.
        for value in ("abc", "[a]"):
            with self.subTest(value=value):
                text = f"---\nname: !!map {value}\ndescription: Does build.\n---\n"
                result = self.run_check(skill_md("build", text))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(
                    ".agents/skills/build/SKILL.md: frontmatter is not valid YAML: expected a mapping node",
                    result.stdout,
                )

    @NEEDS_YAML
    def test_the_check_goes_on_to_the_other_skills_after_a_bad_tag_value(self):
        result = self.run_check(
            {
                **skill_md("build", "---\nname: !!int abc\ndescription: Does build.\n---\n"),
                **skill("deploy"),
                **skill_md("flash", "---\nname: flash\ndescription: !!float x\n---\n"),
                **skill_md("test", "---\nname: other\ndescription: Does test.\n---\n"),
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: frontmatter is not valid YAML: cannot convert 'abc' "
            "with the tag !!int (line 2)",
            result.stdout,
        )
        self.assertIn(
            ".agents/skills/flash/SKILL.md: frontmatter is not valid YAML: cannot convert 'x' "
            "with the tag !!float (line 3)",
            result.stdout,
        )
        self.assertIn(
            ".agents/skills/test/SKILL.md: name other is not the folder's name, test", result.stdout
        )
        self.assertIn("Skill frontmatter check FAILED: 3 problem(s).", result.stdout)

    @NEEDS_YAML
    def test_a_tag_with_a_value_it_can_convert_still_passes(self):
        # #117 reports what PyYAML cannot convert; it does not refuse tags in general.
        text = "---\nname: build\ndescription: !!str 42\nweight: !!int 7\nwhen: !!timestamp 2026-12-20\n---\n"
        result = self.run_check(skill_md("build", text))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @NEEDS_YAML
    def test_a_missing_name_or_description_fails_with_its_own_message(self):
        result = self.run_check(
            {
                **skill_md("build", "---\ndescription: Does build.\n---\n"),
                **skill_md("deploy", "---\nname: deploy\n---\n"),
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(".agents/skills/build/SKILL.md: no name in the frontmatter", result.stdout)
        self.assertIn(".agents/skills/deploy/SKILL.md: no description in the frontmatter", result.stdout)
        self.assertIn("Skill frontmatter check FAILED: 2 problem(s).", result.stdout)

    @NEEDS_YAML
    def test_a_name_or_description_that_is_not_text_fails(self):
        # An empty value reads as null, a bare number as a number, a list as a list.
        result = self.run_check(
            {
                **skill_md("build", "---\nname: 42\ndescription:\n---\n"),
                **skill_md("deploy", '---\nname: deploy\ndescription: "  "\n---\n'),
                **skill_md("flash", "---\nname: flash\ndescription: [one, two]\n---\n"),
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for folder, key in (
            ("build", "name"),
            ("build", "description"),
            ("deploy", "description"),
            ("flash", "description"),
        ):
            self.assertIn(
                f".agents/skills/{folder}/SKILL.md: {key} is not text: give it a non-empty string",
                result.stdout,
            )
        self.assertIn("Skill frontmatter check FAILED: 4 problem(s).", result.stdout)

    @NEEDS_YAML
    def test_a_name_that_is_not_the_folders_name_fails(self):
        result = self.run_check(skill_md("build", "---\nname: built\ndescription: Does build.\n---\n"))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: name built is not the folder's name, build", result.stdout
        )

    @NEEDS_YAML
    def test_a_skill_folder_without_skill_md_fails(self):
        result = self.run_check({**skill("build"), ".agents/skills/deploy/notes.md": "# Deploy\n"})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(".agents/skills/deploy: no SKILL.md", result.stdout)

    @NEEDS_YAML
    def test_a_skill_md_that_is_not_utf8_fails(self):
        text = "---\nname: build\ndescription: Caf\xe9.\n---\n"
        result = self.run_check(skill_md("build", text.encode("latin-1")))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(".agents/skills/build/SKILL.md: not UTF-8 text", result.stdout)

    @NEEDS_YAML
    def test_a_byte_order_mark_before_the_frontmatter_fails_with_its_own_message(self):
        # Not "no frontmatter": the block is there, behind the mark a loader may not skip.
        result = self.run_check(skill_md("build", "\ufeff---\nname: build\ndescription: Does build.\n---\n"))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            ".agents/skills/build/SKILL.md: starts with a byte order mark; save it as UTF-8 without one",
            result.stdout,
        )
        self.assertNotIn("no frontmatter", result.stdout)

    @NEEDS_YAML
    def test_a_plain_file_in_the_skills_folder_is_not_a_skill(self):
        result = self.run_check({**skill("build"), ".agents/skills/README.md": "# Skills\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skill frontmatter check PASSED: 1 skills.", result.stdout)

    @NEEDS_YAML
    def test_skills_with_a_right_frontmatter_pass(self):
        # A quoted description may hold ": ", as the repo's own skills do.
        result = self.run_check(
            {**skill("build"), **skill("deploy", description='"Deploy: the release ZIP."')}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skill frontmatter check PASSED: 2 skills.", result.stdout)

    @NEEDS_YAML
    def test_the_repos_own_skills_pass(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skill frontmatter check PASSED:", result.stdout)

    def test_without_pyyaml_it_fails_with_the_esp_idf_environment_message(self):
        # A yaml package first on the path that cannot be imported, as in a Python without PyYAML.
        stub = tempfile.TemporaryDirectory()
        self.addCleanup(stub.cleanup)
        (Path(stub.name) / "yaml").mkdir()
        (Path(stub.name) / "yaml" / "__init__.py").write_text(
            "raise ModuleNotFoundError(\"No module named 'yaml'\", name='yaml')\n", encoding="utf-8"
        )
        result = self.run_check(skill("build"), env={**os.environ, "PYTHONPATH": stub.name})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(
            "Error: PyYAML is missing. Run this check in ESP-IDF's Python environment", result.stderr
        )
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
