"""Tests for the secrets scan: scripts/checks/check_secrets.sh, and the commit hook (.githooks/pre-commit)
using it.

Each test makes a new git repo in a temporary folder, outside the checkout, with a copy of the hook and the
scan, and runs them there the way a commit and CI do. The keys and tokens they find are generated at run
time and deleted with the folder: no key-shaped text is ever written into this repo, not even here.

The scan runs gitleaks: the GITLEAKS environment variable names it, else gitleaks on PATH. The tests that
need it are skipped, with the reason, where it is missing, such as a bare host. The Secrets and Script tests
PR checks set REQUIRE_GITLEAKS=1, which turns a missing gitleaks into a failure, so there they always run: the
dev image has gitleaks.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import os
import re
import secrets
import shutil
import string
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK = REPO_ROOT / ".githooks" / "pre-commit"
SCAN = REPO_ROOT / "scripts" / "checks" / "check_secrets.sh"

GITLEAKS = os.environ.get("GITLEAKS") or shutil.which("gitleaks")
NEEDS_GITLEAKS = unittest.skipIf(
    GITLEAKS is None and os.environ.get("REQUIRE_GITLEAKS") != "1",
    "needs gitleaks: set GITLEAKS to its path or put it on PATH (the Secrets and Script tests checks run "
    "these)",
)
MISSING_GITLEAKS = "/nonexistent/gitleaks"


def generated_key(path):
    """Write a new private key in PEM form to path; return the lines of its body, the secret part."""
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(path)], check=True, capture_output=True
    )
    lines = path.read_text(encoding="ascii").splitlines()
    return [line for line in lines if not line.startswith("-----")]


class SecretsScanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / ".githooks").mkdir()
        (self.repo / "scripts" / "checks").mkdir(parents=True, exist_ok=True)
        shutil.copy(HOOK, self.repo / ".githooks" / HOOK.name)
        shutil.copy(SCAN, self.repo / "scripts" / "checks" / SCAN.name)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        if GITLEAKS:
            self.env["GITLEAKS"] = GITLEAKS
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.hooksPath", ".githooks")

    def git(self, *args, check=True):
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True, check=check
        )

    def commit(self, *files):
        """Stage files and commit them with the hook; return the result, output in stdout and stderr."""
        self.git("add", *files)
        return self.git("commit", "--quiet", "-m", "Change", check=False)

    def commit_unchecked(self, *files, remove=False):
        """Commit files past the hook, as a push from a clone without it would; return the commit."""
        if files:
            self.git(*(["rm", "--quiet"] if remove else ["add"]), *files)
        self.git("commit", "--quiet", "--no-verify", "--allow-empty", "-m", "Change")
        return self.git("rev-parse", "HEAD").stdout.strip()

    def scan(self, *args):
        """Run the scan the way the Secrets PR check does, from the repo root."""
        return subprocess.run(
            [str(self.repo / "scripts" / "checks" / SCAN.name), *args],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def assert_not_printed(self, result, secret_lines):
        output = result.stdout + result.stderr
        for line in secret_lines:
            self.assertNotIn(line, output)

    @NEEDS_GITLEAKS
    def test_hook_refuses_a_commit_with_a_staged_key_and_names_its_file_and_line(self):
        body = generated_key(self.repo / "dev.pem")
        result = self.commit("dev.pem")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertRegex(output, r"File:\s+dev\.pem")
        self.assertRegex(output, r"Line:\s+1\b")
        self.assertIn("Commit refused.", output)
        self.assert_not_printed(result, body)
        self.assertEqual(self.git("rev-list", "--all").stdout, "", "the commit was made")

    @NEEDS_GITLEAKS
    def test_hook_refuses_a_commit_with_a_staged_token_of_a_known_shape(self):
        # A GitHub token's shape: the prefix is joined here so this file holds no token shape itself.
        token = "ghp" + "_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(36))
        (self.repo / "notes.txt").write_text("first line\n" + f"token = {token}\n", encoding="utf-8")
        result = self.commit("notes.txt")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertRegex(output, r"File:\s+notes\.txt")
        self.assertRegex(output, r"Line:\s+2\b")
        self.assert_not_printed(result, [token])

    @NEEDS_GITLEAKS
    def test_hook_lets_a_commit_without_a_key_through(self):
        (self.repo / "notes.txt").write_text("Nothing secret here.\n", encoding="utf-8")
        result = self.commit("notes.txt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("WARNING", result.stderr)
        self.assertEqual(self.git("log", "--format=%s").stdout, "Change\n")

    def test_hook_skips_the_scan_with_a_warning_when_gitleaks_is_missing(self):
        self.env["GITLEAKS"] = MISSING_GITLEAKS
        (self.repo / "notes.txt").write_text("Nothing secret here.\n", encoding="utf-8")
        result = self.commit("notes.txt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WARNING: gitleaks not found, the secrets scan skipped for this commit", result.stderr)
        self.assertEqual(self.git("log", "--format=%s").stdout, "Change\n")

    @NEEDS_GITLEAKS
    def test_scan_fails_on_commits_after_the_base_that_add_a_key(self):
        base = self.commit_unchecked()
        body = generated_key(self.repo / "dev.pem")
        commit = self.commit_unchecked("dev.pem")
        result = self.scan(base)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        self.assertRegex(output, r"File:\s+dev\.pem")
        self.assertRegex(output, r"Line:\s+1\b")
        self.assertRegex(output, rf"Commit:\s+{commit}")
        self.assertIn("Secrets check FAILED", output)
        self.assert_not_printed(result, body)

    @NEEDS_GITLEAKS
    def test_scan_finds_a_key_that_a_later_commit_after_the_base_removes(self):
        # The pushed commit holds the key, whatever the branch's last commit says.
        base = self.commit_unchecked()
        body = generated_key(self.repo / "dev.pem")
        commit = self.commit_unchecked("dev.pem")
        self.commit_unchecked("dev.pem", remove=True)
        result = self.scan(base)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        self.assertRegex(output, rf"Commit:\s+{commit}")
        self.assert_not_printed(result, body)

    @NEEDS_GITLEAKS
    def test_scan_passes_commits_after_the_base_without_a_key(self):
        # A key before the base is history, which the scan leaves alone.
        generated_key(self.repo / "dev.pem")
        self.commit_unchecked("dev.pem")
        base = self.commit_unchecked("dev.pem", remove=True)
        (self.repo / "notes.txt").write_text("Nothing secret here.\n", encoding="utf-8")
        self.commit_unchecked("notes.txt")
        result = self.scan(base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"Secrets check PASSED: the commits from {base} to HEAD.", result.stdout)

    def test_scan_fails_when_gitleaks_is_missing(self):
        # CI must never pass a scan that did not run.
        self.env["GITLEAKS"] = MISSING_GITLEAKS
        base = self.commit_unchecked()
        result = self.scan(base)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"Error: gitleaks not found ({MISSING_GITLEAKS})", result.stderr)

    @NEEDS_GITLEAKS
    def test_scan_reports_a_gitleaks_error_as_an_error_not_as_a_finding(self):
        self.env["GITLEAKS_CONFIG"] = str(self.repo / "missing.toml")
        base = self.commit_unchecked()
        result = self.scan(base)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("Error: gitleaks failed", result.stderr)
        self.assertNotIn("Secrets check FAILED", result.stderr)

    @NEEDS_GITLEAKS
    def test_hook_lets_a_finding_whose_fingerprint_is_in_gitleaksignore_through(self):
        # The way the refusal names for a finding that is no secret, in a file that cannot hold a comment.
        generated_key(self.repo / "dev.pem")
        refused = self.commit("dev.pem")
        self.assertIn(".gitleaksignore", refused.stderr)
        fingerprint = re.search(r"Fingerprint:\s+(\S+)", refused.stdout + refused.stderr).group(1)
        (self.repo / ".gitleaksignore").write_text(fingerprint + "\n", encoding="utf-8")
        result = self.commit("dev.pem", ".gitleaksignore")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @NEEDS_GITLEAKS
    def test_scan_fails_on_a_base_that_is_not_in_the_repo(self):
        # gitleaks itself finds nothing and passes when git cannot read the range.
        self.commit_unchecked()
        missing = "0123456789abcdef0123456789abcdef01234567"
        result = self.scan(missing)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"Error: the base {missing} is not a commit in this clone", result.stderr)

    @NEEDS_GITLEAKS
    def test_scan_with_the_all_zero_base_of_a_new_branch_scans_every_commit(self):
        # GitHub's base for a push that creates the branch, such as a new repo made from the template.
        body = generated_key(self.repo / "dev.pem")
        root = self.commit_unchecked("dev.pem")
        self.commit_unchecked("dev.pem", remove=True)
        result = self.scan("0" * 40)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        self.assertRegex(output, rf"Commit:\s+{root}")
        self.assert_not_printed(result, body)


class GitleaksPinTests(unittest.TestCase):
    """The dev image's gitleaks is the Secrets PR check's: the same version, from an archive with the same
    SHA-256, so a commit in the dev container is scanned as CI scans it."""

    def pin(self, path, pattern):
        text = (REPO_ROOT / path).read_text(encoding="utf-8")
        found = re.findall(pattern, text, re.MULTILINE)
        self.assertEqual(len(found), 1, f"{path}: expected one match of {pattern}, found {found}")
        return found[0]

    def test_the_dev_image_pins_the_gitleaks_of_the_secrets_check(self):
        for name in ("VERSION", "SHA256"):
            with self.subTest(name):
                workflow = self.pin(".github/workflows/pr_checks.yml", rf"^\s+GITLEAKS_{name}: (\S+)$")
                dockerfile = self.pin(".devcontainer/Dockerfile", rf"^ARG GITLEAKS_{name}=(\S+)$")
                self.assertEqual(dockerfile, workflow)


if __name__ == "__main__":
    unittest.main()
