"""Tests for scripts/checks/check_part_skills.py (the Part skills PR check: every part skill whose PDF is
committed is proved against it).

Every test runs the script at its command line, the way CI does, on a skills folder the test builds: part
skills made like the ones /datasheet-to-part-skill writes, with the short PDFs and the facts of
test_datasheet.py. A test that reads a PDF needs pdftotext, which the dev image has; REQUIRE_PDFTOTEXT=1, set
by the Script tests PR check, turns a missing pdftotext into failures there, never skips.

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

# The fixtures of the datasheet script's own tests: the PDFs, the facts, the SKILL.md. Run from tests/scripts,
# as the line above does, so unittest finds test_datasheet there.
from test_datasheet import ERRATA_PAGES, DATASHEET_PAGES, SKILL_MD, good_facts, pdf_of_pages, text_ops

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "checks" / "check_part_skills.py"
needs_pdftotext = unittest.skipIf(
    shutil.which("pdftotext") is None and os.environ.get("REQUIRE_PDFTOTEXT") != "1",
    "pdftotext is missing: run these in the dev image, which has it",
)


class PartSkillsCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.skills = Path(tmp.name) / "skills"
        self.skills.mkdir()
        self.datasheet = pdf_of_pages([text_ops(lines) for lines in DATASHEET_PAGES])
        self.errata = pdf_of_pages([text_ops(lines) for lines in ERRATA_PAGES])

    def part_skill(self, name, facts=None, pdfs=("datasheet", "errata")):
        """Write .agents/skills/<name>/ like a part skill, with the PDFs named in pdfs under source/."""
        folder = self.skills / name
        (folder / "references").mkdir(parents=True)
        (folder / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
        facts = good_facts(self.datasheet, self.errata) if facts is None else facts
        (folder / "references" / "facts.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
        (folder / "source").mkdir()
        for pdf in pdfs:
            (folder / "source" / f"{pdf}.pdf").write_bytes(
                self.datasheet if pdf == "datasheet" else self.errata
            )
        return folder

    def bad_facts(self):
        """The good facts, with a quote the datasheet's page does not have."""
        facts = good_facts(self.datasheet, self.errata)
        facts["facts"][0]["quote"] = "Supply voltage VDD 1.2 V to 5.5 V"
        return facts

    def check(self, *args, env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--skills", str(self.skills), *args],
            capture_output=True,
            text=True,
            env=env,
        )


@needs_pdftotext
class CheckedTests(PartSkillsCase):
    def test_a_part_skill_with_its_pdf_is_checked_and_passes(self):
        self.part_skill("part-sensor")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("part-sensor: checked", result.stdout)
        self.assertIn("Part skills check PASSED: 1 checked, 0 not checked", result.stdout)

    def test_a_quote_the_pdf_lacks_fails_the_job_naming_the_part_skill_and_the_fact(self):
        self.part_skill("part-sensor", self.bad_facts())
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("part-sensor: FAILED", result.stdout)
        self.assertIn("vdd-range: quote not found on datasheet page 1", result.stdout)
        self.assertIn("Part skills check FAILED: 1 of 1 part skills", result.stdout)

    def test_every_part_skill_is_checked_and_a_good_one_does_not_hide_a_bad_one(self):
        self.part_skill("part-good")
        self.part_skill("part-bad", self.bad_facts())
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("part-good: checked", result.stdout)
        self.assertIn("part-bad: FAILED", result.stdout)
        self.assertIn("Part skills check FAILED: 1 of 2 part skills", result.stdout)

    def test_a_part_skill_with_no_committed_pdf_is_listed_as_not_checked_and_does_not_fail(self):
        self.part_skill("part-sensor", pdfs=())
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(
            "part-sensor: NOT CHECKED, its PDF is not committed: source/datasheet.pdf, source/errata.pdf",
            result.stdout,
        )
        self.assertIn("Part skills check PASSED: 0 checked, 1 not checked", result.stdout)

    def test_a_part_skill_with_only_some_of_its_pdfs_is_not_checked_and_names_the_missing_one(self):
        self.part_skill("part-sensor", pdfs=("datasheet",))
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("part-sensor: NOT CHECKED, its PDF is not committed: source/errata.pdf", result.stdout)

    def test_a_part_skill_not_checked_does_not_hide_one_that_fails(self):
        self.part_skill("part-public", pdfs=())
        self.part_skill("part-bad", self.bad_facts())
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("part-public: NOT CHECKED", result.stdout)
        self.assertIn("part-bad: FAILED", result.stdout)

    def test_a_part_skill_with_a_broken_facts_file_fails(self):
        folder = self.part_skill("part-sensor")
        (folder / "references" / "facts.json").write_text("{not json", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("part-sensor: ERROR", result.stdout)
        self.assertIn("not JSON", result.stdout)

    def test_a_part_skill_with_no_facts_file_fails(self):
        folder = self.part_skill("part-sensor")
        (folder / "references" / "facts.json").unlink()
        result = self.check()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("part-sensor: ERROR", result.stdout)
        self.assertIn("facts.json not found", result.stdout)

    def test_skills_that_are_not_part_skills_are_left_alone(self):
        for name in ("datasheet-to-part-skill", "new-project", "sensor"):
            (self.skills / name).mkdir()
        (self.skills / "part-notes.md").write_text("A file, not a skill folder.\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skills check PASSED: no part skills to check", result.stdout)


class NothingToCheckTests(PartSkillsCase):
    def test_a_skills_folder_with_no_part_skill_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skills check PASSED: no part skills to check", result.stdout)

    def test_a_missing_skills_folder_passes(self):
        shutil.rmtree(self.skills)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skills check PASSED: no part skills to check", result.stdout)

    def test_the_template_itself_passes_at_its_default_folder(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, cwd="/")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skills check PASSED", result.stdout)

    def test_without_pdftotext_a_part_skill_with_its_pdf_is_an_error_saying_where_to_run(self):
        self.part_skill("part-sensor")
        empty = self.skills.parent / "no-programs"
        empty.mkdir()
        result = self.check(env={**os.environ, "PATH": str(empty)})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("part-sensor: ERROR", result.stdout)
        self.assertIn("pdftotext not found", result.stdout)
        self.assertIn("Part skills check FAILED", result.stdout)

    def test_a_part_skill_with_no_pdf_needs_no_pdftotext(self):
        self.part_skill("part-sensor", pdfs=())
        empty = self.skills.parent / "no-programs"
        empty.mkdir()
        result = self.check(env={**os.environ, "PATH": str(empty)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
