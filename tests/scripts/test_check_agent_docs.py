"""Tests for scripts/checks/check_agent_docs.py: dead references in the agent docs, and the skills the docs
name.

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
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_agent_docs.py"

# Files every test repository holds, so the paths the docs name have a top-level folder to start from.
BASE_FILES = {
    "docs/standards/coding-standards.md": "# Coding Standards\n",
    "scripts/checks/lint.sh": "#!/bin/bash\n",
}


class CheckerRun:
    """Runs the checker in a new repository; mixed into each TestCase below."""

    def run_checker(self, files):
        """Track BASE_FILES and files in a new repository and run the checker on it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        for rel, text in {**BASE_FILES, **files}.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        shutil.copy(SCRIPT, repo / "scripts" / "checks" / SCRIPT.name)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        return subprocess.run(
            [sys.executable, str(repo / "scripts" / "checks" / SCRIPT.name)],
            cwd=repo,
            capture_output=True,
            text=True,
        )


class CheckAgentDocsTests(CheckerRun, unittest.TestCase):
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
        result = self.run_checker(
            {
                "CLAUDE.md": "# Claude Code\n\n@AGENTS.md\n",
                "AGENTS.md": "# Agents\n\nRules: `docs/standards/coding-standards.md`.\n",
            }
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Agent doc check PASSED: 3 docs.", result.stdout)

    def test_dead_import_in_claude_md_is_reported(self):
        result = self.run_checker({"CLAUDE.md": "# Claude Code\n\n@AGENT.md\n", "AGENTS.md": "# Agents\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("CLAUDE.md:3: import @AGENT.md: not in the repo", result.stdout)

    def test_slash_command_with_a_skill_folder_passes(self):
        result = self.run_checker(
            {
                "AGENTS.md": "# Agents\n\nStart with `/new-project`.\n",
                ".agents/skills/new-project/SKILL.md": "---\nname: new-project\n---\n",
            }
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_slash_command_without_a_skill_folder_is_reported(self):
        result = self.run_checker({"AGENTS.md": "# Agents\n\nStart with `/new-project`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "AGENTS.md:3: slash command /new-project: no skill .agents/skills/new-project/", result.stdout
        )

    def test_slash_command_with_only_a_claude_command_file_is_reported(self):
        # Only Claude Code reads .claude/commands/; a shared skill goes in .agents/skills/ (ADR 0004).
        result = self.run_checker(
            {
                "AGENTS.md": "# Agents\n\nStart with `/new-project`.\n",
                ".claude/commands/new-project.md": "# New Project\n",
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "AGENTS.md:3: slash command /new-project: no skill .agents/skills/new-project/", result.stdout
        )

    def test_plugin_skills_of_the_flows_pass(self):
        flows = (
            "# Agents\n\n"
            "New project: `/wayfinder`, `/to-spec`, `/to-tickets`, `/implement-spec`.\n"
            "Change: `/grill-with-docs`, `/triage`, `/implement`, `/tdd`.\n"
            "Bug: `/diagnosing-bugs`.\n"
        )
        result = self.run_checker({"AGENTS.md": flows})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_plugin_review_skill_named_in_full_passes(self):
        result = self.run_checker(
            {"AGENTS.md": "# Agents\n\nReview with `/mattpocock-skills:code-review`.\n"}
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_review_skill_by_its_short_name_is_reported(self):
        # Claude Code ships its own /code-review, so the docs name the plugin's in full.
        result = self.run_checker({"AGENTS.md": "# Agents\n\nReview with `/code-review`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "AGENTS.md:3: slash command /code-review: no skill .agents/skills/code-review/", result.stdout
        )

    def test_unknown_plugin_skill_named_in_full_is_reported(self):
        result = self.run_checker(
            {"AGENTS.md": "# Agents\n\nReview with `/mattpocock-skills:no-such-skill`.\n"}
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "AGENTS.md:3: slash command /mattpocock-skills:no-such-skill: not a known plugin skill",
            result.stdout,
        )

    def test_dead_path_in_a_skill_is_reported(self):
        skill = ".agents/skills/new-project/SKILL.md"
        result = self.run_checker({skill: "---\nname: new-project\n---\n\nRead `docs/standards/gone.md`.\n"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(f"{skill}:5: path docs/standards/gone.md: not in the repo", result.stdout)


# --- Skill names across the README, AGENTS.md and the usage guide ---

SKILL_ROWS = [
    ("`/new-project`", "Set up a copy of the template as a new project"),
    ("`/triage`", "Check an issue and write the agent brief"),
    ("`/tdd`", "Write a failing test first, then the code that passes it"),
]
GUIDE = "docs/agent-usage-guide.md"


def skill_table(rows):
    """A skill table as the README and AGENTS.md write it, starting on the doc's line 5."""
    lines = ["| Skill | Purpose |", "|---|---|"] + [f"| {skill} | {purpose} |" for skill, purpose in rows]
    return "\n".join(lines) + "\n"


def skill_docs(
    readme_rows=SKILL_ROWS,
    agents_rows=SKILL_ROWS,
    guide_skills=("/new-project", "/triage", "/tdd"),
    readme_extra="",
):
    """The three docs that name the skills, plus the repo skill's folder, as run_checker takes them."""
    guide_flow = ", ".join(f"`{skill}`" for skill in guide_skills)
    return {
        "README.md": f"# Project\n\n## Skills\n\n{skill_table(readme_rows)}{readme_extra}",
        "AGENTS.md": f"# Agents\n\n## Skills\n\n{skill_table(agents_rows)}",
        GUIDE: f"# Agent Usage Guide\n\nThe flow: {guide_flow}.\n",
        ".agents/skills/new-project/SKILL.md": "---\nname: new-project\n---\n",
    }


class SkillNamesTests(CheckerRun, unittest.TestCase):
    def test_skill_missing_from_the_usage_guide_is_reported(self):
        result = self.run_checker(skill_docs(guide_skills=("/new-project", "/tdd")))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            f"{GUIDE}: skill /triage: not named here, but README.md:8, AGENTS.md:8 name it", result.stdout
        )

    def test_skill_missing_from_the_readme_is_reported(self):
        result = self.run_checker(skill_docs(readme_rows=SKILL_ROWS[:2]))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            f"README.md: skill /tdd: not named here, but AGENTS.md:9, {GUIDE}:3 name it", result.stdout
        )

    def test_skill_missing_from_agents_md_is_reported(self):
        result = self.run_checker(skill_docs(agents_rows=SKILL_ROWS[1:]))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            f"AGENTS.md: skill /new-project: not named here, but README.md:7, {GUIDE}:3 name it",
            result.stdout,
        )

    def test_word_changed_in_a_skill_table_row_is_reported(self):
        rows = SKILL_ROWS[:2] + [("`/tdd`", "Write a failing test first, then code that passes it")]
        result = self.run_checker(skill_docs(readme_rows=rows))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "README.md:9: skill table row /tdd: "
            '"Write a failing test first, then code that passes it" differs from AGENTS.md:9: '
            '"Write a failing test first, then the code that passes it"',
            result.stdout,
        )

    def test_row_missing_from_one_skill_table_is_reported(self):
        # The README still names /tdd, in prose, so only the table comparison catches the missing row.
        result = self.run_checker(skill_docs(readme_rows=SKILL_ROWS[:2], readme_extra="\nThen `/tdd`.\n"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("README.md: skill table has no row /tdd, but AGENTS.md:9 has one", result.stdout)

    def test_skill_cell_changed_in_a_skill_table_row_is_reported(self):
        rows = SKILL_ROWS[:2] + [("/tdd", SKILL_ROWS[2][1])]
        result = self.run_checker(skill_docs(readme_rows=rows))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "README.md:9: skill table row /tdd: "
            '"/tdd | Write a failing test first, then the code that passes it" '
            "differs from AGENTS.md:9: "
            '"`/tdd` | Write a failing test first, then the code that passes it"',
            result.stdout,
        )

    def test_skill_tables_that_differ_only_in_padding_pass(self):
        # AGENTS.md pads its table to line the columns up; the README does not.
        docs = skill_docs()
        docs["AGENTS.md"] = docs["AGENTS.md"].replace("| `/tdd` |", "|   `/tdd`        |")
        result = self.run_checker(docs)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_host_paths_in_the_readme_are_not_skills(self):
        host = "\nThe board is `/dev/ttyUSB0`; the container binds `/dev` and `/run/udev`.\n"
        result = self.run_checker(skill_docs(readme_extra=host))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Agent doc check PASSED", result.stdout)

    def test_dead_path_in_the_readme_is_reported(self):
        # README.md is the first line after the skill table: line 5 header, 6 rule, 7-9 rows, 10 blank.
        result = self.run_checker(skill_docs(readme_extra="\nRun `scripts/gone.sh` first.\n"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("README.md:11: path scripts/gone.sh: not in the repo", result.stdout)

    def test_dead_path_in_a_readme_link_is_reported(self):
        result = self.run_checker(skill_docs(readme_extra="\nSee [the rules](docs/standards/gone.md).\n"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("README.md:11: path docs/standards/gone.md: not in the repo", result.stdout)

    def test_existing_paths_in_the_readme_pass(self):
        extra = "\nRun `scripts/checks/lint.sh`; the rules are in `docs/standards/`.\n"
        result = self.run_checker(skill_docs(readme_extra=extra))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_host_paths_and_claude_commands_in_the_readme_pass(self):
        # Only a relative path is a repo path in the README, and Claude Code's own commands are not skills.
        host = (
            "\nThe board is `/dev/ttyUSB0`; the container binds `/dev`, `/run/udev`, `/tmp/.X11-unix`.\n"
            "A host path that starts like a repo folder is still a host path: `/scripts/gone.sh`.\n"
            "Reload the plugins with `/reload-plugins`.\n"
        )
        result = self.run_checker(skill_docs(readme_extra=host))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Agent doc check PASSED", result.stdout)

    def test_readme_line_that_looks_like_an_import_is_not_one(self):
        result = self.run_checker(skill_docs(readme_extra="\n@gone.md\n"))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_readme_without_a_skill_table_is_reported(self):
        docs = skill_docs()
        docs["README.md"] = "# Project\n\nSkills: `/new-project`, `/triage`, `/tdd`.\n"
        result = self.run_checker(docs)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("README.md: no skill table (a table headed | Skill | Purpose |)", result.stdout)

    def test_skill_tables_with_renamed_headers_are_reported(self):
        # Renaming both headers must not switch the skill check off.
        docs = skill_docs()
        for doc in ("README.md", "AGENTS.md"):
            docs[doc] = docs[doc].replace("| Skill | Purpose |", "| Command | Purpose |")
        result = self.run_checker(docs)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("README.md: no skill table (a table headed | Skill | Purpose |)", result.stdout)
        self.assertIn("AGENTS.md: no skill table (a table headed | Skill | Purpose |)", result.stdout)

    def test_rows_in_another_order_are_reported(self):
        rows = [SKILL_ROWS[1], SKILL_ROWS[0], SKILL_ROWS[2]]
        result = self.run_checker(skill_docs(readme_rows=rows))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "README.md:7: skill table row 1 is /triage, but AGENTS.md:7 has /new-project there", result.stdout
        )

    def test_duplicate_row_is_reported(self):
        result = self.run_checker(skill_docs(readme_rows=SKILL_ROWS + [SKILL_ROWS[2]]))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "README.md:10: skill table row /tdd: a second row for this skill (the first is on line 9)",
            result.stdout,
        )

    def test_header_changed_in_a_skill_table_is_reported(self):
        docs = skill_docs()
        docs["README.md"] = docs["README.md"].replace("| Skill | Purpose |", "| Skill | What it does |")
        result = self.run_checker(docs)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            'README.md:5: skill table header "Skill | What it does" differs from AGENTS.md:5: '
            '"Skill | Purpose"',
            result.stdout,
        )

    def test_missing_readme_is_reported(self):
        docs = skill_docs()
        del docs["README.md"]
        result = self.run_checker(docs)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "README.md: not in the repo, but it is one of the docs that name the skills", result.stdout
        )

    def test_missing_usage_guide_is_reported(self):
        docs = skill_docs()
        del docs[GUIDE]
        result = self.run_checker(docs)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            f"{GUIDE}: not in the repo, but it is one of the docs that name the skills", result.stdout
        )
        self.assertNotIn(f"{GUIDE}: skill", result.stdout)


if __name__ == "__main__":
    unittest.main()
