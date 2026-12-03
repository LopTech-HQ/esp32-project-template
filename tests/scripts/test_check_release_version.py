"""Tests for scripts/check_release_version.py (the release gate).

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_release_version as gate  # noqa: E402

CHANGELOG_1_2_0 = """# Changelog

## [Unreleased]

## [1.2.0] - 2026-12-01

### Fixed

- Something.

## [1.1.0] - 2026-11-01

## [1.0.0] - 2026-10-01

[Unreleased]: https://example.com/compare/v1.2.0...HEAD
[1.2.0]: https://example.com/compare/v1.1.0...v1.2.0
"""


class VersionKeyTests(unittest.TestCase):
    def test_semver_precedence(self):
        self.fail("Deliberate script test break for the PR checks proof (#14)")
        ordered = [
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0-alpha.beta",
            "1.0.0-beta.2",
            "1.0.0-beta.11",
            "1.0.0",
            "1.0.1",
            "1.10.0",
            "2.0.0",
        ]
        keys = [gate.version_key(version) for version in ordered]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(set(map(repr, keys))), len(keys))

    def test_invalid_versions(self):
        for version in ["", "1.2", "v1.2.3", "1.2.3+build", "01.2.3", "1.2.3-", "1.2.3 "]:
            with self.subTest(version=version):
                self.assertIsNone(gate.version_key(version))


class CheckTests(unittest.TestCase):
    def test_consistent_release_passes(self):
        self.assertEqual(gate.check("1.2.0\n", CHANGELOG_1_2_0, {"v1.2.0"}), [])

    def test_prerelease_passes(self):
        changelog = CHANGELOG_1_2_0.replace(
            "## [Unreleased]\n", "## [Unreleased]\n\n## [1.3.0-rc.1] - 2026-12-02\n"
        )
        self.assertEqual(gate.check("1.3.0-rc.1", changelog, {"v1.3.0-rc.1"}), [])

    def test_tag_missing(self):
        errors = gate.check("1.2.0", CHANGELOG_1_2_0, {"v1.1.0"})
        self.assertEqual(len(errors), 1)
        self.assertIn("Tag v1.2.0 does not point at HEAD (tags on HEAD: v1.1.0)", errors[0])

    def test_version_file_and_changelog_disagree(self):
        errors = gate.check("1.2.1", CHANGELOG_1_2_0, {"v1.2.1"})
        self.assertEqual(errors, ["The newest CHANGELOG.md entry is [1.2.0], but version.txt says 1.2.1."])

    def test_unreleased_not_empty(self):
        changelog = CHANGELOG_1_2_0.replace(
            "## [Unreleased]\n", "## [Unreleased]\n\n### Added\n\n- New thing.\n"
        )
        errors = gate.check("1.2.0", changelog, {"v1.2.0"})
        self.assertEqual(len(errors), 1)
        self.assertIn("[Unreleased] is not empty", errors[0])

    def test_unreleased_with_only_headings_comments_and_links_counts_as_empty(self):
        changelog = "## [Unreleased]\n\n### Added\n\n<!-- add entries\nhere -->\n\n## [0.1.0] - 2026-12-01\n"
        self.assertEqual(gate.check("0.1.0", changelog, {"v0.1.0"}), [])
        link_only = "## [Unreleased]\n\n[Unreleased]: https://example.com/compare/v0.1.0...HEAD\n"
        errors = gate.check("0.1.0", link_only, {"v0.1.0"})
        self.assertFalse(any("[Unreleased] is not empty" in error for error in errors), errors)

    def test_no_unreleased_section(self):
        changelog = CHANGELOG_1_2_0.replace("## [Unreleased]\n", "")
        self.assertIn(
            "CHANGELOG.md has no '## [Unreleased]' section.", gate.check("1.2.0", changelog, {"v1.2.0"})
        )

    def test_no_release_entry(self):
        errors = gate.check("0.1.0", "# Changelog\n\n## [Unreleased]\n", {"v0.1.0"})
        self.assertEqual(len(errors), 1)
        self.assertIn("has no release entry", errors[0])

    def test_newest_entry_yanked(self):
        changelog = CHANGELOG_1_2_0.replace("## [1.2.0] - 2026-12-01", "## [1.2.0] - 2026-12-01 [YANKED]")
        errors = gate.check("1.2.0", changelog, {"v1.2.0"})
        self.assertEqual(len(errors), 1)
        self.assertIn("marked [YANKED]", errors[0])

    def test_reused_yanked_version(self):
        changelog = CHANGELOG_1_2_0.replace(
            "## [1.1.0] - 2026-11-01", "## [1.2.0] - 2026-11-15 [YANKED]\n\n## [1.1.0] - 2026-11-01"
        )
        errors = gate.check("1.2.0", changelog, {"v1.2.0"})
        self.assertEqual(len(errors), 1)
        self.assertIn("not higher than the older entry [1.2.0] (yanked)", errors[0])

    def test_version_lower_than_older_entry(self):
        changelog = CHANGELOG_1_2_0.replace("## [1.2.0] - 2026-12-01", "## [1.0.5] - 2026-12-01")
        errors = gate.check("1.0.5", changelog, {"v1.0.5"})
        self.assertEqual(len(errors), 1)
        self.assertIn("not higher than the older entry [1.1.0]", errors[0])

    def test_invalid_version_file(self):
        for text in ["", "v1.2.0", "1.2.0\n1.3.0\n", "1.2.0+dev"]:
            with self.subTest(text=text):
                errors = gate.check(text, CHANGELOG_1_2_0, {"v1.2.0"})
                self.assertEqual(len(errors), 1)
                self.assertIn("version.txt must hold one version", errors[0])

    def test_every_failure_is_reported(self):
        changelog = CHANGELOG_1_2_0.replace("## [Unreleased]\n", "## [Unreleased]\n\n- Pending.\n")
        self.assertEqual(len(gate.check("1.2.1", changelog, set())), 3)

    def test_unreleased_entries_hidden_in_other_layouts_are_found(self):
        layouts = {
            "plain ## heading": "## [Unreleased]\n\n## Notes\n\n- Pending.\n",
            "text on a ### line": "## [Unreleased]\n\n### Added - feature X\n",
            "second [Unreleased]": "## [Unreleased]\n\n- Pending.\n\n## [Unreleased]\n",
        }
        for name, unreleased in layouts.items():
            with self.subTest(layout=name):
                changelog = CHANGELOG_1_2_0.replace("## [Unreleased]\n", unreleased)
                errors = gate.check("1.2.0", changelog, {"v1.2.0"})
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("[Unreleased]", errors[0])

    def test_version_longer_than_the_image_keeps(self):
        version = "1.3.0-" + "a" * 26  # 32 characters
        changelog = CHANGELOG_1_2_0.replace(
            "## [Unreleased]\n", f"## [Unreleased]\n\n## [{version}] - 2026-12-02\n"
        )
        errors = gate.check(version, changelog, {f"v{version}"})
        self.assertEqual(len(errors), 1)
        self.assertIn("longer than 31 characters", errors[0])
        self.assertEqual(
            gate.check(version[:-1], changelog.replace(version, version[:-1]), {f"v{version[:-1]}"}), []
        )


class CommandLineTests(unittest.TestCase):
    """Runs the script against a real git repository, as build_release.sh does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        (self.repo / "version.txt").write_text("1.2.0\n")
        (self.repo / "CHANGELOG.md").write_text(CHANGELOG_1_2_0)
        self.git("add", ".")
        self.git("commit", "-q", "-m", "Release 1.2.0")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def run_gate(self):
        script = REPO_ROOT / "scripts" / "check_release_version.py"
        return subprocess.run(
            [sys.executable, str(script), "--repo", str(self.repo)],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_untagged_head_fails(self):
        result = self.run_gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Tag v1.2.0 does not point at HEAD (tags on HEAD: none)", result.stderr)

    def test_tagged_head_passes(self):
        self.git("tag", "-a", "v1.2.0", "-m", "Release v1.2.0")
        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Release check passed: v1.2.0", result.stdout)

    def test_file_not_committed_fails(self):
        # Still on disk, but untracked: only the committed file counts
        self.git("rm", "-q", "--cached", "CHANGELOG.md")
        self.git("commit", "-q", "-m", "Untrack changelog")
        self.assertTrue((self.repo / "CHANGELOG.md").exists())
        self.git("tag", "-a", "v1.2.0", "-m", "Release v1.2.0")
        result = self.run_gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("CHANGELOG.md is not committed at HEAD", result.stderr)

    def test_uncommitted_changes_fail(self):
        self.git("tag", "-a", "v1.2.0", "-m", "Release v1.2.0")
        (self.repo / "main.cpp").write_text("int main() {}\n")
        self.git("add", "main.cpp")
        result = self.run_gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Uncommitted changes to tracked files: main.cpp", result.stderr)

    def test_uncommitted_version_edit_does_not_pass_as_the_tagged_release(self):
        # The tag v1.3.0 sits on a commit whose files say 1.2.0; editing them on disk must not pass
        self.git("tag", "-a", "v1.3.0", "-m", "Release v1.3.0")
        (self.repo / "version.txt").write_text("1.3.0\n")
        changelog = CHANGELOG_1_2_0.replace(
            "## [Unreleased]\n", "## [Unreleased]\n\n## [1.3.0] - 2026-12-02\n"
        )
        (self.repo / "CHANGELOG.md").write_text(changelog)
        result = self.run_gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Uncommitted changes to tracked files", result.stderr)
        self.assertIn("Tag v1.2.0 does not point at HEAD (tags on HEAD: v1.3.0)", result.stderr)

    def test_untracked_files_are_allowed(self):
        self.git("tag", "-a", "v1.2.0", "-m", "Release v1.2.0")
        (self.repo / "build_release").mkdir()
        (self.repo / "build_release" / "app.bin").write_bytes(b"\0")
        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
