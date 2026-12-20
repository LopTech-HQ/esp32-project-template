"""Tests for scripts/dev/code_nav.py: where clangd runs, with which arguments, and when the compile list is
made.

Nothing here starts a container. Docker is replaced by a recorder that answers like the dev image would;
git is the real one, in throwaway repositories. The lookups themselves need clangd and are shown on a real
checkout instead (the pull request that added the tool).

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "dev"))

import code_nav  # noqa: E402

DEVCONTAINER = """\
{
  // A comment, as devcontainer.json has them.
  "workspaceMount": "source=${localWorkspaceFolder},target=/workspace/project,type=bind",
  "workspaceFolder": "/workspace/project",
  "customizations": {
    "vscode": {
      "settings": {
        "clangd.path": "clangd",
        "clangd.arguments": [
          "--query-driver=/opt/esp/tools/**/bin/*-elf-*", // the toolchain
          "--header-insertion=never",
        ],
      },
    },
  },
}
"""


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(folder, devcontainer=DEVCONTAINER, clangd_file="CompileFlags:\n  CompilationDatabase: build\n"):
    """A committed checkout with the files code_nav reads."""
    root = Path(folder)
    (root / ".devcontainer").mkdir(parents=True)
    (root / ".devcontainer" / "devcontainer.json").write_text(devcontainer)
    (root / ".devcontainer" / "Dockerfile").write_text("FROM ubuntu:24.04\n")
    (root / ".clangd").write_text(clangd_file)
    (root / "CMakeLists.txt").write_text("include($ENV{IDF_PATH}/tools/cmake/project.cmake)\n")
    (root / "main").mkdir()
    (root / "main" / "main.cpp").write_text("int main() { return 0; }\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "remote", "add", "origin", "git@github.com:Example-Org/My-Project.git")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "init")
    return root.resolve()


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_the_mount_path_and_clangd_come_from_devcontainer_json(self):
        root = make_repo(self.temp.name)
        config = code_nav.read_config(root)
        self.assertEqual(config.inside, "/workspace/project")
        self.assertEqual(config.clangd, "clangd")
        self.assertIn("--query-driver=/opt/esp/tools/**/bin/*-elf-*", config.clangd_args)
        self.assertIn("--header-insertion=never", config.clangd_args)

    def test_workspace_folder_in_an_argument_is_the_folder_inside_the_container(self):
        # As the clangd extension would see it in the dev container.
        devcontainer = DEVCONTAINER.replace(
            '"--header-insertion=never"', '"--compile-commands-dir=${workspaceFolder}/build"'
        )
        config = code_nav.read_config(make_repo(self.temp.name, devcontainer=devcontainer))
        self.assertIn("--compile-commands-dir=/workspace/project/build", config.clangd_args)

    def test_clangd_indexes_in_the_background_on_four_threads_and_logs_errors_only(self):
        # Four threads: the indexer must not take every core of a shared machine.
        config = code_nav.read_config(make_repo(self.temp.name))
        for arg in ("--background-index", "-j=4", "--log=error"):
            self.assertIn(arg, config.clangd_args)

    def test_code_nav_debug_makes_clangd_log_what_it_does(self):
        with mock.patch.dict(os.environ, {"CODE_NAV_DEBUG": "1"}):
            config = code_nav.read_config(make_repo(self.temp.name))
        self.assertIn("--log=info", config.clangd_args)
        self.assertNotIn("--log=error", config.clangd_args)

    def test_arguments_set_in_devcontainer_json_are_kept(self):
        devcontainer = DEVCONTAINER.replace('"--query-driver', '"-j=2", "--log=info", "--query-driver')
        config = code_nav.read_config(make_repo(self.temp.name, devcontainer=devcontainer))
        self.assertIn("-j=2", config.clangd_args)
        self.assertNotIn("-j=4", config.clangd_args)
        self.assertIn("--log=info", config.clangd_args)
        self.assertNotIn("--log=error", config.clangd_args)

    def test_without_clangd_settings_clangd_is_found_on_the_image_path(self):
        devcontainer = '{"workspaceFolder": "/src"}'
        config = code_nav.read_config(make_repo(self.temp.name, devcontainer=devcontainer))
        self.assertEqual(config.inside, "/src")
        self.assertEqual(config.clangd, "clangd")

    def test_the_mount_target_stands_in_for_a_missing_workspace_folder(self):
        devcontainer = '{"workspaceMount": "source=${localWorkspaceFolder},target=/code,type=bind"}'
        config = code_nav.read_config(make_repo(self.temp.name, devcontainer=devcontainer))
        self.assertEqual(config.inside, "/code")

    def test_a_devcontainer_json_without_a_mount_path_is_a_setup_error(self):
        root = make_repo(self.temp.name, devcontainer="{}")
        with self.assertRaisesRegex(code_nav.CodeNavError, "workspaceFolder"):
            code_nav.read_config(root)

    def test_a_checkout_without_devcontainer_json_is_a_setup_error(self):
        root = make_repo(self.temp.name)
        (root / code_nav.DEVCONTAINER).unlink()
        with self.assertRaisesRegex(code_nav.CodeNavError, "devcontainer.json"):
            code_nav.read_config(root)

    def test_the_compile_list_folder_is_the_one_clangd_reads_from_the_clangd_file(self):
        root = make_repo(self.temp.name, clangd_file="CompileFlags:\n  CompilationDatabase: build_nav\n")
        self.assertEqual(code_nav.read_config(root).compile_dir, "build_nav")

    def test_a_compile_commands_dir_argument_names_the_compile_list_folder(self):
        # clangd takes the argument over .clangd, so code_nav must make the list there.
        devcontainer = DEVCONTAINER.replace(
            '"--header-insertion=never"', '"--compile-commands-dir=${workspaceFolder}/build_clangd"'
        )
        root = make_repo(self.temp.name, devcontainer=devcontainer)
        self.assertEqual(code_nav.read_config(root).compile_dir, "build_clangd")

    def test_without_a_compilation_database_line_the_compile_list_is_in_build(self):
        root = make_repo(self.temp.name, clangd_file="")
        self.assertEqual(code_nav.read_config(root).compile_dir, "build")


def mounts(argv):
    """The -v arguments of a docker run command line."""
    return [argv[i + 1] for i, arg in enumerate(argv) if arg == "-v"]


def option(argv, name):
    """The value after the first `name` in a command line."""
    return argv[argv.index(name) + 1]


class ContainerTest(unittest.TestCase):
    """The docker run command lines: what is mounted where, and as which user."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = make_repo(Path(self.temp.name) / "clone")
        self.config = code_nav.read_config(self.root)

    def test_a_clone_is_mounted_at_the_dev_container_path(self):
        checkout = code_nav.find_checkout(self.root / "main")
        argv = code_nav.container_command(code_nav.DOCKER, "img:tag", checkout, self.config, ["idf.py", "x"])
        self.assertEqual(argv[:3], ["docker", "run", "--rm"])
        self.assertEqual(mounts(argv), [f"{self.root}:/workspace/project"])
        self.assertEqual(option(argv, "-w"), "/workspace/project")
        self.assertEqual(argv[-3:], ["img:tag", "idf.py", "x"])

    def test_a_worktree_also_gets_the_main_checkout_git_folder_at_its_own_path(self):
        # git inside the container (the firmware version comes from git describe) follows the worktree's
        # .git file to the main checkout's git folder, by its host path.
        worktree = Path(self.temp.name) / "wt"
        git(self.root, "worktree", "add", "-q", "-b", "topic", str(worktree))
        checkout = code_nav.find_checkout(worktree)
        self.assertEqual(checkout.root, worktree.resolve())
        self.assertEqual(checkout.main_root, self.root)
        argv = code_nav.container_command(code_nav.DOCKER, "img:tag", checkout, self.config, ["true"])
        git_dir = self.root / ".git"
        self.assertEqual(mounts(argv), [f"{worktree.resolve()}:/workspace/project", f"{git_dir}:{git_dir}"])

    def test_docker_runs_as_this_account_with_a_writable_home(self):
        # Files the container writes into the checkout (build/, the index) stay this account's.
        checkout = code_nav.find_checkout(self.root)
        argv = code_nav.container_command(code_nav.DOCKER, "img:tag", checkout, self.config, ["true"])
        self.assertEqual(option(argv, "--user"), f"{os.getuid()}:{os.getgid()}")
        self.assertIn("HOME=/tmp", argv)

    def test_rootless_podman_runs_as_container_root_which_is_this_account(self):
        # Any other user in rootless Podman maps to a borrowed ID, and the files it writes are not ours.
        checkout = code_nav.find_checkout(self.root)
        argv = code_nav.container_command(code_nav.PODMAN, "img:tag", checkout, self.config, ["true"])
        self.assertEqual(argv[0], "docker")
        self.assertEqual(option(argv, "--user"), "0:0")

    def test_the_podman_command_runs_the_container_as_container_root_too(self):
        # An account with rootless Podman and no docker command: the same run line, with podman in front.
        checkout = code_nav.find_checkout(self.root)
        argv = code_nav.container_command(code_nav.PODMAN_COMMAND, "img:tag", checkout, self.config, ["true"])
        self.assertEqual(argv[:3], ["podman", "run", "--rm"])
        self.assertEqual(option(argv, "--user"), "0:0")
        self.assertEqual(mounts(argv), [f"{self.root}:/workspace/project"])
        clangd = code_nav.clangd_command(code_nav.PODMAN_COMMAND, "img:tag", checkout, self.config)
        self.assertEqual(clangd[0], "podman")
        self.assertIn("--init", clangd)

    def test_clangd_runs_with_its_arguments_and_the_host_paths_mapped(self):
        # The answers name host paths, so an agent on the host can open them.
        checkout = code_nav.find_checkout(self.root)
        argv = code_nav.clangd_command(code_nav.DOCKER, "img:tag", checkout, self.config)
        self.assertIn("-i", argv)
        self.assertIn("--init", argv)  # clangd is not PID 1, so stopping the container stops it
        tail = argv[argv.index("img:tag") + 1 :]
        self.assertEqual(tail[0], "clangd")
        self.assertIn("--query-driver=/opt/esp/tools/**/bin/*-elf-*", tail)
        self.assertIn(f"--path-mappings={self.root}=/workspace/project", tail)

    def test_the_index_of_headers_outside_the_checkout_is_kept_in_it(self):
        # clangd keeps the index of ESP-IDF's headers under XDG_CACHE_HOME, which a throwaway container
        # would lose on exit.
        checkout = code_nav.find_checkout(self.root)
        argv = code_nav.clangd_command(code_nav.DOCKER, "img:tag", checkout, self.config)
        self.assertIn("XDG_CACHE_HOME=/workspace/project/.cache/code_nav", argv)

    def test_clangd_reads_code_nav_own_config_which_skips_the_standard_library_index(self):
        # clangd 19 indexes the C++ standard library in every new process, for seconds after the answer and
        # without saving it; a lookup would wait for it on exit. The project's own index still holds the
        # standard library symbols its files use.
        checkout = code_nav.find_checkout(self.root)
        argv = code_nav.clangd_command(code_nav.DOCKER, "img:tag", checkout, self.config)
        self.assertIn("XDG_CONFIG_HOME=/workspace/project/.cache/code_nav/config", argv)
        code_nav.write_clangd_config(checkout)
        text = (self.root / ".cache/code_nav/config/clangd/config.yaml").read_text()
        self.assertIn("Index:\n  StandardLibrary: No\n", text)

    def test_outside_a_git_checkout_there_is_nothing_to_look_up(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(code_nav.CodeNavError, "git"):
            code_nav.find_checkout(Path(folder))


class FakeImage:
    """Stands in for `docker run` of the dev image: records each command line, and on `idf.py reconfigure`
    writes the compile list as ESP-IDF would, with the paths it has inside the container."""

    def __init__(self, root, inside="/workspace/project"):
        self.root, self.inside = root, inside
        self.fail = False
        # False: leaves an existing compile list alone, as CMake may when nothing in it changed.
        self.rewrites = True
        self.runs = []

    def __call__(self, argv):
        self.runs.append(argv)
        if self.fail:
            output = "CMake Error: something\nConfiguring incomplete\n"
            return subprocess.CompletedProcess(argv, 1, stdout=output)
        command = argv[argv.index("img:tag") + 1 :]
        folder = self.root / command[command.index("-B") + 1]
        if (folder / "compile_commands.json").exists() and not self.rewrites:
            return subprocess.CompletedProcess(argv, 0, stdout="")
        folder.mkdir(exist_ok=True)
        entry = {
            "directory": f"{self.inside}/build",
            "file": f"{self.inside}/main/main.cpp",
            "command": "g++",
        }
        (folder / "compile_commands.json").write_text(json.dumps([entry]))
        return subprocess.CompletedProcess(argv, 0, stdout="")


def age(path, seconds):
    """Sets the file's modification time to `seconds` ago."""
    when = time.time() - seconds
    os.utime(path, (when, when))


class CompileListTest(unittest.TestCase):
    """The firmware build's compile list: made when missing, made again when a build input is newer."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = make_repo(Path(self.temp.name) / "clone")
        self.checkout = code_nav.find_checkout(self.root)
        self.config = code_nav.read_config(self.root)
        self.image = FakeImage(self.root)
        self.err = io.StringIO()

    def ensure(self):
        with contextlib.redirect_stderr(self.err):
            code_nav.ensure_compile_list(
                code_nav.DOCKER, "img:tag", self.checkout, self.config, run=self.image
            )

    def configures(self):
        """The ESP-IDF commands the fake image was asked to run."""
        return [argv[argv.index("img:tag") + 1 :] for argv in self.image.runs]

    def test_a_checkout_with_no_build_folder_gets_its_compile_list_made_in_the_image(self):
        # A fresh clone or a new worktree: configure only, no build.
        self.ensure()
        self.assertEqual(self.configures(), [["idf.py", "-B", "build", "reconfigure"]])
        self.assertTrue((self.root / "build" / "compile_commands.json").is_file())
        self.assertIn("compile list", self.err.getvalue())

    def test_a_fresh_compile_list_is_used_as_it_is(self):
        self.ensure()
        self.ensure()
        self.assertEqual(len(self.image.runs), 1)

    def test_a_build_input_newer_than_the_compile_list_makes_it_again(self):
        self.ensure()
        age(self.root / "build" / "compile_commands.json", 60)
        (self.root / "CMakeLists.txt").write_text("# a new source file\n")
        self.ensure()
        self.assertEqual(len(self.image.runs), 2)
        self.assertIn("CMakeLists.txt", self.err.getvalue())

    def test_once_made_again_the_compile_list_counts_as_fresh(self):
        # ESP-IDF may leave compile_commands.json alone when nothing in it changed; it must not be made
        # again on every lookup.
        self.ensure()
        age(self.root / "build" / "compile_commands.json", 60)
        age(self.root / "CMakeLists.txt", 30)
        self.image.rewrites = False
        self.ensure()
        self.ensure()
        self.assertEqual(len(self.image.runs), 2)

    def test_an_older_build_input_and_source_edits_leave_the_compile_list_alone(self):
        self.ensure()
        age(self.root / "CMakeLists.txt", 120)
        (self.root / "main" / "main.cpp").write_text("int main() { return 1; }\n")
        self.ensure()
        self.assertEqual(len(self.image.runs), 1)

    def test_the_other_cmake_projects_are_not_inputs_of_the_firmware_build(self):
        for folder in ("tests/host", "tests/esp32"):
            (self.root / folder).mkdir(parents=True)
            (self.root / folder / "CMakeLists.txt").write_text("project(x)\n")
        git(self.root, "add", ".")
        self.ensure()
        age(self.root / "build" / "compile_commands.json", 60)
        age(self.root / "CMakeLists.txt", 120)
        for folder in ("tests/host", "tests/esp32"):
            (self.root / folder / "CMakeLists.txt").write_text("project(y)\n")
        self.ensure()
        self.assertEqual(len(self.image.runs), 1)

    def test_a_failed_configure_stops_with_its_last_lines(self):
        self.image.fail = True
        with self.assertRaisesRegex(code_nav.CodeNavError, "(?s)configure.*Configuring incomplete"):
            self.ensure()

    def test_a_compile_list_entry_relative_to_its_folder_is_inside_the_dev_image(self):
        (self.root / "build").mkdir()
        entry = {"directory": "/workspace/project/build", "file": "../main/main.cpp"}
        (self.root / "build" / "compile_commands.json").write_text(json.dumps([entry]))
        self.ensure()
        self.assertEqual(self.image.runs, [])

    def test_a_compile_list_made_outside_the_dev_image_is_refused(self):
        # Made on the host, its paths do not exist in the container, and configuring the folder again in
        # the image would fail on its CMake cache.
        (self.root / "build").mkdir()
        entry = {"directory": "/srv/elsewhere/build", "file": "/srv/elsewhere/main/main.cpp"}
        (self.root / "build" / "compile_commands.json").write_text(json.dumps([entry]))
        with self.assertRaisesRegex(code_nav.CodeNavError, "outside the dev image"):
            self.ensure()
        self.assertEqual(self.image.runs, [])


class ImageTest(unittest.TestCase):
    """The dev image, found through scripts/dev/dev_image.py: a lookup never pulls it, setup does."""

    TEMPLATE_IMAGE = "ghcr.io/loptech-hq/esp32-project-template-dev"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.checkout = code_nav.find_checkout(make_repo(self.temp.name))
        self.pulled, self.asked = [], []
        which = mock.patch.object(code_nav.dev_image.shutil, "which", return_value="/usr/bin/docker")
        which.start()
        self.addCleanup(which.stop)
        environ = mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": ""})
        environ.start()
        self.addCleanup(environ.stop)

    def find(self, *, pull, on_machine=(), published=(), engine=code_nav.DOCKER):
        def local_has(reference):
            return reference.rsplit(":", 1)[0] in on_machine

        def registry_has(reference):
            self.asked.append(reference)
            return reference.rsplit(":", 1)[0] in published

        def pull_image(reference):
            self.pulled.append(reference)
            return True

        with contextlib.redirect_stderr(io.StringIO()):
            return code_nav.find_image(
                self.checkout,
                engine,
                pull=pull,
                local_has=local_has,
                registry_has=registry_has,
                pull_image=pull_image,
            )

    def test_a_lookup_uses_the_image_on_this_machine(self):
        reference = self.find(pull=False, on_machine=[self.TEMPLATE_IMAGE])
        self.assertTrue(reference.startswith(self.TEMPLATE_IMAGE + ":"))
        self.assertEqual(self.pulled, [])

    def test_a_lookup_without_the_image_stops_at_once_and_never_pulls(self):
        # The image is several GB: a lookup is not the place to fetch it.
        with self.assertRaisesRegex(code_nav.CodeNavError, "(?s)grep.*code_nav.py setup") as caught:
            self.find(pull=False, published=[self.TEMPLATE_IMAGE])
        self.assertEqual(caught.exception.exit_code, code_nav.NOT_SET_UP)
        self.assertEqual((self.pulled, self.asked), ([], []))

    def test_setup_pulls_the_published_image(self):
        reference = self.find(pull=True, published=[self.TEMPLATE_IMAGE])
        self.assertEqual(self.pulled, [reference])

    def test_setup_with_no_published_image_says_so(self):
        with self.assertRaisesRegex(code_nav.CodeNavError, "No dev image is published"):
            self.find(pull=True)

    def test_without_docker_there_is_no_lookup(self):
        with (
            mock.patch.object(code_nav.dev_image.shutil, "which", return_value=None),
            self.assertRaisesRegex(code_nav.CodeNavError, "(?s)Docker.*grep") as caught,
        ):
            self.find(pull=True)
        self.assertEqual(caught.exception.exit_code, code_nav.NOT_SET_UP)

    def test_with_podman_the_image_is_found_on_a_host_that_has_no_docker_command(self):
        podman_only = lambda name: "/usr/bin/podman" if name == "podman" else None  # noqa: E731
        with mock.patch.object(code_nav.dev_image.shutil, "which", side_effect=podman_only):
            reference = self.find(pull=True, published=[self.TEMPLATE_IMAGE], engine=code_nav.PODMAN_COMMAND)
            self.assertEqual(self.pulled, [reference])
            with self.assertRaisesRegex(code_nav.CodeNavError, "(?s)Docker.*grep"):
                self.find(pull=True, published=[self.TEMPLATE_IMAGE])  # asked for docker: there is none

    def test_podman_missing_says_so(self):
        with (
            mock.patch.object(code_nav.dev_image.shutil, "which", return_value=None),
            self.assertRaisesRegex(code_nav.CodeNavError, "(?s)Podman is not installed.*grep"),
        ):
            self.find(pull=True, engine=code_nav.PODMAN_COMMAND)

    def test_a_docker_command_that_is_podman_counts_as_podman(self):
        self.assertEqual(code_nav.engine_from_version("podman version 5.0.3\n"), code_nav.PODMAN)
        self.assertEqual(code_nav.engine_from_version("Docker version 29.0.1, build abc\n"), code_nav.DOCKER)


class EngineTest(unittest.TestCase):
    """Which container engine runs the dev image: the docker command, else the podman command."""

    def find(self, present, *, usable=True, version="Docker version 29.0.1, build abc\n"):
        """find_engine() on a host that has only the commands named; `info` works or fails."""
        asked = []

        def fake_run(argv, **_):
            asked.append(argv)
            if argv[1] == "--version":
                return subprocess.CompletedProcess(argv, 0, stdout=version)
            return subprocess.CompletedProcess(argv, 0 if usable else 1, stdout="")

        which = lambda name: f"/usr/bin/{name}" if name in present else None  # noqa: E731
        with (
            mock.patch.object(code_nav.shutil, "which", side_effect=which),
            mock.patch.object(code_nav.subprocess, "run", side_effect=fake_run),
        ):
            try:
                return code_nav.find_engine(), asked
            except code_nav.CodeNavError as error:
                return error, asked

    def test_the_docker_command_is_used_when_there_is_one(self):
        engine, asked = self.find(["docker", "podman"])
        self.assertEqual(engine, code_nav.DOCKER)
        self.assertNotIn("podman", [argv[0] for argv in asked])

    def test_a_docker_command_that_is_podman_still_runs_as_container_root(self):
        engine, _ = self.find(["docker"], version="podman version 5.0.3\n")
        self.assertEqual(engine, code_nav.PODMAN)
        self.assertEqual(engine.command, "docker")

    def test_with_no_docker_command_the_podman_command_is_used(self):
        engine, asked = self.find(["podman"])
        self.assertEqual(engine, code_nav.PODMAN_COMMAND)
        self.assertEqual(asked, [["podman", "info"]])

    def test_a_podman_this_account_cannot_use_is_an_error_that_says_so(self):
        error, _ = self.find(["podman"], usable=False)
        self.assertIsInstance(error, code_nav.CodeNavError)
        self.assertEqual(error.exit_code, code_nav.NOT_SET_UP)
        self.assertIn("podman info failed", str(error))

    def test_with_neither_command_there_is_no_lookup(self):
        error, asked = self.find([])
        self.assertIsInstance(error, code_nav.CodeNavError)
        self.assertRegex(str(error), "(?s)docker.*podman.*grep")
        self.assertEqual(asked, [])


class TargetTest(unittest.TestCase):
    """<file>:<line>[:<col>] [symbol]: the position clangd is asked about."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = make_repo(self.temp.name)
        (self.root / "main" / "boot.cpp").write_text("int x;\nvoid Thermostat::increment() { count++; }\n")

    def target(self, spec, symbol=None):
        return code_nav.parse_target(spec, symbol, cwd=self.root)

    def test_the_symbol_names_the_column(self):
        self.assertEqual(self.target("main/boot.cpp:2", "increment"), (self.root / "main/boot.cpp", 1, 17))

    def test_a_column_is_counted_from_one(self):
        self.assertEqual(self.target("main/boot.cpp:2:6"), (self.root / "main/boot.cpp", 1, 5))

    def test_without_a_symbol_the_first_name_on_the_line_is_meant(self):
        self.assertEqual(self.target("main/boot.cpp:2"), (self.root / "main/boot.cpp", 1, 0))

    def test_a_symbol_matches_whole_words_only(self):
        # "count" is in "count++" but not taken from "Thermostat".
        self.assertEqual(self.target("main/boot.cpp:2", "count")[2], 31)

    def test_bad_targets_are_usage_errors(self):
        for spec, symbol, message in (
            ("main/boot.cpp", None, "<file>:<line>"),
            ("main/none.cpp:1", None, "no such file"),
            ("main/boot.cpp:9", None, "has 2 lines"),
            ("main/boot.cpp:0", None, "has 2 lines"),
            ("main/boot.cpp:1", "increment", "not on line 1"),
        ):
            with (
                self.subTest(spec=spec, symbol=symbol),
                self.assertRaisesRegex(code_nav.CodeNavError, message) as caught,
            ):
                self.target(spec, symbol)
            self.assertEqual(caught.exception.exit_code, code_nav.USAGE)


# clangd keeps the checkout's index next to the compile list, and the rest in code_nav's cache.
INDEX_FOLDERS = ("build/.cache/clangd/index", ".cache/code_nav")


class WorktreeIndexTest(unittest.TestCase):
    """A new worktree starts from the main checkout's index: every checkout is mounted at the same path in
    the container, so the index's paths hold for each of them."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.main = make_repo(Path(self.temp.name) / "clone")
        self.worktree = Path(self.temp.name) / "wt"
        git(self.main, "worktree", "add", "-q", "-b", "topic", str(self.worktree))
        self.worktree = self.worktree.resolve()
        for folder in INDEX_FOLDERS:
            (self.main / folder).mkdir(parents=True, exist_ok=True)
            (self.main / folder / "shard.idx").write_text(folder)

    def seed(self, folder):
        with contextlib.redirect_stderr(io.StringIO()):
            code_nav.seed_index(code_nav.find_checkout(folder), code_nav.read_config(folder))

    def test_a_new_worktree_gets_a_copy_of_the_main_checkout_index(self):
        self.seed(self.worktree)
        for folder in INDEX_FOLDERS:
            self.assertEqual((self.worktree / folder / "shard.idx").read_text(), folder)

    def test_a_worktree_index_is_never_overwritten(self):
        (self.worktree / INDEX_FOLDERS[0]).mkdir(parents=True)
        (self.worktree / INDEX_FOLDERS[0] / "shard.idx").write_text("own")
        self.seed(self.worktree)
        self.assertEqual((self.worktree / INDEX_FOLDERS[0] / "shard.idx").read_text(), "own")

    def test_the_main_checkout_is_left_as_it_is(self):
        before = sorted(str(p) for p in self.main.rglob("*") if ".git" not in p.parts)
        self.seed(self.main)
        self.assertEqual(sorted(str(p) for p in self.main.rglob("*") if ".git" not in p.parts), before)


def run_main(argv):
    """Runs the script's main() and returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = code_nav.main(argv)
    return code, out.getvalue(), err.getvalue()


class CommandLineTest(unittest.TestCase):
    """The script as an agent runs it, on this repository."""

    def test_the_repository_devcontainer_json_runs_the_dev_image_clangd_on_the_toolchain(self):
        config = code_nav.read_config(REPO_ROOT)
        self.assertEqual(config.inside, "/workspace/project")
        self.assertEqual(config.clangd, "clangd")  # esp-clang's, on the PATH the image's entrypoint sets
        self.assertTrue(any(arg.startswith("--query-driver=/opt/esp/tools/") for arg in config.clangd_args))
        self.assertEqual(config.compile_dir, "build")

    def test_without_a_command_it_prints_its_usage(self):
        code, out, err = run_main([])
        self.assertEqual(code, code_nav.USAGE)
        self.assertIn("def", out + err)

    def test_a_lookup_without_a_position_is_a_usage_error(self):
        code, _, err = run_main(["def"])
        self.assertEqual(code, code_nav.USAGE)

    def test_a_lookup_on_a_machine_without_the_image_says_use_grep_and_starts_nothing(self):
        with (
            mock.patch.object(code_nav, "find_engine", return_value=code_nav.DOCKER),
            mock.patch.object(code_nav.dev_image.shutil, "which", return_value="/usr/bin/docker"),
            mock.patch.object(code_nav.dev_image, "image_on_machine", return_value=False),
            mock.patch.object(code_nav.dev_image, "pull_image") as pull,
            mock.patch.object(code_nav, "Clangd") as clangd,
        ):
            code, out, err = run_main(["def", "main/main.cpp:1"])
        self.assertEqual(code, code_nav.NOT_SET_UP)
        self.assertIn("Use grep", err)
        self.assertEqual(out, "")
        pull.assert_not_called()
        clangd.assert_not_called()

    def test_a_lookup_on_a_podman_only_host_asks_podman_and_starts_nothing(self):
        # No docker command, rootless Podman, and the dev image not on this machine: the question to Podman
        # is `podman image exists`, the answer is "use grep", and nothing is pulled or started.
        real_run, asked = subprocess.run, []

        def fake_run(argv, **kwargs):
            if argv[0] != "podman":
                return real_run(argv, **kwargs)
            asked.append(argv)
            return subprocess.CompletedProcess(argv, 1 if argv[1:3] == ["image", "exists"] else 0, stdout="")

        podman_only = lambda name: "/usr/bin/podman" if name == "podman" else None  # noqa: E731
        with (
            mock.patch.object(code_nav.shutil, "which", side_effect=podman_only),
            mock.patch.object(code_nav.subprocess, "run", side_effect=fake_run),
            mock.patch.object(code_nav, "Clangd") as clangd,
        ):
            code, out, err = run_main(["def", "main/main.cpp:1"])
        self.assertEqual(code, code_nav.NOT_SET_UP)
        self.assertIn("Use grep", err)
        self.assertNotIn("Docker is not installed", err)
        self.assertEqual(out, "")
        self.assertEqual(asked[0], ["podman", "info"])
        self.assertTrue(any(argv[1:3] == ["image", "exists"] for argv in asked))
        self.assertFalse(any("pull" in argv or "run" in argv for argv in asked))
        clangd.assert_not_called()


class FakeClangd:
    """Stands in for clangd: answers each LSP request with a canned result, and reports diagnostics."""

    def __init__(self, results=None, diagnostics=None):
        self.results, self.reported = results or {}, diagnostics
        self.requests = []

    def request(self, method, params):
        self.requests.append((method, params))
        return self.results.get(method)

    def diagnostics(self, path):
        return self.reported


class AnswerTest(unittest.TestCase):
    """What a lookup prints from clangd's answers, and its exit code."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = make_repo(self.temp.name)
        self.checkout = code_nav.find_checkout(self.root)
        self.config = code_nav.read_config(self.root)

    def answer(self, function, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = function(*args)
        return code, out.getvalue()

    def symbol(self, name, containers):
        location = {
            "uri": "file:///workspace/project/main/main.cpp",
            "range": {"start": {"line": 0, "character": 4}},
        }
        found = [
            {"name": name.rpartition("::")[2], "kind": 12, "containerName": c, "location": location}
            for c in containers
        ]
        return self.answer(
            code_nav.answer_symbol, FakeClangd({"workspace/symbol": found}), self.checkout, self.config, name
        )

    def test_a_definition_is_printed_as_a_checkout_path_with_its_source_line(self):
        # clangd names files by their path in the container when they are not mapped back.
        found = [{"uri": "file:///workspace/project/main/main.cpp", "range": {"start": {"line": 0}}}]
        code, out = self.answer(
            code_nav.answer_position,
            FakeClangd({"textDocument/definition": found}),
            self.checkout,
            self.config,
            "def",
            self.root / "main/main.cpp",
            0,
            4,
        )
        self.assertEqual((code, out), (0, "main/main.cpp:1: int main() { return 0; }\n"))

    def test_a_file_in_the_dev_image_is_named_by_its_path_there(self):
        found = [
            {"uri": "file:///opt/esp/idf/components/log/include/esp_log.h", "range": {"start": {"line": 9}}}
        ]
        _, out = self.answer(
            code_nav.answer_position,
            FakeClangd({"textDocument/definition": found}),
            self.checkout,
            self.config,
            "def",
            self.root / "main/main.cpp",
            0,
            4,
        )
        self.assertEqual(out, "/opt/esp/idf/components/log/include/esp_log.h:10: (in the dev image)\n")

    def test_no_answer_exits_1(self):
        code, out = self.answer(
            code_nav.answer_position,
            FakeClangd(),
            self.checkout,
            self.config,
            "refs",
            self.root / "main/main.cpp",
            0,
            4,
        )
        self.assertEqual((code, out), (1, "no results\n"))

    def test_a_scope_matches_whole_scope_names_only(self):
        code, out = self.symbol("logger::info", ["logger", "other::logger", "blogger"])
        self.assertEqual(code, 0)
        self.assertEqual(out.count("\n"), 2)
        self.assertNotIn("blogger", out)

    def test_check_with_no_report_from_clangd_is_not_a_clean_file(self):
        # A file whose first parse outlasts the wait must not read as one without errors.
        code, out = self.answer(
            code_nav.answer_check, FakeClangd(diagnostics=None), self.checkout, self.root / "main/main.cpp"
        )
        self.assertEqual(code, 1)
        self.assertNotIn("no errors", out)

    def test_check_prints_each_finding_and_fails_on_an_error(self):
        reported = [
            {"severity": 2, "range": {"start": {"line": 0}}, "message": "unused\nmore"},
            {"severity": 1, "range": {"start": {"line": 0}}, "message": "no such type"},
        ]
        code, out = self.answer(
            code_nav.answer_check,
            FakeClangd(diagnostics=reported),
            self.checkout,
            self.root / "main/main.cpp",
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "main/main.cpp:1: warning: unused\nmain/main.cpp:1: error: no such type\n")


if __name__ == "__main__":
    unittest.main()
