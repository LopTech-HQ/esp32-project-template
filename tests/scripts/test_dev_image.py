"""Tests for scripts/dev/dev_image.py: the image's name and tag, the publish commands, and the lookup CI does.

Nothing here builds or pushes an image or talks to a registry. Docker is replaced by a recorder; git is the
real one, in a throwaway repository.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "dev"))

import dev_image  # noqa: E402

HASH = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
TAG = "0123456789ab"


def run_main(argv):
    """Runs the script's main() and returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = dev_image.main(argv)
    return code, out.getvalue(), err.getvalue()


class NameTest(unittest.TestCase):
    def test_the_repository_is_read_from_a_remote_address(self):
        for address in (
            "git@github.com:Example-Org/My-Project.git",
            "https://github.com/Example-Org/My-Project.git",
            "https://github.com/Example-Org/My-Project",
            "https://github.com/Example-Org/My-Project/",
            "ssh://git@github.com/Example-Org/My-Project.git",
        ):
            with self.subTest(address=address):
                self.assertEqual(dev_image.repository_from_remote(address), "Example-Org/My-Project")

    def test_an_address_that_is_not_on_github_is_refused(self):
        for address in ("git@gitlab.com:example/project.git", "/srv/git/project.git", "github.com", ""):
            with self.subTest(address=address), self.assertRaises(dev_image.SetupError):
                dev_image.repository_from_remote(address)

    def test_the_image_name_is_the_repository_in_lower_case(self):
        # The registry refuses a name with capital letters.
        self.assertEqual(dev_image.image_name("Example-Org/My-Project"), "ghcr.io/example-org/my-project-dev")

    def test_the_tag_is_the_start_of_the_hash(self):
        self.assertEqual(dev_image.image_tag(HASH), TAG)

    def test_ci_names_the_repository_itself(self):
        with mock.patch.object(dev_image, "git", side_effect=AssertionError("git must not be asked")):
            self.assertEqual(
                dev_image.repository(REPO_ROOT, {"GITHUB_REPOSITORY": "Example-Org/My-Project"}),
                "Example-Org/My-Project",
            )

    def test_the_template_is_one_candidate_and_a_project_has_two(self):
        template = dev_image.image_name(dev_image.TEMPLATE_REPOSITORY)
        self.assertEqual(dev_image.candidates(dev_image.TEMPLATE_REPOSITORY), [template])
        self.assertEqual(
            dev_image.candidates("Example-Org/My-Project"), ["ghcr.io/example-org/my-project-dev", template]
        )


class GitTest(unittest.TestCase):
    """The tag follows the committed files the image is built from, and nothing else."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("remote", "add", "origin", "git@github.com:Example-Org/My-Project.git")
        (self.repo / ".devcontainer").mkdir()
        self.write(".devcontainer/Dockerfile", "FROM ubuntu:24.04\n")
        self.write("README.md", "one\n")
        self.commit()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def write(self, name, text):
        (self.repo / name).write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "change")

    def test_the_hash_changes_with_every_file_the_image_is_built_from(self):
        first = dev_image.inputs_hash(self.repo)
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        self.write("README.md", "two\n")
        self.commit()
        self.assertEqual(dev_image.inputs_hash(self.repo), first)
        self.write(".devcontainer/Dockerfile", "FROM ubuntu:26.04\n")
        self.commit()
        second = dev_image.inputs_hash(self.repo)
        self.assertNotEqual(second, first)
        # A file added to the folder may be copied into the image: it counts without being listed anywhere.
        self.write(".devcontainer/requirements.txt", "ruff\n")
        self.commit()
        self.assertNotEqual(dev_image.inputs_hash(self.repo), second)

    def test_the_dev_containers_settings_do_not_change_the_hash(self):
        # devcontainer.json holds editor settings and the dev container's own build arguments (AWS tools).
        # The published image is built without it, so changing it must not ask for a new image.
        self.write(".devcontainer/devcontainer.json", '{"build": {"args": {"INSTALL_AWS": "false"}}}\n')
        self.commit()
        first = dev_image.inputs_hash(self.repo)
        self.write(".devcontainer/devcontainer.json", '{"build": {"args": {"INSTALL_AWS": "true"}}}\n')
        self.commit()
        self.assertEqual(dev_image.inputs_hash(self.repo), first)

    def test_uncommitted_changes_to_the_images_files_are_seen(self):
        self.assertFalse(dev_image.inputs_are_dirty(self.repo))
        self.write("README.md", "two\n")
        self.write(".devcontainer/devcontainer.json", "{}\n")
        self.assertFalse(dev_image.inputs_are_dirty(self.repo))
        self.write(".devcontainer/requirements.txt", "ruff\n")
        self.assertTrue(dev_image.inputs_are_dirty(self.repo))

    def test_the_repository_comes_from_the_origin_remote(self):
        self.assertEqual(dev_image.repository(self.repo, {}), "Example-Org/My-Project")

    def test_a_checkout_without_the_folder_is_a_setup_error(self):
        self.git("rm", "--quiet", "-r", ".devcontainer")
        self.commit()
        with self.assertRaises(dev_image.SetupError):
            dev_image.inputs_hash(self.repo)

    def test_a_folder_with_nothing_but_settings_is_a_setup_error(self):
        self.write(".devcontainer/devcontainer.json", "{}\n")
        self.git("rm", "--quiet", ".devcontainer/Dockerfile")
        self.commit()
        with self.assertRaises(dev_image.SetupError):
            dev_image.inputs_hash(self.repo)

    def test_name_prints_the_reference_for_the_checkout(self):
        code, out, _ = run_main(["name", "--repo", str(self.repo)])
        self.assertEqual(code, 0)
        tag = dev_image.image_tag(dev_image.inputs_hash(self.repo))
        self.assertEqual(out, f"ghcr.io/example-org/my-project-dev:{tag}\n")

    def test_publish_refuses_uncommitted_changes_in_the_folder(self):
        self.write(".devcontainer/Dockerfile", "FROM ubuntu:26.04\n")
        with mock.patch.object(dev_image, "docker") as docker:
            code, _, err = run_main(["publish", "--repo", str(self.repo)])
        self.assertEqual(code, 2)
        self.assertIn("uncommitted", err)
        docker.assert_not_called()

    def test_publish_builds_the_folder_and_pushes_that_one_tag(self):
        commands = []
        with mock.patch.object(dev_image, "docker", side_effect=lambda *args: commands.append(list(args))):
            code, out, err = run_main(["publish", "--repo", str(self.repo)])
        self.assertEqual(code, 0, err)
        tag = dev_image.image_tag(dev_image.inputs_hash(self.repo))
        reference = f"ghcr.io/example-org/my-project-dev:{tag}"
        self.assertEqual(
            commands,
            [
                [
                    "build",
                    "--provenance=false",
                    "--sbom=false",
                    "--label",
                    "org.opencontainers.image.source=https://github.com/Example-Org/My-Project",
                    "--tag",
                    reference,
                    "--file",
                    str(self.repo / ".devcontainer" / "Dockerfile"),
                    str(self.repo / ".devcontainer"),
                ],
                ["push", reference],
            ],
        )
        self.assertIn(reference, out)


class RefTest(unittest.TestCase):
    """What CI asks: which published image belongs to this checkout?"""

    def find(self, published):
        looked = []

        def exists(reference):
            looked.append(reference)
            return reference in published

        return dev_image.find_image("Example-Org/My-Project", TAG, exists), looked

    def test_the_repositorys_own_image_is_used_when_it_is_published(self):
        own = "ghcr.io/example-org/my-project-dev"
        template = dev_image.image_name(dev_image.TEMPLATE_REPOSITORY)
        found, looked = self.find({f"{own}:{TAG}", f"{template}:{TAG}"})
        self.assertEqual(found, own)
        self.assertEqual(looked, [f"{own}:{TAG}"])

    def test_a_project_with_an_unchanged_folder_uses_the_templates_image(self):
        template = dev_image.image_name(dev_image.TEMPLATE_REPOSITORY)
        found, _ = self.find({f"{template}:{TAG}"})
        self.assertEqual(found, template)

    def test_no_published_image_is_none(self):
        found, looked = self.find(set())
        self.assertIsNone(found)
        self.assertEqual(len(looked), 2)

    def patched(self, exists):
        return (
            mock.patch.object(dev_image, "inputs_hash", return_value=HASH),
            mock.patch.object(dev_image, "image_exists", side_effect=exists),
            mock.patch.dict(dev_image.os.environ, {"GITHUB_REPOSITORY": "Example-Org/My-Project"}),
        )

    def test_ref_prints_the_two_lines_ci_reads(self):
        with contextlib.ExitStack() as stack:
            for patch in self.patched(lambda reference: True):
                stack.enter_context(patch)
            code, out, _ = run_main(["ref"])
        self.assertEqual(code, 0)
        self.assertEqual(out, f"image=ghcr.io/example-org/my-project-dev\ntag={TAG}\n")

    def test_ref_fails_with_the_command_to_run_when_nothing_is_published(self):
        with contextlib.ExitStack() as stack:
            for patch in self.patched(lambda reference: False):
                stack.enter_context(patch)
            code, out, err = run_main(["ref"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("./scripts/dev/dev_image.py publish", err)
        self.assertIn(f"ghcr.io/example-org/my-project-dev:{TAG}", err)
        # A private package the repository may not read looks the same to the registry's client.
        self.assertIn("private", err)
        self.assertIn("Manage Actions access", err)


class FindOrPullTest(unittest.TestCase):
    """The lookup the board tools and the signing key script share: this machine, then the registry, then
    a pull.

    The three steps are passed in, so no Docker runs. The checkout's tag and repository are patched in."""

    OWN = "ghcr.io/example-org/my-project-dev"
    TEMPLATE = dev_image.image_name(dev_image.TEMPLATE_REPOSITORY)

    def find(self, local=(), published=(), pull_works=True, docker=True, announce=None):
        pulled = []

        def pull(reference):
            pulled.append(reference)
            return pull_works

        docker_path = "/usr/bin/docker" if docker else None
        with (
            mock.patch.object(dev_image, "inputs_hash", return_value=HASH),
            mock.patch.object(dev_image.shutil, "which", return_value=docker_path),
            mock.patch.dict(dev_image.os.environ, {"GITHUB_REPOSITORY": "Example-Org/My-Project"}),
        ):
            reference = dev_image.find_or_pull(
                REPO_ROOT,
                local_has=set(local).__contains__,
                registry_has=set(published).__contains__,
                pull=pull,
                announce=announce,
            )
        return reference, pulled

    def test_an_image_on_this_machine_is_used_without_a_pull(self):
        reference, pulled = self.find(local={f"{self.TEMPLATE}:{TAG}"}, published={f"{self.OWN}:{TAG}"})
        self.assertEqual(reference, f"{self.TEMPLATE}:{TAG}")
        self.assertEqual(pulled, [])

    def test_an_image_only_the_registry_has_is_pulled_and_announced(self):
        said = []
        reference, pulled = self.find(
            published={f"{self.OWN}:{TAG}", f"{self.TEMPLATE}:{TAG}"}, announce=said.append
        )
        self.assertEqual(reference, f"{self.OWN}:{TAG}")
        self.assertEqual(pulled, [f"{self.OWN}:{TAG}"])
        self.assertEqual(len(said), 1)
        self.assertIn(f"{self.OWN}:{TAG}", said[0])

    def test_an_image_nowhere_is_an_error_that_names_every_candidate(self):
        with self.assertRaises(dev_image.ImageError) as stop:
            self.find()
        self.assertEqual(stop.exception.kind, "not_published")
        message = str(stop.exception)
        self.assertIn(f"{self.OWN}:{TAG}", message)
        self.assertIn(f"{self.TEMPLATE}:{TAG}", message)

    def test_a_failed_pull_is_an_error_that_names_the_image(self):
        with self.assertRaises(dev_image.ImageError) as stop:
            self.find(published={f"{self.OWN}:{TAG}"}, pull_works=False)
        self.assertEqual(stop.exception.kind, "pull_failed")
        self.assertIn(f"docker pull {self.OWN}:{TAG} failed", str(stop.exception))

    def test_without_docker_it_is_an_error_before_any_step_runs(self):
        with self.assertRaises(dev_image.ImageError) as stop:
            self.find(local={f"{self.OWN}:{TAG}"}, docker=False)
        self.assertEqual(stop.exception.kind, "docker_missing")
        self.assertIn("Docker is not installed", str(stop.exception))


class EngineFindOrPullTest(unittest.TestCase):
    """The lookup through another container engine: the board tools and the signing key script ask for
    Docker as they always did, code_nav asks for Podman on a host that has no docker command."""

    OWN = FindOrPullTest.OWN
    TEMPLATE = FindOrPullTest.TEMPLATE

    @staticmethod
    def commands(*present):
        """A shutil.which that finds only the commands named."""
        return lambda name: f"/usr/bin/{name}" if name in present else None

    def find(self, *, present, engine=None, local=(), published=(), pull_works=True):
        pulled = []

        def pull(reference):
            pulled.append(reference)
            return pull_works

        arguments = {} if engine is None else {"engine": engine}
        with (
            mock.patch.object(dev_image, "inputs_hash", return_value=HASH),
            mock.patch.object(dev_image.shutil, "which", side_effect=self.commands(*present)),
            mock.patch.dict(dev_image.os.environ, {"GITHUB_REPOSITORY": "Example-Org/My-Project"}),
        ):
            reference = dev_image.find_or_pull(
                REPO_ROOT,
                local_has=set(local).__contains__,
                registry_has=set(published).__contains__,
                pull=pull,
                announce=lambda message: None,
                **arguments,
            )
        return reference, pulled

    def test_podman_finds_and_pulls_the_image_on_a_host_without_a_docker_command(self):
        reference, pulled = self.find(
            present=["podman"], engine="podman", published={f"{self.TEMPLATE}:{TAG}"}
        )
        self.assertEqual(reference, f"{self.TEMPLATE}:{TAG}")
        self.assertEqual(pulled, [reference])

    def test_podman_uses_the_image_on_this_machine(self):
        reference, pulled = self.find(present=["podman"], engine="podman", local={f"{self.OWN}:{TAG}"})
        self.assertEqual((reference, pulled), (f"{self.OWN}:{TAG}", []))

    def test_without_an_engine_asked_for_the_docker_command_is_the_one_that_counts(self):
        # The board tools and signing_key.py call find_or_pull(root) and run `docker` afterwards: a host
        # with only Podman still gets their "Docker is not installed", as before.
        with self.assertRaises(dev_image.ImageError) as stop:
            self.find(present=["podman"], local={f"{self.OWN}:{TAG}"})
        self.assertEqual(stop.exception.kind, "docker_missing")
        self.assertIn("Docker is not installed", str(stop.exception))

    def test_podman_missing_is_an_error_that_names_podman(self):
        with self.assertRaises(dev_image.ImageError) as stop:
            self.find(present=["docker"], engine="podman", local={f"{self.OWN}:{TAG}"})
        self.assertEqual(stop.exception.kind, "docker_missing")
        self.assertIn("Podman is not installed", str(stop.exception))

    def test_a_failed_pull_names_the_engine_that_ran_it(self):
        with self.assertRaises(dev_image.ImageError) as stop:
            self.find(present=["podman"], engine="podman", published={f"{self.OWN}:{TAG}"}, pull_works=False)
        self.assertEqual(stop.exception.kind, "pull_failed")
        self.assertIn(f"podman pull {self.OWN}:{TAG} failed", str(stop.exception))

    def test_the_steps_run_the_engines_own_commands(self):
        # No step is passed in: what runs is what Podman's documentation gives. `podman image exists` for
        # the local check (exit 0 or 1, podman-image-exists(1)), the registry asked over HTTP because
        # `podman manifest inspect` cannot read a single OCI image manifest, and `podman pull`.
        run = []

        def fake_run(argv, **_):
            run.append(argv)
            return subprocess.CompletedProcess(argv, 1 if argv[1:3] == ["image", "exists"] else 0)

        with (
            mock.patch.object(dev_image, "inputs_hash", return_value=HASH),
            mock.patch.object(dev_image.shutil, "which", side_effect=self.commands("podman")),
            mock.patch.object(dev_image.subprocess, "run", side_effect=fake_run),
            mock.patch.object(dev_image, "registry_has_image", return_value=True) as registry,
            mock.patch.dict(dev_image.os.environ, {"GITHUB_REPOSITORY": "Example-Org/My-Project"}),
        ):
            reference = dev_image.find_or_pull(REPO_ROOT, engine="podman", announce=lambda message: None)
        self.assertEqual(reference, f"{self.OWN}:{TAG}")
        self.assertEqual(
            run,
            [
                ["podman", "image", "exists", f"{self.OWN}:{TAG}"],
                ["podman", "image", "exists", f"{self.TEMPLATE}:{TAG}"],
                ["podman", "pull", f"{self.OWN}:{TAG}"],
            ],
        )
        registry.assert_called_once_with(f"{self.OWN}:{TAG}")

    def test_docker_keeps_its_own_commands(self):
        run = []

        def fake_run(argv, **_):
            run.append(argv)
            return subprocess.CompletedProcess(argv, 1 if argv[1:3] == ["image", "inspect"] else 0)

        with (
            mock.patch.object(dev_image, "inputs_hash", return_value=HASH),
            mock.patch.object(dev_image.shutil, "which", side_effect=self.commands("docker")),
            mock.patch.object(dev_image.subprocess, "run", side_effect=fake_run),
            mock.patch.dict(dev_image.os.environ, {"GITHUB_REPOSITORY": "Example-Org/My-Project"}),
        ):
            dev_image.find_or_pull(REPO_ROOT, announce=lambda message: None)
        self.assertEqual(
            run,
            [
                ["docker", "image", "inspect", f"{self.OWN}:{TAG}"],
                ["docker", "image", "inspect", f"{self.TEMPLATE}:{TAG}"],
                ["docker", "manifest", "inspect", f"{self.OWN}:{TAG}"],
                ["docker", "pull", f"{self.OWN}:{TAG}"],
            ],
        )


class FakeRegistry:
    """Stands in for urllib's urlopen, with a registry behind it: the manifests it holds, and a token
    server. Records each URL asked and the Authorization header sent with it."""

    TOKEN = "anonymous-token"
    REALM = "https://registry.example/token"

    def __init__(self, manifests, challenge=True):
        self.manifests, self.challenge = set(manifests), challenge
        self.asked = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.asked.append((request.get_method(), url, request.get_header("Authorization")))
        if url.startswith(self.REALM):
            return io.BytesIO(json.dumps({"token": self.TOKEN}).encode())
        authorized = request.get_header("Authorization") == f"Bearer {self.TOKEN}"
        if self.challenge and not authorized:
            header = f'Bearer realm="{self.REALM}",service="registry.example",scope="repository:o/r:pull"'
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {"WWW-Authenticate": header}, None)
        if url.removeprefix("https://registry.example/v2/") in self.manifests:
            return _Response()
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


class _Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class RegistryTest(unittest.TestCase):
    """Whether the registry has an image, asked without a container engine: Podman cannot say it."""

    PRESENT = "o/r/manifests/tag1"

    def has(self, reference, registry):
        return dev_image.registry_has_image(reference, opener=registry)

    def test_a_published_image_is_found_with_an_anonymous_token(self):
        registry = FakeRegistry({self.PRESENT})
        self.assertTrue(self.has("registry.example/o/r:tag1", registry))
        self.assertEqual(registry.asked[0][:2], ("HEAD", "https://registry.example/v2/o/r/manifests/tag1"))
        token_request = [url for _, url, _ in registry.asked if url.startswith(FakeRegistry.REALM)]
        self.assertEqual(len(token_request), 1)
        self.assertIn("scope=repository%3Ao%2Fr%3Apull", token_request[0])
        self.assertIn("service=registry.example", token_request[0])

    def test_a_registry_that_asks_for_no_token_is_asked_once(self):
        registry = FakeRegistry({self.PRESENT}, challenge=False)
        self.assertTrue(self.has("registry.example/o/r:tag1", registry))
        self.assertEqual(len(registry.asked), 1)

    def test_an_image_the_registry_does_not_have_is_not_found(self):
        self.assertFalse(self.has("registry.example/o/r:other", FakeRegistry({self.PRESENT})))

    def test_a_registry_that_cannot_be_reached_counts_as_no(self):
        def unreachable(request, timeout=None):
            raise urllib.error.URLError("no route")

        self.assertFalse(self.has("registry.example/o/r:tag1", unreachable))

    def test_a_token_server_that_answers_nonsense_counts_as_no(self):
        registry = FakeRegistry({self.PRESENT})
        plain = registry.__call__

        def broken(request, timeout=None):
            if request.full_url.startswith(FakeRegistry.REALM):
                return io.BytesIO(b"<html>")
            return plain(request, timeout)

        self.assertFalse(self.has("registry.example/o/r:tag1", broken))

    def test_a_token_server_that_is_not_https_is_not_asked(self):
        asked = []

        def plain_realm(request, timeout=None):
            asked.append(request.full_url)
            header = 'Bearer realm="http://registry.example/token",service="s",scope="x"'
            raise urllib.error.HTTPError(
                request.full_url, 401, "Unauthorized", {"WWW-Authenticate": header}, None
            )

        self.assertFalse(self.has("registry.example/o/r:tag1", plain_realm))
        self.assertEqual(asked, ["https://registry.example/v2/o/r/manifests/tag1"])

    def test_a_reference_without_a_tag_is_not_found(self):
        self.assertFalse(self.has("registry.example/o/r", FakeRegistry({self.PRESENT})))


if __name__ == "__main__":
    unittest.main()
