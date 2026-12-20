#!/usr/bin/env python3
"""Host check: does this computer have the tools the project needs outside the dev container?

Usage:
  ./scripts/setup/check_host.py

It finds out which host this is and checks what that host needs. It installs nothing, and it never looks for
ESP-IDF or the other toolchains: they live in the dev container.

  Linux    Docker (installed, running, and usable by your user), git, the GitHub CLI (gh), and Python 3.9 or
           later as python3, the interpreter the scripts run with, plus pyserial for that python3: the board
           tools find the board with it, unless --port is given.
  macOS    The same, plus what the RFC 2217 bridge needs (docs/board_tools.md, "Host setup"): esptool for
           that python3, and macOS's own driver for the board's USB-to-UART chip, CP210x or CH34x. Apple's
           stand-ins for git and python3 are not run without Apple's command line tools, because running one
           opens Apple's installer.
  WSL      The same as Linux inside WSL, plus the Windows side of the bridge, asked through powershell.exe:
           esptool's esp_rfc2217_server command on Windows' PATH, and a CP210x or CH34x driver in Windows'
           driver store. WSL 1 counts as missing WSL 2, because Docker does not run there.
  Windows  Windows without WSL is not supported. It reports WSL 2 as missing, pointing to the README's WSL
           route, and checks the Windows side as above. Run the check again in WSL for the rest.

It prints the host, then one line per item, and last a line that counts what is missing:

  Host: Linux
  ok: Docker 27.3.1, running
  missing: GitHub CLI (gh): not found on PATH. See README.md > Host Tools > GitHub CLI

Each missing line ends with the README section that installs the item: its "##" heading, then the "###"
heading under it. A skill reads those lines and walks through them one at a time, asking before any install.
The USB serial driver line says so when the item may not apply: a board plugged in on the ESP32-S3's own USB
port needs no driver.

Exit code: 0 when everything is there, 1 when something is missing, 2 on a usage or setup error (an operating
system this check does not know).
"""

import argparse
import base64
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

# The root that macOS's driver files and Apple's /usr/bin stand-ins are looked for under.
FILE_SYSTEM_ROOT = Path("/")
# Seconds a tool may take to answer. Docker and PowerShell can be slow to start.
TIMEOUT = 30

MIN_PYTHON = (3, 9)
# Exits 0 when pyserial can be imported with its port listing, the way scripts/dev/board.py imports it.
FIND_PYSERIAL = "import serial.tools.list_ports"
# Exits 0 when esptool's RFC 2217 server can be imported, the way scripts/dev/board.py's bridge imports it.
FIND_ESPTOOL = "import importlib.util, sys; sys.exit(importlib.util.find_spec('esp_rfc2217_server') is None)"

MAC_DRIVER_FOLDER = "System/Library/DriverExtensions"
# (macOS's own driver extension, the chips it drives)
MAC_DRIVERS = (("AppleUSBSLCOM", "CP210x"), ("AppleUSBCHCOM", "CH34x"))

# (driver package in Windows' driver store, the chips it drives)
WINDOWS_DRIVERS = (("silabser", "CP210x"), ("ch341ser", "CH340, CH341"), ("ch343ser", "CH343, CH9102"))
# Asked of PowerShell on the Windows side. It answers "driver <package>" per driver package found, "esptool"
# when esptool's server command is on PATH (esp_rfc2217_server, or esp_rfc2217_server.py before esptool 5),
# and "done", so a run that stopped early is not read as "nothing there". Progress records would come out
# on stderr as CLIXML, so they are turned off.
WINDOWS_QUERY = r"""
$ProgressPreference = 'SilentlyContinue'
$store = Join-Path $env:SystemRoot 'System32\DriverStore\FileRepository'
foreach ($inf in %s) {
    if (Test-Path -Path (Join-Path $store ($inf + '.inf_*'))) { 'driver ' + $inf }
}
$server = Get-Command -Name 'esp_rfc2217_server*' -CommandType Application -ErrorAction SilentlyContinue
if ($server) { 'esptool' }
'done'
""" % ", ".join(f"'{package}'" for package, _chips in WINDOWS_DRIVERS)
NO_DRIVER_NEEDED = "a board on the ESP32-S3's own USB port needs none"

# platform.system() in the Unix shells of Windows: MSYS2, Git Bash and Cygwin.
WINDOWS_SHELLS = ("MSYS_NT", "MINGW", "CYGWIN_NT")

WSL_SECTION = ("Alternate Development Environment: Windows with WSL",)


class SetupError(Exception):
    """The check cannot run here: exit code 2."""


class Item:
    """One thing the host needs: there (ok) or missing, with the README section that installs it."""

    def __init__(self, name, ok, detail="", readme=()):
        self.name = name
        self.ok = ok
        self.detail = detail
        self.readme = readme

    def line(self):
        if self.ok:
            return f"ok: {self.name} {self.detail}".rstrip()
        return f"missing: {self.name}: {self.detail.rstrip('.')}. See README.md > {' > '.join(self.readme)}"


def host_tools(name):
    """A subsection of the README's "Host Tools"."""
    return ("Host Tools", name)


# --- Asking the tools ---


def run(*command):
    """Runs a tool and returns (exit code, what it printed on stdout and stderr). The exit code is None when
    it did not answer within TIMEOUT."""
    try:
        result = subprocess.run(
            list(command),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, ""
    except OSError as error:
        return 127, str(error)
    return result.returncode, result.stdout


def failed(tool, code, output):
    """What went wrong when a tool did not give the answer it should."""
    if code is None:
        return f"{tool} did not answer within {TIMEOUT} s"
    text = output.strip()
    said = text.splitlines()[0] if text else "nothing"
    if code == 0:
        return f"{tool} gave an unexpected answer: {said}"
    return f"{tool} did not run, it said: {said}"


def apple_stand_in(path):
    """True for Apple's /usr/bin stand-in of a developer tool on a Mac without Apple's command line tools.
    Running one opens Apple's installer, so it is never run; xcode-select -p only reads the setting."""
    if platform.system() != "Darwin" or Path(path).parent != FILE_SYSTEM_ROOT / "usr" / "bin":
        return False
    xcode_select = shutil.which("xcode-select")
    if xcode_select is None:
        return False
    code, _output = run(xcode_select, "-p")
    return code != 0


def find(tool, name, readme):
    """Returns (path, None) for a tool that may be run, or (None, the missing Item)."""
    path = shutil.which(tool)
    if path is None:
        return None, Item(name, False, "not found on PATH", readme)
    if apple_stand_in(path):
        return None, Item(
            name,
            False,
            f"Apple's command line tools are not installed, and {path} only stands in for them",
            readme,
        )
    return path, None


# --- The checks ---


def check_docker():
    name, readme = "Docker", host_tools("Docker")
    docker, missing = find("docker", name, readme)
    if missing:
        return missing
    # The server's version: only a running Docker that this user may use answers it.
    code, output = run(docker, "version", "--format", "{{.Server.Version}}")
    said = output.lower()
    if code == 0 and output.strip():
        return Item(name, True, f"{output.strip()}, running")
    if code is not None and "permission denied" in said:
        return Item(
            name, False, "installed, but your user may not use it: add it to the docker group", readme
        )
    if code is not None and ("cannot connect to the docker daemon" in said or "daemon running" in said):
        return Item(name, False, "installed, but not running", readme)
    return Item(name, False, failed("docker", code, output), readme)


def check_version(name, tool, readme, prefix):
    """A tool that answers --version with prefix and then its version."""
    path, missing = find(tool, name, readme)
    if missing:
        return missing
    code, output = run(path, "--version")
    words = output[len(prefix) :].split() if output.startswith(prefix) else []
    if code != 0 or not words:
        return Item(name, False, failed(tool, code, output), readme)
    return Item(name, True, words[0])


def check_python():
    """python3, which the scripts' first line runs, in version MIN_PYTHON or later."""
    name, readme = "Python", host_tools("Python 3")
    python, missing = find("python3", name, readme)
    if missing:
        return missing
    code, output = run(python, "--version")
    match = re.match(r"Python (\d+)\.(\d+)\S*", output.strip())
    if code != 0 or match is None:
        return Item(name, False, failed("python3", code, output), readme)
    version = match.group(0).split()[1]
    if (int(match.group(1)), int(match.group(2))) < MIN_PYTHON:
        needed = ".".join(str(part) for part in MIN_PYTHON)
        return Item(name, False, f"python3 is {version}, the scripts need {needed} or later", readme)
    return Item(name, True, version)


def check_pyserial_for_python3():
    """pyserial, for the python3 the board tools find the board with (Linux; macOS gets it with esptool)."""
    name, readme = "pyserial", host_tools("pyserial")
    python, missing = find("python3", name, readme)
    if missing:
        return Item(name, False, "needs a python3 that runs (the line above)", readme)
    code, _output = run(python, "-c", FIND_PYSERIAL)
    if code != 0:
        return Item(
            name,
            False,
            "not installed for python3, which the board tools need to find the board "
            "(not when --port is given)",
            readme,
        )
    return Item(name, True)


def check_esptool_for_python3():
    """esptool's RFC 2217 server, for the python3 the board tools start it with."""
    name, readme = "esptool", host_tools("esptool")
    python, missing = find("python3", name, readme)
    if missing:
        return Item(name, False, "needs a python3 that runs (the line above)", readme)
    code, _output = run(python, "-c", FIND_ESPTOOL)
    if code != 0:
        return Item(name, False, "not installed for python3", readme)
    return Item(name, True)


def check_mac_driver():
    """macOS's own drivers for the USB-to-UART chips of ESP boards."""
    name = "USB serial driver"
    found = [
        chips
        for driver, chips in MAC_DRIVERS
        if (FILE_SYSTEM_ROOT / MAC_DRIVER_FOLDER / f"com.apple.DriverKit-{driver}.dext").exists()
    ]
    if not found:
        return Item(
            name,
            False,
            f"macOS has no driver for CP210x or CH34x ({NO_DRIVER_NEEDED})",
            host_tools("USB Serial Driver"),
        )
    return Item(name, True, f"({', '.join(found)})")


def ask_windows():
    """Asks the Windows side WINDOWS_QUERY. Returns (the lines it answered, None), or (None, why not)."""
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        return None, "powershell.exe not found on PATH"
    # Encoded, so that no quoting between WSL, Windows and PowerShell can change the query.
    encoded = base64.b64encode(WINDOWS_QUERY.encode("utf-16-le")).decode("ascii")
    code, output = run(powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded)
    lines = [line.strip() for line in output.splitlines()]
    if code != 0 or "done" not in lines:
        return None, failed("powershell.exe", code, output)
    return lines, None


def check_windows_side():
    """esptool and the USB serial driver on Windows, where the RFC 2217 bridge runs."""
    esptool, esptool_readme = "esptool on Windows", host_tools("esptool")
    driver, driver_readme = "USB serial driver on Windows", host_tools("USB Serial Driver")
    lines, why = ask_windows()
    if lines is None:
        return [
            Item(esptool, False, f"could not check it: {why}", esptool_readme),
            Item(driver, False, f"could not check it: {why}", driver_readme),
        ]
    items = [
        Item(esptool, True)
        if "esptool" in lines
        else Item(esptool, False, "no esp_rfc2217_server command on Windows' PATH", esptool_readme)
    ]
    found = [chips for package, chips in WINDOWS_DRIVERS if f"driver {package}" in lines]
    items.append(
        Item(driver, True, f"({'; '.join(found)})")
        if found
        else Item(
            driver,
            False,
            f"no driver for CP210x or CH34x in Windows' driver store ({NO_DRIVER_NEEDED})",
            driver_readme,
        )
    )
    return items


def check_items(host):
    """Every item the host needs, checked."""
    if host == "Windows":
        return [
            Item(
                "WSL 2",
                False,
                "this is Windows without WSL; the project runs in WSL 2, so set it up "
                "and run this check again in WSL",
                WSL_SECTION,
            )
        ] + check_windows_side()
    items = [
        check_docker(),
        check_version("git", "git", host_tools("git"), "git version "),
        check_version("GitHub CLI (gh)", "gh", host_tools("GitHub CLI"), "gh version "),
        check_python(),
    ]
    if host == "Linux":
        items.append(check_pyserial_for_python3())
    if host == "macOS":
        items += [check_esptool_for_python3(), check_mac_driver()]
    if host == "WSL":
        # WSL 2 kernels: 4.19.128-microsoft-standard, later 5.15.167.4-microsoft-standard-WSL2.
        # WSL 1: 4.4.0-19041-Microsoft.
        if "microsoft-standard" not in platform.release().lower():
            items.append(
                Item(
                    "WSL 2",
                    False,
                    "this is WSL 1, where Docker does not run: convert the "
                    "distribution with wsl --set-version <distribution> 2",
                    WSL_SECTION,
                )
            )
        items += check_windows_side()
    return items


def detect_host():
    """Linux, macOS, WSL or Windows."""
    system = platform.system()
    if system == "Darwin":
        return "macOS"
    if system == "Linux":
        return "WSL" if "microsoft" in platform.release().lower() else "Linux"
    if system == "Windows" or system.startswith(WINDOWS_SHELLS):
        return "Windows"
    raise SetupError(
        f"Unknown host operating system '{system}'. This check knows Linux, macOS, Windows and WSL."
    )


def main(argv=None):
    argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    ).parse_args(argv)
    try:
        host = detect_host()
    except SetupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    print(f"Host: {host}")
    items = check_items(host)
    for item in items:
        print(item.line())
    missing = sum(1 for item in items if not item.ok)
    if missing:
        print(
            f"{missing} missing. Each line names the README section that installs it. Nothing was installed."
        )
        return 1
    print("Everything the host needs is here.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
