"""Tests for scripts/setup/check_host.py: the host check of a new project.

Each test fakes the machine the check looks at: the operating system (platform.system and platform.release),
a PATH that holds only fake tools, and the answer each fake tool gives. A fake tool is a small shell script
that logs how it was called and prints its answer, so no test needs Docker, gh, esptool, Windows or a board.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import contextlib
import io
import os
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "setup"))

import check_host  # noqa: E402

LINUX = ("Linux", "6.8.0-49-generic")
WSL2 = ("Linux", "5.15.167.4-microsoft-standard-WSL2")
# The first WSL 2 kernels, before the -WSL2 suffix.
WSL2_OLD_KERNEL = ("Linux", "4.19.128-microsoft-standard")
WSL1 = ("Linux", "4.4.0-19041-Microsoft")
MACOS = ("Darwin", "24.1.0")
WINDOWS = ("Windows", "10")

DOCKER_RUNNING = ("27.3.1\n", 0)
DOCKER_WSL_INTEGRATION_OFF = (
    "The command 'docker' could not be found in this WSL 2 distro.\n"
    "We recommend to activate the WSL integration in Docker Desktop settings.\n",
    1,
)
APPLE_STUB = ("xcode-select: note: No developer tools were found, requesting install.\n", 1)
DOCKER_STOPPED = (
    "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?\n",
    1,
)
DOCKER_NO_PERMISSION = (
    "permission denied while trying to connect to the Docker daemon socket at "
    "unix:///var/run/docker.sock: Get "
    '"http://%2Fvar%2Frun%2Fdocker.sock/v1.47/version": '
    "dial unix /var/run/docker.sock: connect: permission denied\n",
    1,
)

# (tool on PATH, the name the check gives it, the README section that installs it)
MISSING_ON_PATH = [
    ("docker", "Docker", ("Host Tools", "Docker")),
    ("git", "git", ("Host Tools", "git")),
    ("gh", "GitHub CLI (gh)", ("Host Tools", "GitHub CLI")),
    ("python3", "Python", ("Host Tools", "Python 3")),
]


def readme_sections():
    """Every heading path of README.md: ("Host Tools",), ("Host Tools", "Docker") and so on."""
    paths = set()
    stack = []
    in_fence = False
    for line in (REPO_ROOT / "README.md").read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        match = re.match(r"^(#{2,6}) (.+?)\s*$", line)
        if in_fence or match is None:
            continue
        level = len(match.group(1))
        stack = stack[: level - 2] + [match.group(2)]
        paths.add(tuple(stack))
    return paths


class FakeMachine:
    """A faked host: its operating system, a PATH of fake tools, and a file system root for driver files."""

    def __init__(self, test, system):
        self.test = test
        self.system, self.release = system
        temp = tempfile.TemporaryDirectory()
        test.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.root = self.dir / "root"
        self.usr_bin = self.root / "usr" / "bin"
        self.usr_bin.mkdir(parents=True)
        self.log = self.dir / "calls.log"
        self.log.touch()

    def tool(self, name, answer=("", 0), folder=None, probes=None, **by_first_arg):
        """A fake tool on PATH. It prints answer, or by_first_arg[<its first argument>] when one is given:
        tool("python3", version=("Python 3.12.3\\n", 0)) answers `python3 --version`.
        probes answers `-c <code>` by what the code holds, before the plain `c` answer:
        tool("python3", probes={"serial": ("", 1)}) fails the code that mentions serial."""
        answers = self.dir / "answers" / name
        answers.mkdir(parents=True, exist_ok=True)
        cases = []
        if probes:
            # The code to run is the second argument.
            inner = []
            for probe, (output, code) in sorted(probes.items()):
                (answers / f"probe-{probe}").write_text(output)
                inner.append(f'        *{probe}*) /bin/cat "{answers / f"probe-{probe}"}"; exit {code} ;;')
            by_first_arg.setdefault("c", ("", 0))
            c_output, c_code = by_first_arg.pop("c")
            (answers / "c").write_text(c_output)
            cases.append(
                '    -c) case "$2" in\n'
                + "\n".join(inner)
                + f'\n        *) /bin/cat "{answers / "c"}"; exit {c_code} ;;\n    esac ;;'
            )
        for key, (output, code) in sorted(by_first_arg.items()):
            arg = "-" + key if key == "c" else "--" + key.replace("_", "-")
            (answers / key).write_text(output)
            cases.append(f'    {arg}) /bin/cat "{answers / key}"; exit {code} ;;')
        output, code = answer
        (answers / "default").write_text(output)
        cases.append(f'    *) /bin/cat "{answers / "default"}"; exit {code} ;;')
        script = (folder or self.bin) / name
        script.write_text(
            f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\ncase "$1" in\n' + "\n".join(cases) + "\nesac\n"
        )
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        return self

    def all_tools(self, docker=DOCKER_RUNNING, python="3.12.3", esptool=True, pyserial=True):
        """The tools a Linux, macOS or WSL host needs, all present and answering. esptool and pyserial are
        what the fake python3 can import: the check asks it with python3 -c."""
        self.tool("docker", docker)
        self.tool("git", ("git version 2.43.0\n", 0))
        self.tool(
            "gh", ("gh version 2.45.0 (2024-03-04)\nhttps://github.com/cli/cli/releases/tag/v2.45.0\n", 0)
        )
        self.tool(
            "python3",
            version=(f"Python {python}\n", 0),
            c=("", 0 if esptool else 1),
            probes={"serial": ("", 0 if pyserial else 1)},
        )
        return self

    def without(self, name):
        """Takes a tool off PATH."""
        (self.bin / name).unlink()
        return self

    def mac_drivers(self, *names):
        """macOS's own USB serial drivers on the faked file system, by name: "AppleUSBSLCOM" and so on."""
        for name in names:
            (self.root / "System/Library/DriverExtensions" / f"com.apple.DriverKit-{name}.dext").mkdir(
                parents=True
            )
        return self

    def windows_side(self, esptool=True, drivers=("silabser",), answer=None):
        """powershell.exe, answering the check's question about the Windows side: esptool's server command,
        and the USB serial drivers in Windows' driver store (silabser, ch341ser, ch343ser)."""
        if answer is None:
            lines = ["driver " + name for name in drivers] + (["esptool"] if esptool else []) + ["done"]
            answer = ("\r\n".join(lines) + "\r\n", 0)
        return self.tool("powershell.exe", answer)

    def calls(self):
        return [line for line in self.log.read_text().splitlines() if line]

    def check(self, *argv):
        """Runs the check on this machine. Returns (exit code, stdout, stderr)."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            mock.patch("platform.system", return_value=self.system),
            mock.patch("platform.release", return_value=self.release),
            mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{self.usr_bin}"}),
            mock.patch.object(check_host, "FILE_SYSTEM_ROOT", self.root),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            try:
                code = check_host.main(list(argv))
            except SystemExit as exit_:
                code = exit_.code
        return code, stdout.getvalue(), stderr.getvalue()


class CheckHostTest(unittest.TestCase):
    def machine(self, system):
        return FakeMachine(self, system)

    def assert_missing(self, output, tool, section):
        """output names tool as missing, on one line, with a README section that exists."""
        lines = [line for line in output.splitlines() if line.startswith("missing:") and tool in line]
        self.assertEqual(len(lines), 1, f"no single 'missing:' line for {tool} in:\n{output}")
        reference = "README.md > " + " > ".join(section)
        self.assertIn(reference, lines[0])
        self.assertIn(section, readme_sections(), f"README.md has no section {reference}")
        return lines[0]

    def assert_nothing_missing(self, output):
        self.assertNotIn("missing:", output)


class LinuxTest(CheckHostTest):
    def test_a_linux_host_with_every_tool_passes(self):
        machine = self.machine(LINUX).all_tools()
        code, out, err = machine.check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("Host: Linux", out)
        self.assertIn("ok: Docker 27.3.1, running", out)
        self.assertIn("ok: git 2.43.0", out)
        self.assertIn("ok: GitHub CLI (gh) 2.45.0", out)
        self.assertIn("ok: Python 3.12.3", out)
        self.assert_nothing_missing(out)

    def test_each_missing_tool_is_named_with_the_readme_section_that_installs_it(self):
        for tool, name, section in MISSING_ON_PATH:
            with self.subTest(tool=tool):
                machine = self.machine(LINUX).all_tools().without(tool)
                code, out, err = machine.check()
                self.assertEqual(code, 1, out + err)
                line = self.assert_missing(out, name, section)
                self.assertIn("not found", line)
                # Without python3 there is nothing to look for pyserial with: that line follows from this one.
                self.assertEqual(out.count("missing:"), 2 if tool == "python3" else 1, out)

    def test_pyserial_that_python3_can_import_is_there(self):
        machine = self.machine(LINUX).all_tools(pyserial=True)
        code, out, err = machine.check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("ok: pyserial", out)
        self.assert_nothing_missing(out)

    def test_pyserial_that_python3_cannot_import_counts_as_missing(self):
        machine = self.machine(LINUX).all_tools(pyserial=False)
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "pyserial", ("Host Tools", "pyserial"))
        self.assertIn("board tools", line)
        self.assertIn("find the board", line)
        self.assertIn("--port", line)
        self.assertEqual(out.count("missing:"), 1, out)
        self.assertIn("1 missing", out.splitlines()[-1])

    def test_pyserial_is_looked_for_with_the_python3_the_scripts_run_with(self):
        machine = self.machine(LINUX).all_tools(pyserial=False)
        machine.tool("python", version=("Python 3.12.3\n", 0), probes={"serial": ("", 0)})
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        self.assert_missing(out, "pyserial", ("Host Tools", "pyserial"))
        self.assertTrue(any(call.startswith("python3 -c") for call in machine.calls()), machine.calls())
        self.assertFalse(any(call.startswith("python -c") for call in machine.calls()), machine.calls())

    def test_pyserial_cannot_be_looked_for_without_python3(self):
        machine = self.machine(LINUX).all_tools().without("python3")
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "pyserial", ("Host Tools", "pyserial"))
        self.assertIn("python3", line)

    def test_docker_that_is_installed_but_stopped_counts_as_missing(self):
        machine = self.machine(LINUX).all_tools(docker=DOCKER_STOPPED)
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "Docker", ("Host Tools", "Docker"))
        self.assertIn("not running", line)

    def test_docker_this_user_may_not_use_points_to_the_docker_group(self):
        machine = self.machine(LINUX).all_tools(docker=DOCKER_NO_PERMISSION)
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "Docker", ("Host Tools", "Docker"))
        self.assertIn("docker group", line)

    def test_docker_that_does_not_answer_counts_as_missing(self):
        machine = self.machine(LINUX).all_tools()
        script = machine.bin / "docker"
        script.write_text("#!/bin/sh\nexec /bin/sleep 10\n")
        with mock.patch.object(check_host, "TIMEOUT", 0.5):
            code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "Docker", ("Host Tools", "Docker"))
        self.assertIn("did not answer", line)

    def test_a_python_older_than_3_9_counts_as_missing(self):
        machine = self.machine(LINUX).all_tools(python="3.8.10")
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "Python", ("Host Tools", "Python 3"))
        self.assertIn("3.8.10", line)
        self.assertIn("3.9 or later", line)

    def test_a_python3_that_does_not_run_counts_as_missing(self):
        machine = self.machine(LINUX).all_tools()
        machine.tool(
            "python3", ("xcode-select: note: No developer tools were found, requesting install.\n", 1)
        )
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "Python", ("Host Tools", "Python 3"))
        self.assertIn("did not run", line)

    def test_a_tool_that_answers_without_a_version_counts_as_missing(self):
        machine = self.machine(LINUX).all_tools().tool("gh", ("gh version \n", 0))
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "GitHub CLI (gh)", ("Host Tools", "GitHub CLI"))
        self.assertIn("unexpected answer", line)

    def test_any_other_docker_error_is_passed_on_as_docker_said_it(self):
        machine = self.machine(WSL2).all_tools(docker=DOCKER_WSL_INTEGRATION_OFF).windows_side()
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "Docker", ("Host Tools", "Docker"))
        self.assertIn("could not be found in this WSL 2 distro", line)
        self.assertNotIn("not running", line)

    def test_a_tool_that_cannot_be_started_counts_as_missing(self):
        machine = self.machine(LINUX).all_tools()
        (machine.bin / "git").write_text("#!/no/such/interpreter\n")
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "git", ("Host Tools", "git"))
        self.assertIn("did not run", line)

    def test_linux_needs_neither_esptool_nor_a_usb_serial_driver(self):
        machine = self.machine(LINUX).all_tools(esptool=False)
        code, out, err = machine.check()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("esptool", out)
        self.assertNotIn("USB serial driver", out)


class OtherHostsHaveNoPyserialItemTest(CheckHostTest):
    """pyserial is a Linux item: macOS gets it with esptool, and WSL reaches the board from Windows."""

    def test_no_host_but_linux_looks_for_pyserial(self):
        # Windows without WSL always misses WSL 2, so only the hosts that can pass are held to exit 0.
        machines = {
            "macOS": (self.machine(MACOS).all_tools(pyserial=False).mac_drivers("AppleUSBSLCOM"), 0),
            "WSL": (self.machine(WSL2).all_tools(esptool=False, pyserial=False).windows_side(), 0),
            "Windows": (self.machine(WINDOWS).windows_side(), 1),
        }
        for host, (machine, expected_code) in machines.items():
            with self.subTest(host=host):
                code, out, err = machine.check()
                self.assertEqual(code, expected_code, out + err)
                self.assertNotIn("pyserial", out)
                self.assertFalse(
                    any(call.startswith("python3 -c") and "serial" in call for call in machine.calls()),
                    machine.calls(),
                )


class MacTest(CheckHostTest):
    def mac(self, **tools):
        return self.machine(MACOS).all_tools(**tools).mac_drivers("AppleUSBSLCOM", "AppleUSBCHCOM")

    def test_a_mac_with_every_tool_passes(self):
        code, out, err = self.mac().check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("Host: macOS", out)
        self.assertIn("ok: esptool", out)
        self.assertIn("ok: USB serial driver", out)
        self.assert_nothing_missing(out)

    def test_each_missing_tool_is_named_with_the_readme_section_that_installs_it(self):
        for tool, name, section in MISSING_ON_PATH:
            with self.subTest(tool=tool):
                code, out, err = self.mac().without(tool).check()
                self.assertEqual(code, 1, out + err)
                self.assert_missing(out, name, section)

    def test_esptool_missing_for_python3_is_named_with_its_section(self):
        code, out, err = self.mac(esptool=False).check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "esptool", ("Host Tools", "esptool"))
        self.assertIn("python3", line)

    def test_no_usb_serial_driver_is_named_with_its_section(self):
        code, out, err = self.machine(MACOS).all_tools().check()
        self.assertEqual(code, 1, out + err)
        self.assert_missing(out, "USB serial driver", ("Host Tools", "USB Serial Driver"))

    def test_one_of_the_two_drivers_is_enough(self):
        for driver in ("AppleUSBSLCOM", "AppleUSBCHCOM"):
            with self.subTest(driver=driver):
                code, out, err = self.machine(MACOS).all_tools().mac_drivers(driver).check()
                self.assertEqual(code, 0, out + err)

    def test_apples_stubs_are_never_run_without_the_command_line_tools(self):
        machine = self.mac().without("git").without("python3")
        machine.tool("git", APPLE_STUB, folder=machine.usr_bin)
        machine.tool("python3", APPLE_STUB, folder=machine.usr_bin)
        machine.tool("xcode-select", ("xcode-select: error: unable to get active developer directory\n", 2))
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        git = self.assert_missing(out, "git", ("Host Tools", "git"))
        python = self.assert_missing(out, "Python", ("Host Tools", "Python 3"))
        self.assert_missing(out, "esptool", ("Host Tools", "esptool"))
        self.assertIn("command line tools", git)
        self.assertIn("command line tools", python)
        run = [call.split()[0] for call in machine.calls()]
        self.assertNotIn("git", run)
        self.assertNotIn("python3", run)

    def test_apples_git_and_python3_run_once_the_command_line_tools_are_there(self):
        machine = self.mac().without("git").without("python3")
        machine.tool("git", ("git version 2.39.5 (Apple Git-154)\n", 0), folder=machine.usr_bin)
        machine.tool("python3", folder=machine.usr_bin, version=("Python 3.9.6\n", 0), c=("", 0))
        machine.tool("xcode-select", ("/Library/Developer/CommandLineTools\n", 0))
        code, out, err = machine.check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("ok: git 2.39.5", out)
        self.assertIn("ok: Python 3.9.6", out)

    def test_the_git_stub_of_a_mac_without_command_line_tools_counts_as_missing(self):
        machine = self.mac().tool(
            "git", ("xcode-select: note: No developer tools were found, requesting install.\n", 1)
        )
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "git", ("Host Tools", "git"))
        self.assertIn("did not run", line)


WSL_SECTION = ("Alternate Development Environment: Windows with WSL",)


class WslTest(CheckHostTest):
    def wsl(self, **windows):
        # esptool for WSL's own python3 is not needed: the bridge runs on Windows.
        return self.machine(WSL2).all_tools(esptool=False).windows_side(**windows)

    def test_wsl_with_every_tool_on_both_sides_passes(self):
        code, out, err = self.wsl().check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("Host: WSL", out)
        self.assertIn("ok: esptool on Windows", out)
        self.assertIn("ok: USB serial driver on Windows", out)
        self.assert_nothing_missing(out)

    def test_each_missing_tool_in_wsl_is_named_with_the_readme_section_that_installs_it(self):
        for tool, name, section in MISSING_ON_PATH:
            with self.subTest(tool=tool):
                code, out, err = self.wsl().without(tool).check()
                self.assertEqual(code, 1, out + err)
                self.assert_missing(out, name, section)

    def test_esptool_missing_on_windows_is_named_with_its_section(self):
        code, out, err = self.wsl(esptool=False).check()
        self.assertEqual(code, 1, out + err)
        self.assert_missing(out, "esptool on Windows", ("Host Tools", "esptool"))

    def test_no_usb_serial_driver_on_windows_is_named_with_its_section(self):
        code, out, err = self.wsl(drivers=()).check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "USB serial driver on Windows", ("Host Tools", "USB Serial Driver"))
        self.assertIn("own USB port", line)

    def test_any_of_the_three_drivers_is_enough(self):
        for driver in ("silabser", "ch341ser", "ch343ser"):
            with self.subTest(driver=driver):
                code, out, err = self.wsl(drivers=(driver,)).check()
                self.assertEqual(code, 0, out + err)

    def test_a_windows_side_that_cannot_be_reached_is_reported_for_both_items(self):
        unreachable = {
            "no powershell.exe": lambda machine: machine.without("powershell.exe"),
            "powershell.exe fails": lambda machine: machine.windows_side(answer=("<3>WSL ERROR\n", 1)),
            "powershell.exe stops early": lambda machine: machine.windows_side(answer=("esptool\r\n", 0)),
        }
        for case, break_it in unreachable.items():
            with self.subTest(case=case):
                code, out, err = break_it(self.wsl()).check()
                self.assertEqual(code, 1, out + err)
                esptool = self.assert_missing(out, "esptool on Windows", ("Host Tools", "esptool"))
                driver = self.assert_missing(
                    out, "USB serial driver on Windows", ("Host Tools", "USB Serial Driver")
                )
                self.assertIn("could not check", esptool)
                self.assertIn("could not check", driver)

    def test_the_first_wsl_2_kernels_count_as_wsl_2(self):
        code, out, err = self.machine(WSL2_OLD_KERNEL).all_tools().windows_side().check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("Host: WSL", out)
        self.assertNotIn("WSL 2", out)

    def test_powershell_output_after_its_answer_does_not_hide_the_answer(self):
        noise = '#< CLIXML\r\n<Objs Version="1.1.0.1"><Obj S="progress" RefId="0"></Obj></Objs>\r\n'
        machine = self.wsl(answer=("driver silabser\r\nesptool\r\ndone\r\n" + noise, 0))
        code, out, err = machine.check()
        self.assertEqual(code, 0, out + err)
        self.assertIn("ok: esptool on Windows", out)

    def test_wsl_1_is_pointed_to_wsl_2(self):
        machine = self.machine(WSL1).all_tools().windows_side()
        code, out, err = machine.check()
        self.assertEqual(code, 1, out + err)
        line = self.assert_missing(out, "WSL 2", WSL_SECTION)
        self.assertIn("WSL 1", line)


class WindowsTest(CheckHostTest):
    def test_windows_without_wsl_is_pointed_to_wsl_2(self):
        code, out, err = self.machine(WINDOWS).windows_side().check()
        self.assertEqual(code, 1, out + err)
        self.assertIn("Host: Windows", out)
        line = self.assert_missing(out, "WSL 2", WSL_SECTION)
        self.assertIn("run this check again in WSL", line)

    def test_the_tools_that_belong_in_wsl_are_not_checked_on_windows(self):
        code, out, err = self.machine(WINDOWS).windows_side().check()
        self.assertEqual(out.count("missing:"), 1, out)
        for name in ("Docker", "git", "GitHub CLI", "Python"):
            self.assertNotIn(name, out)

    def test_esptool_and_the_driver_are_checked_on_windows_itself(self):
        code, out, err = self.machine(WINDOWS).windows_side().check()
        self.assertIn("ok: esptool on Windows", out)
        self.assertIn("ok: USB serial driver on Windows", out)
        code, out, err = self.machine(WINDOWS).windows_side(esptool=False, drivers=()).check()
        self.assert_missing(out, "esptool on Windows", ("Host Tools", "esptool"))
        self.assert_missing(out, "USB serial driver on Windows", ("Host Tools", "USB Serial Driver"))

    def test_the_unix_shells_of_windows_count_as_windows(self):
        for system in ("MSYS_NT-10.0-19045", "MINGW64_NT-10.0-19045", "CYGWIN_NT-10.0-19045"):
            with self.subTest(system=system):
                code, out, err = self.machine((system, "3.5.4")).windows_side().check()
                self.assertEqual(code, 1, out + err)
                self.assertIn("Host: Windows", out)
                self.assert_missing(out, "WSL 2", WSL_SECTION)


class CommandLineTest(CheckHostTest):
    def test_an_unknown_operating_system_is_a_setup_error(self):
        code, out, err = self.machine(("FreeBSD", "14.1-RELEASE")).all_tools().check()
        self.assertEqual(code, 2, out + err)
        self.assertIn("Error:", err)
        self.assertIn("FreeBSD", err)

    def test_an_unknown_argument_is_a_usage_error(self):
        code, out, err = self.machine(LINUX).all_tools().check("--install")
        self.assertEqual(code, 2, out + err)

    def test_help_shows_the_full_description(self):
        code, out, err = self.machine(LINUX).all_tools().check("--help")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Exit code", out)

    def test_the_last_line_counts_what_is_missing(self):
        code, out, err = self.machine(LINUX).all_tools().without("gh").without("git").check()
        self.assertEqual(
            out.splitlines()[-1],
            "2 missing. Each line names the README section that installs it. Nothing was installed.",
        )
        code, out, err = self.machine(LINUX).all_tools().check()
        self.assertEqual(out.splitlines()[-1], "Everything the host needs is here.")

    def test_it_only_asks_and_never_installs_or_looks_for_esp_idf(self):
        asked = {
            ("docker", "version"),
            ("git", "--version"),
            ("gh", "--version"),
            ("python3", "--version"),
            ("python3", "-c"),
            ("powershell.exe", "-NoProfile"),
            ("xcode-select", "-p"),
        }
        machines = [
            self.machine(MACOS).all_tools(esptool=False),
            self.machine(WSL2).all_tools().windows_side(),
            self.machine(WINDOWS).windows_side(),
        ]
        for machine in machines:
            with self.subTest(system=machine.system, release=machine.release):
                machine.tool("idf.py").tool("pip").tool("pip3").tool("brew").tool("apt").tool("sudo")
                machine.check()
                calls = [tuple(call.split()[:2]) for call in machine.calls()]
                self.assertTrue(calls)
                for call in calls:
                    self.assertIn(call, asked)


if __name__ == "__main__":
    unittest.main()
