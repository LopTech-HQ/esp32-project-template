"""Tests for scripts/checks/check_skill_links.py (one link in .claude/skills/ per skill in .agents/skills/).

Each test builds a small git repository with a copy of the check, the given files and the given symlinks, runs
the check there the way CI does, and reads its exit code and report.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_skill_links.py"


def skill(name):
    """The files of a skill folder named name."""
    return {f".agents/skills/{name}/SKILL.md": f"---\nname: {name}\ndescription: Does {name}.\n---\n"}


class CheckSkillLinksTests(unittest.TestCase):
    def run_check(self, files, links):
        """Track files and links ({link path: target}) in a new repository and run the check on it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        for rel, text in files.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        for rel, target in links.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, path)
        (repo / "scripts" / "checks").mkdir(parents=True, exist_ok=True)
        shutil.copy(SCRIPT, repo / "scripts" / "checks" / SCRIPT.name)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        return subprocess.run(
            [sys.executable, str(repo / "scripts" / "checks" / SCRIPT.name)],
            cwd=repo,
            capture_output=True,
            text=True,
        )

    def test_a_skill_without_a_link_fails(self):
        result = self.run_check(
            {**skill("build"), **skill("deploy")}, {".claude/skills/build": "../../.agents/skills/build"}
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(".agents/skills/deploy: no link in .claude/skills/", result.stdout)
        self.assertNotIn(".agents/skills/build:", result.stdout)

    def test_a_tree_with_a_relative_link_per_skill_passes(self):
        result = self.run_check(
            {**skill("build"), **skill("deploy")},
            {
                ".claude/skills/build": "../../.agents/skills/build",
                ".claude/skills/deploy": "../../.agents/skills/deploy",
            },
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Skill link check PASSED: 2 skills.", result.stdout)

    def test_a_broken_link_fails(self):
        result = self.run_check(
            {**skill("build")},
            {
                ".claude/skills/build": "../../.agents/skills/build",
                ".claude/skills/gone": "../../.agents/skills/gone",
            },
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(".claude/skills/gone: broken link to ../../.agents/skills/gone", result.stdout)

    def test_a_link_to_another_skill_fails(self):
        result = self.run_check(
            {**skill("build"), **skill("deploy")},
            {
                ".claude/skills/build": "../../.agents/skills/build",
                ".claude/skills/deploy": "../../.agents/skills/build",
            },
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            ".claude/skills/deploy: links to .agents/skills/build, not to .agents/skills/deploy",
            result.stdout,
        )

    def test_an_absolute_link_fails(self):
        # It resolves on the machine that made it, and is broken in every other clone.
        result = self.run_check(
            {**skill("build")}, {".claude/skills/build": "/home/dev/repo/.agents/skills/build"}
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            ".claude/skills/build: absolute link /home/dev/repo/.agents/skills/build, use "
            "../../.agents/skills/build",
            result.stdout,
        )

    def test_a_skill_folder_in_claude_skills_fails(self):
        # Only Claude Code would find it.
        result = self.run_check({".claude/skills/local/SKILL.md": "---\nname: local\n---\n"}, {})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(".claude/skills/local: not a link; a skill goes in .agents/skills/local", result.stdout)

    def test_a_plain_file_in_either_folder_is_not_a_skill(self):
        result = self.run_check(
            {
                **skill("build"),
                ".agents/skills/README.md": "# Skills\n",
                ".claude/skills/README.md": "# Links\n",
            },
            {".claude/skills/build": "../../.agents/skills/build"},
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Skill link check PASSED: 1 skills.", result.stdout)


if __name__ == "__main__":
    unittest.main()
