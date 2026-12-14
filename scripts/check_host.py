#!/usr/bin/env python3
"""Host check: does this computer have the tools the project needs outside the dev container?

Usage:
  ./scripts/check_host.py

It finds out which host this is and checks what that host needs. It installs nothing, and it never looks for
ESP-IDF or the other toolchains: they live in the dev container.

  Linux    Docker (installed, running, and usable by your user), git, the GitHub CLI (gh), and Python 3.9 or
           later as python3, the interpreter the scripts run with.
  macOS    The same, plus what the RFC 2217 bridge needs (docs/board_tools.md, "Host setup"): esptool for
           that python3, and macOS's own driver for the board's USB-to-UART chip, CP210x or CH34x.
  WSL      The same as Linux inside WSL, plus the Windows side of the bridge, asked through powershell.exe:
           esptool's esp_rfc2217_server command on Windows' PATH, and a CP210x or CH34x driver in Windows'
           driver store. WSL 1 counts as missing WSL 2, because Docker does not run there.
  Windows  Windows without WSL is not supported. It reports WSL 2 as missing, pointing to the README's WSL
           route, and checks the Windows side as above. Run the check again in WSL for the rest.

It prints the host, then one line per item, and last a line that counts what is missing:

  Host: Linux
  ok: Docker 27.3.1, running
  missing: GitHub CLI (gh): not found on PATH. See README.md > Host Tools > GitHub CLI

Each missing line names the README section that installs the item, as the headings to follow from the top
of README.md. A skill reads those lines and walks through them one at a time, asking before any install.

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

# The root the macOS driver files are looked for under.
FILE_SYSTEM_ROOT = Path("/")
# Seconds a tool may take to answer. Docker and PowerShell can be slow to start.
TIMEOUT = 30

MIN_PYTHON = (3, 9)
MIN_PYTHON_TEXT = "3.9"
# Exits 0 when esptool's RFC 2217 server can be imported, the way scripts/board.py's bridge imports it.
FIND_ESPTOOL = "import importlib.util, sys; sys.exit(importlib.util.find_spec('esp_rfc2217_server') is None)"

MAC_DRIVER_FOLDER = "System/Library/DriverExtensions"
# (macOS's own driver extension, the chips it drives)
MAC_DRIVERS = (("AppleUSBSLCOM", "CP210x"), ("AppleUSBCHCOM", "CH34x"))

# (driver package in Windows' driver store, the chips it drives)
WINDOWS_DRIVERS = (("silabser", "CP210x"), ("ch341ser", "CH340, CH341"), ("ch343ser", "CH343, CH9102"))
# Asked of PowerShell on the Windows side. It answers "driver <package>" per driver package found, "esptool"
# when esptool's server command is on PATH (esp_rfc2217_server, or esp_rfc2217_server.py before esptool 5),
# and "done" last, so a run that stopped early is not read as "nothing there".
WINDOWS_QUERY = r"""
$store = Join-Path $env:SystemRoot 'System32\DriverStore\FileRepository'
foreach ($inf in %s) {
    if (Test-Path -Path (Join-Path $store ($inf + '.inf_*'))) { 'driver ' + $inf }
}
$server = Get-Command -Name 'esp_rfc2217_server*' -CommandType Application -ErrorAction SilentlyContinue
if ($server) { 'esptool' }
'done'
""" % ", ".join(f"'{package}'" for package, _chips in WINDOWS_DRIVERS)

# platform.system() in the Unix shells of Windows: MSYS2, Git Bash and Cygwin.
WINDOWS_SHELLS = ("MSYS_NT", "MINGW", "CYGWIN_NT")

WSL_SECTION = ("Alternate Development Environment: Windows with WSL",)


class SetupError(Exception):
    """The check cannot run here: exit code 2."""


class Item:
    """One thing the host needs: there (ok) or missing, with the README section that installs it."""

    def __init__(self, name, ok, detail="", section=()):
        self.name = name
        self.ok = ok
        self.detail = detail
        self.section = section

    def line(self):
        if self.ok:
            return f"ok: {self.name} {self.detail}".rstrip()
        return f"missing: {self.name}: {self.detail}. See README.md > {' > '.join(self.section)}"


def section(name):
    """A subsection of the README's "Host Tools"."""
    return ("Host Tools", name)


# --- Asking the tools ---


def run(*command):
    """Runs a tool and returns (exit code, what it printed on stdout and stderr). The exit code is None when
    it did not answer within TIMEOUT."""
    try:
        result = subprocess.run(list(command), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, timeout=TIMEOUT,
                                check=False)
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
    return f"{tool} did not run, it said: {text.splitlines()[0] if text else 'nothing'}"


# --- The checks ---


def check_docker():
    name, where = "Docker", section("Docker")
    docker = shutil.which("docker")
    if docker is None:
        return Item(name, False, "not found on PATH", where)
    # The server's version: only a running Docker that this user may use answers it.
    code, output = run(docker, "version", "--format", "{{.Server.Version}}")
    if code is None:
        return Item(name, False, f"installed, but did not answer within {TIMEOUT} s", where)
    if code != 0 and "permission denied" in output.lower():
        return Item(name, False, "installed, but your user may not use it: add it to the docker group", where)
    if code != 0:
        return Item(name, False, "installed, but not running", where)
    return Item(name, True, f"{output.strip()}, running")


def check_version(name, tool, where, prefix):
    """A tool that answers --version with prefix and then its version."""
    path = shutil.which(tool)
    if path is None:
        return Item(name, False, "not found on PATH", where)
    code, output = run(path, "--version")
    if code != 0 or not output.startswith(prefix):
        return Item(name, False, failed(tool, code, output), where)
    return Item(name, True, output[len(prefix):].split()[0])


def check_python():
    """python3, which the scripts' first line runs, in version MIN_PYTHON or later."""
    name, where = "Python", section("Python 3")
    python = shutil.which("python3")
    if python is None:
        return Item(name, False, "not found on PATH", where)
    code, output = run(python, "--version")
    match = re.match(r"Python (\d+)\.(\d+)\S*", output.strip())
    if code != 0 or match is None:
        return Item(name, False, failed("python3", code, output), where)
    version = match.group(0).split()[1]
    if (int(match.group(1)), int(match.group(2))) < MIN_PYTHON:
        return Item(name, False, f"python3 is {version}, the scripts need {MIN_PYTHON_TEXT} or later", where)
    return Item(name, True, version)


def check_esptool_for_python3():
    """esptool's RFC 2217 server, for the python3 the board tools start it with."""
    name, where = "esptool", section("esptool")
    python = shutil.which("python3")
    if python is None:
        return Item(name, False, "needs python3, which is not found", where)
    code, _output = run(python, "-c", FIND_ESPTOOL)
    if code != 0:
        return Item(name, False, "not installed for python3", where)
    return Item(name, True)


def check_mac_driver():
    """macOS's own drivers for the USB-to-UART chips of ESP boards."""
    name = "USB serial driver"
    found = [chips for driver, chips in MAC_DRIVERS
             if (FILE_SYSTEM_ROOT / MAC_DRIVER_FOLDER / f"com.apple.DriverKit-{driver}.dext").exists()]
    if not found:
        return Item(name, False, "macOS has no driver for CP210x or CH34x", section("USB Serial Driver"))
    return Item(name, True, f"({', '.join(found)})")


def ask_windows():
    """Asks the Windows side WINDOWS_QUERY. Returns (the lines it answered, None), or (None, why not)."""
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        return None, "powershell.exe not found on PATH"
    # Encoded, so that no quoting between WSL, Windows and PowerShell can change the query.
    encoded = base64.b64encode(WINDOWS_QUERY.encode("utf-16-le")).decode("ascii")
    code, output = run(powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded)
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if code != 0 or not lines or lines[-1] != "done":
        return None, failed("powershell.exe", code, output)
    return lines, None


def check_windows_side():
    """esptool and the USB serial driver on Windows, where the RFC 2217 bridge runs."""
    esptool = ("esptool on Windows", section("esptool"))
    driver = ("USB serial driver on Windows", section("USB Serial Driver"))
    lines, why = ask_windows()
    if lines is None:
        return [Item(name, False, f"could not check it: {why}", where) for name, where in (esptool, driver)]
    items = []
    if "esptool" in lines:
        items.append(Item(esptool[0], True))
    else:
        items.append(Item(esptool[0], False, "no esp_rfc2217_server command on Windows' PATH", esptool[1]))
    found = [chips for package, chips in WINDOWS_DRIVERS if f"driver {package}" in lines]
    if found:
        items.append(Item(driver[0], True, f"({'; '.join(found)})"))
    else:
        items.append(Item(driver[0], False, "no driver for CP210x or CH34x in Windows' driver store",
                          driver[1]))
    return items


def check_items(host):
    """Every item the host needs, checked."""
    if host == "Windows":
        return [Item("WSL 2", False, "this is Windows without WSL; the project runs in WSL 2, so set it up "
                     "and run this check again in WSL", WSL_SECTION)] + check_windows_side()
    items = [check_docker(),
             check_version("git", "git", section("git"), "git version "),
             check_version("GitHub CLI (gh)", "gh", section("GitHub CLI"), "gh version "),
             check_python()]
    if host == "macOS":
        items += [check_esptool_for_python3(), check_mac_driver()]
    if host == "WSL":
        if "wsl2" not in platform.release().lower():
            items.append(Item("WSL 2", False, "this is WSL 1, where Docker does not run: convert the "
                              "distribution with wsl --set-version <distribution> 2", WSL_SECTION))
        items += check_windows_side()
    return items


def detect_host():
    """Linux, macOS, WSL or Windows."""
    system = platform.system()
    if system == "Darwin":
        return "macOS"
    if system == "Linux":
        # WSL's kernels name themselves: 5.15.167.4-microsoft-standard-WSL2, 4.4.0-19041-Microsoft (WSL 1).
        return "WSL" if "microsoft" in platform.release().lower() else "Linux"
    if system == "Windows" or system.startswith(WINDOWS_SHELLS):
        return "Windows"
    raise SetupError(f"Unknown host operating system '{system}'. This check knows Linux, macOS, Windows and "
                     "WSL.")


def main(argv=None):
    argparse.ArgumentParser(description=__doc__,
                            formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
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
        print(f"{missing} missing. Each line names the README section that installs it. "
              "Nothing was installed.")
        return 1
    print("Everything the host needs is here.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
