"""Tests for scripts/release/signing_key.py: the checks before a key is made, the key made in the dev image,
and the secret sent to GitHub on stdin, with no key material in any output.

The script runs as its own process, from a copy in a throwaway git repository. PATH holds only fake gh and
docker commands and the real git, so the real gh and docker cannot be reached: no test talks to GitHub or
makes a real key. The fakes record every call, and the key they hand out is a made-up one.

Every run's output is checked for key material, whatever the test is about.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import base64
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "dev"))

import dev_image  # noqa: E402

PROJECT = "Example-Org/My-Project"
SECRET = "SECURE_BOOT_SIGNING_KEY"
KEY_FILE = Path("keys") / "secure_boot_signing_key.pem"

# A made-up key in the shape espsecure.py writes. Its lines are what no output may show.
FAKE_KEY_LINES = [
    "TESTKEYxLINExONExNOTxAxREALxKEYxMATERIALxAAAAAAAAAAAAAAAAAAAAAAAAAA",
    "TESTKEYxLINExTWOxNOTxAxREALxKEYxMATERIALxBBBBBBBBBBBBBBBBBBBBBBBBBB",
    "TESTKEYxLINExTHREExNOTxAxREALxKEYxMATERIALxCCCCCCCCCCCCCCCCCCCCCCCC",
]
# The key file's label is put together here, so that no file in the repository holds a private key's header:
# secret scanners flag one, made-up or not.
KEY_LABEL = " ".join(("RSA", "PRIVATE", "KEY"))
FAKE_KEY = f"-----BEGIN {KEY_LABEL}-----\n" + "\n".join(FAKE_KEY_LINES) + f"\n-----END {KEY_LABEL}-----\n"
OTHER_KEY = FAKE_KEY.replace("TESTKEY", "OLDKEYS")


def key_material(key):
    """Pieces of a key that no output may hold, so a part of it is found too: every 16 characters in a row of
    a line of the key file, and every 4-aligned 24-character piece of its base64 (the secret's value)."""
    encoded = base64.b64encode(key.encode()).decode()
    return [
        line[start : start + 16] for line in key.splitlines()[1:-1] for start in range(len(line) - 15)
    ] + [encoded[start : start + 24] for start in range(0, len(encoded) - 23, 4)]


KEY_MATERIAL = key_material(FAKE_KEY) + key_material(OTHER_KEY)

# The fakes: one script for both commands, told apart by the name it runs under. They read what to answer
# from FAKE_STATE and append each call (arguments and stdin) to FAKE_CALLS.
FAKE_TOOL = r"""
import json
import os
import sys

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
stdin = sys.stdin.read()
with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as calls:
    calls.write(json.dumps({"tool": name, "args": args, "stdin": stdin}) + "\n")
with open(os.environ["FAKE_STATE"], encoding="utf-8") as state_file:
    state = json.load(state_file)[name]

if name == "gh":
    if args[:2] == ["auth", "status"]:
        if state["logged_in"]:
            print("github.com\n  Logged in to github.com account someone", file=sys.stderr)
            sys.exit(0)
        print("You are not logged into any GitHub hosts. To log in, run: gh auth login", file=sys.stderr)
        sys.exit(1)
    if args[:2] == ["secret", "list"]:
        if state["list_error"]:
            print(state["list_error"], file=sys.stderr)
            sys.exit(1)
        # gh's plain output when stdout is not a terminal: one secret a line, name and time apart by a tab.
        # Older gh has no --json for this command.
        if "--json" in args:
            print("unknown flag: --json", file=sys.stderr)
            sys.exit(1)
        for secret in state["secrets"]:
            print(f"{secret}\t2026-12-01T10:00:00Z")
        sys.exit(0)
    if args[:2] == ["secret", "set"]:
        if state["set_fails"]:
            # A tool that repeats its input in an error: the script must not pass it on.
            print("failed to set secret, the value was: " + stdin, file=sys.stderr)
            sys.exit(1)
        print("Set Actions secret for the repository")
        sys.exit(0)

if name == "docker":
    if args[:2] == ["image", "inspect"]:
        sys.exit(0 if state["local"] else 1)
    if args[:2] == ["manifest", "inspect"]:
        sys.exit(0 if state["published"] else 1)
    if args[:1] == ["pull"]:
        sys.exit(1 if state["pull_fails"] else 0)
    if args[:1] == ["run"]:
        if state["run_fails"]:
            # Half a key on both streams, then a failure: none of it may reach the screen or keys/.
            print(state["key"][:120])
            print("espsecure failed after writing: " + state["key"][:120], file=sys.stderr)
            sys.exit(1)
        sys.stdout.write(state["key"])
        sys.exit(0)

print(f"fake {name}: unexpected call {args}", file=sys.stderr)
sys.exit(99)
"""


class SigningKeyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "project"
        for script in ("release/signing_key.py", "dev/dev_image.py"):
            (self.repo / "scripts" / script).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / "scripts" / script, self.repo / "scripts" / script)
        (self.repo / ".devcontainer").mkdir()
        (self.repo / ".devcontainer" / "Dockerfile").write_text("FROM ubuntu:24.04\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("keys*\n", encoding="utf-8")
        self.git("init", "--quiet")
        self.git("remote", "add", "origin", f"git@github.com:{PROJECT}.git")
        self.commit()

        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "git").symlink_to(shutil.which("git"))
        fake = self.tmp / "fake_tool.py"
        fake.write_text(f"#!{sys.executable}\n{FAKE_TOOL}", encoding="utf-8")
        for tool in ("gh", "docker"):
            (self.bin / tool).symlink_to(fake)
        fake.chmod(0o755)

        self.calls_file = self.tmp / "calls.jsonl"
        self.state_file = self.tmp / "state.json"
        self.state = {
            "gh": {"logged_in": True, "list_error": "", "secrets": [], "set_fails": False},
            "docker": {
                "local": True,
                "published": False,
                "run_fails": False,
                "pull_fails": False,
                "key": FAKE_KEY,
            },
        }

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "--all")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--quiet", "-m", "x")

    def run_script(self, *args):
        """Runs the script and returns the result. Fails the test when its output holds key material."""
        self.state_file.write_text(json.dumps(self.state), encoding="utf-8")
        env = {
            "PATH": str(self.bin),
            "HOME": str(self.tmp),
            "LANG": "C.UTF-8",
            "FAKE_STATE": str(self.state_file),
            "FAKE_CALLS": str(self.calls_file),
        }
        result = subprocess.run(
            [sys.executable, str(self.repo / "scripts" / "release" / "signing_key.py"), *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assert_no_key_material(result.stdout + result.stderr)
        return result

    def assert_no_key_material(self, text):
        for piece in KEY_MATERIAL:
            self.assertNotIn(piece, text, "key material in the output")
        self.assertNotIn("PRIVATE KEY", text, "a key's header in the output")

    def calls(self, tool=None, *prefix):
        """The recorded calls of a tool (every tool when None) whose arguments start with prefix."""
        if not self.calls_file.exists():
            return []
        calls = [json.loads(line) for line in self.calls_file.read_text(encoding="utf-8").splitlines()]
        return [
            call
            for call in calls
            if (tool is None or call["tool"] == tool) and call["args"][: len(prefix)] == list(prefix)
        ]

    def assert_no_key_made(self):
        self.assertFalse((self.repo / KEY_FILE).exists(), "a key file was made")
        self.assertEqual(self.calls("docker", "run"), [], "the dev image was run")


class ChecksBeforeTheKeyTest(SigningKeyTest):
    def test_help_names_the_command_and_its_option(self):
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("new", result.stdout)
        self.assertIn("--repo", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_not_logged_in_refuses_before_making_a_key(self):
        self.state["gh"]["logged_in"] = False
        result = self.run_script("new")
        self.assertEqual(result.returncode, 2)
        self.assert_no_key_made()
        self.assertIn("gh auth login", result.stderr)
        self.assertIn("./scripts/release/signing_key.py new", result.stderr)

    def test_without_gh_it_refuses_before_making_a_key(self):
        (self.bin / "gh").unlink()
        result = self.run_script("new")
        self.assertEqual(result.returncode, 2)
        self.assert_no_key_made()
        self.assertIn("https://cli.github.com", result.stderr)

    def test_without_rights_to_the_secrets_it_refuses_before_making_a_key(self):
        self.state["gh"]["list_error"] = "HTTP 403: Resource not accessible by integration"
        result = self.run_script("new")
        self.assertEqual(result.returncode, 1)
        self.assert_no_key_made()
        # The repository is named to gh, never left to gh's own guess from the remotes.
        self.assertEqual(len(self.calls("gh", "secret", "list", "--repo", PROJECT)), 1)
        self.assertIn("HTTP 403", result.stderr)
        self.assertIn("Signing Key Management", result.stderr)

    def test_a_secret_that_exists_is_never_replaced(self):
        # Units that booted a release image take only images signed with the key they have.
        self.state["gh"]["secrets"] = ["OTHER_SECRET", SECRET]
        result = self.run_script("new")
        self.assertEqual(result.returncode, 1)
        self.assert_no_key_made()
        self.assertEqual(self.calls("gh", "secret", "set"), [])
        self.assertIn(f"already has the {SECRET} secret", result.stderr)

    def test_the_templates_own_repository_is_refused(self):
        # A copy of the template that still points at the template: its CI key is not this project's.
        self.git("remote", "set-url", "origin", "git@github.com:LopTech-HQ/esp32-project-template.git")
        for args in (["new"], ["new", "--repo", "loptech-hq/ESP32-project-template"]):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(result.returncode, 2)
                self.assert_no_key_made()
                self.assertEqual(self.calls("gh", "secret"), [])
                self.assertIn("--repo", result.stderr)

    def test_a_key_file_git_would_commit_is_refused(self):
        (self.repo / ".gitignore").write_text("build/\n", encoding="utf-8")
        self.commit()
        result = self.run_script("new")
        self.assertEqual(result.returncode, 2)
        self.assert_no_key_made()
        self.assertIn(".gitignore", result.stderr)


class NewKeyTest(SigningKeyTest):
    def assert_ci_restores(self, value, key):
        """The secret's value gives back the key with the restore step of the release workflow
        (.github/workflows/esp32_release.yml): echo "<secret>" | base64 -d."""
        restored = subprocess.run(
            ["bash", "-c", 'echo "$SECRET_VALUE" | base64 -d'],
            env={"SECRET_VALUE": value},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(restored, key)

    def test_the_key_is_made_in_the_dev_image_and_sent_on_stdin(self):
        result = self.run_script("new")
        self.assertEqual(result.returncode, 0, result.stderr)

        key_file = self.repo / KEY_FILE
        self.assertEqual(key_file.read_text(encoding="utf-8"), FAKE_KEY)
        self.assertEqual(stat.S_IMODE(key_file.stat().st_mode), 0o600)

        runs = [call["args"] for call in self.calls("docker", "run")]
        self.assertEqual(len(runs), 1)
        image = f"ghcr.io/example-org/my-project-dev:{dev_image.image_tag(dev_image.inputs_hash(self.repo))}"
        self.assertIn(image, runs[0])
        # No network for the container, and no Docker log of what it prints: the key.
        self.assertIn("--network=none", runs[0])
        self.assertIn("--log-driver=none", runs[0])
        self.assertTrue(any("generate_signing_key --version 2 --scheme rsa3072" in arg for arg in runs[0]))

        sets = self.calls("gh", "secret", "set")
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0]["args"][:5], ["secret", "set", SECRET, "--repo", PROJECT])
        self.assert_ci_restores(sets[0]["stdin"], FAKE_KEY)
        for call in self.calls():
            self.assertNotIn(sets[0]["stdin"], " ".join(call["args"]), "the key on a command line")

        self.assertIn(KEY_FILE.as_posix(), result.stdout)
        self.assertIn("master copy", result.stdout)

    def test_a_key_already_in_keys_is_sent_and_never_replaced(self):
        # Running again after a failed send, or a key copied from its master copy.
        key_file = self.repo / KEY_FILE
        key_file.parent.mkdir()
        key_file.write_text(OTHER_KEY, encoding="utf-8")
        result = self.run_script("new")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(key_file.read_text(encoding="utf-8"), OTHER_KEY)
        self.assertEqual(self.calls("docker", "run"), [])
        self.assert_ci_restores(self.calls("gh", "secret", "set")[0]["stdin"], OTHER_KEY)
        self.assertIn("already in", result.stdout)

    def test_repo_names_the_repository_that_gets_the_secret(self):
        other = "Other-Org/other.project_2"
        result = self.run_script("new", "--repo", other)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls("gh", "secret", "list", "--repo", other)), 1)
        self.assertEqual(len(self.calls("gh", "secret", "set", SECRET, "--repo", other)), 1)
        self.assertEqual(len(self.calls("gh", "secret")), 2)

    def test_a_repo_that_is_not_owner_and_name_is_refused(self):
        for repo in (
            "My-Project",
            "Example-Org/My-Project/extra",
            "Example Org/My-Project",
            "-R/x",
            "https://github.com/Example-Org/My-Project",
        ):
            with self.subTest(repo=repo):
                result = self.run_script("new", f"--repo={repo}")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(self.calls("gh", "secret"), [])
                self.assert_no_key_made()

    def test_the_published_dev_image_is_pulled_when_it_is_not_here(self):
        self.state["docker"].update(local=False, published=True)
        result = self.run_script("new")
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = [call["args"][0] for call in self.calls("docker")]
        self.assertLess(commands.index("pull"), commands.index("run"))

    def test_without_a_published_dev_image_no_key_is_made(self):
        self.state["docker"].update(local=False, published=False)
        result = self.run_script("new")
        self.assertEqual(result.returncode, 2)
        self.assert_no_key_made()
        self.assertIn("./scripts/dev/dev_image.py publish", result.stderr)

    def test_a_failed_pull_of_the_dev_image_means_no_key_is_made(self):
        self.state["docker"].update(local=False, published=True, pull_fails=True)
        result = self.run_script("new")
        self.assertEqual(result.returncode, 2)
        self.assert_no_key_made()
        self.assertIn("docker pull", result.stderr)
        self.assertIn("No key was made", result.stderr)

    def test_without_docker_no_key_is_made(self):
        (self.bin / "docker").unlink()
        result = self.run_script("new")
        self.assertEqual(result.returncode, 2)
        self.assert_no_key_made()
        self.assertEqual(self.calls("gh", "secret", "set"), [])
        self.assertIn("Docker", result.stderr)

    def test_a_file_in_keys_that_is_not_a_private_key_is_never_sent(self):
        key_file = self.repo / KEY_FILE
        key_file.parent.mkdir()
        key_file.write_text("not a key\n", encoding="utf-8")
        result = self.run_script("new")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.calls("gh", "secret", "set"), [])
        self.assertEqual(key_file.read_text(encoding="utf-8"), "not a key\n")


class FailureTest(SigningKeyTest):
    """When a tool that handled the key fails, its error output reaches the user without the key."""

    def test_a_failed_send_keeps_the_key_and_prints_none_of_it(self):
        # The fake gh repeats the value it was given in its error, and the run's output is checked for it.
        self.state["gh"]["set_fails"] = True
        result = self.run_script("new")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.repo / KEY_FILE).read_text(encoding="utf-8"), FAKE_KEY)
        self.assertIn("failed to set secret", result.stderr)
        self.assertIn("./scripts/release/signing_key.py new", result.stderr)
        self.assertIn("Signing Key Management", result.stderr)

    def test_a_failed_key_generation_leaves_no_key_and_prints_none_of_it(self):
        # The fake container prints half a key on stdout and stderr, then fails.
        self.state["docker"]["run_fails"] = True
        result = self.run_script("new")
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.repo / KEY_FILE).exists())
        self.assertEqual(self.calls("gh", "secret", "set"), [])
        self.assertIn("espsecure failed", result.stderr)


if __name__ == "__main__":
    unittest.main()
