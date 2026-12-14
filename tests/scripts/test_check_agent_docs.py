"""Tests for scripts/check_agent_docs.py (dead references in the agent docs).

Each test builds a small git repository with a copy of the checker and the given files, runs the checker there
the way CI does, and reads its exit code and report.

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
SCRIPT = REPO_ROOT / "scripts" / "check_agent_docs.py"

# Files every test repository holds, so the paths the docs name have a top-level folder to start from.
BASE_FILES = {
    "docs/standards/coding-standards.md": "# Coding Standards\n",
    "scripts/lint.sh": "#!/bin/bash\n",
}


class CheckAgentDocsTests(unittest.TestCase):
    def run_checker(self, files):
        """Track BASE_FILES and files in a new repository and run the checker on it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        for rel, text in {**BASE_FILES, **files}.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        shutil.copy(SCRIPT, repo / "scripts" / SCRIPT.name)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        return subprocess.run([sys.executable, str(repo / "scripts" / SCRIPT.name)], cwd=repo,
                              capture_output=True, text=True)

    def test_dead_path_in_agents_md_is_reported(self):
        result = self.run_checker({"AGENTS.md": "# Agents\n\nRun `scripts/gone.sh` first.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("AGENTS.md:3: path scripts/gone.sh: not in the repo", result.stdout)

    def test_dead_path_in_a_standards_doc_is_reported(self):
        doc = "docs/standards/testing-strategy.md"
        result = self.run_checker({doc: "# Testing\n\nSee `docs/standards/gone.md`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f"{doc}:3: path docs/standards/gone.md: not in the repo", result.stdout)

    def test_claude_md_import_of_agents_md_passes(self):
        result = self.run_checker({"CLAUDE.md": "# Claude Code\n\n@AGENTS.md\n",
                                   "AGENTS.md": "# Agents\n\nRules: `docs/standards/coding-standards.md`.\n"})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Agent doc check PASSED: 3 docs.", result.stdout)

    def test_dead_import_in_claude_md_is_reported(self):
        result = self.run_checker({"CLAUDE.md": "# Claude Code\n\n@AGENT.md\n", "AGENTS.md": "# Agents\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("CLAUDE.md:3: import @AGENT.md: not in the repo", result.stdout)

    def test_slash_command_with_a_skill_folder_passes(self):
        result = self.run_checker({"AGENTS.md": "# Agents\n\nStart with `/new-project`.\n",
                                   ".agents/skills/new-project/SKILL.md": "---\nname: new-project\n---\n"})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_slash_command_without_a_skill_folder_is_reported(self):
        result = self.run_checker({"AGENTS.md": "# Agents\n\nStart with `/new-project`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("AGENTS.md:3: slash command /new-project: no skill .agents/skills/new-project/",
                      result.stdout)

    def test_slash_command_with_only_a_claude_command_file_is_reported(self):
        # Only Claude Code reads .claude/commands/; a shared skill goes in .agents/skills/ (ADR 0004).
        result = self.run_checker({"AGENTS.md": "# Agents\n\nStart with `/new-project`.\n",
                                   ".claude/commands/new-project.md": "# New Project\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("AGENTS.md:3: slash command /new-project: no skill .agents/skills/new-project/",
                      result.stdout)

    def test_plugin_skills_of_the_flows_pass(self):
        flows = ("# Agents\n\n"
                 "New project: `/wayfinder`, `/to-spec`, `/to-tickets`, `/implement-spec`.\n"
                 "Change: `/grill-with-docs`, `/triage`, `/implement`, `/tdd`.\n"
                 "Bug: `/diagnosing-bugs`.\n")
        result = self.run_checker({"AGENTS.md": flows})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_plugin_review_skill_named_in_full_passes(self):
        result = self.run_checker({"AGENTS.md": "# Agents\n\nReview with `/mattpocock-skills:code-review`.\n"})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_review_skill_by_its_short_name_is_reported(self):
        # Claude Code ships its own /code-review, so the docs name the plugin's in full.
        result = self.run_checker({"AGENTS.md": "# Agents\n\nReview with `/code-review`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("AGENTS.md:3: slash command /code-review: no skill .agents/skills/code-review/",
                      result.stdout)

    def test_unknown_plugin_skill_named_in_full_is_reported(self):
        result = self.run_checker({"AGENTS.md": "# Agents\n\nReview with `/mattpocock-skills:no-such-skill`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("AGENTS.md:3: slash command /mattpocock-skills:no-such-skill: not a known plugin skill",
                      result.stdout)

    def test_dead_path_in_a_skill_is_reported(self):
        skill = ".agents/skills/new-project/SKILL.md"
        result = self.run_checker({skill: "---\nname: new-project\n---\n\nRead `docs/standards/gone.md`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f"{skill}:5: path docs/standards/gone.md: not in the repo", result.stdout)


if __name__ == "__main__":
    unittest.main()
