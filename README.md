# Project

This is a template for ESP32 based projects.

<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
## Start a New Project

The template ships example code that proves its tooling works: a boot counter module, two sample faults with
their e2e suite, and a board-only PSRAM suite. A new project removes it first.

A repository made with GitHub's "Use this template" does that by itself: the Template cleanup workflow runs on
its first push to `main` and pushes the stripped result as one commit. Pull before you start. Anywhere else,
or if that workflow failed, strip by hand:

```bash
./scripts/strip_template_examples.py --dry-run   # list what would change
./scripts/strip_template_examples.py             # remove the examples and stage the result
git commit -m "chore: Strip the template examples"
```

`/new-project` runs the same script when the workflow did not. The script needs a clean git tree, fails if any
example name is left behind, and removes itself, this section included.

<!-- TEMPLATE-EXAMPLE-END strip -->

# Development Environment Setup

**Note**: We recommend using a Linux host for development. One key reason is that attaching BLE devices to the
Docker container is fully supported in Linux, but it is not possible in Windows when using WSL. This is needed
for testing BLE provisioning with Python script.

## Common Setup

1. **Install the host tools**:

    - Docker, git, the GitHub CLI and Python 3; on Linux also pyserial, and esptool for `--bridge` only; on
      macOS and Windows also esptool and the board's USB serial driver. "Host Tools" below says how for each.
    - `./scripts/check_host.py` lists the ones missing, each with its section there. It installs nothing.

2. **Install VS Code**:

    - Download and install VS Code from [here](https://code.visualstudio.com/).
    - Install the following extensions:
        - "Dev Containers"
        - (Optional but recommended) "Remote - WSL" (for Windows users)

3. **Set up SSH Key**:

    - **Generate an SSH Key**: Follow
      [this guide](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/generating-a-new-ssh-key-and-adding-it-to-the-ssh-agent)
      to generate a new SSH key and add it to your SSH agent.
    - **Add SSH Key to GitHub**: Follow the instructions in the same guide to add your SSH key to GitHub.

4. **Cloud tools (optional)**:

    - The dev container needs no cloud account and has no AWS tools by default.
    - Only if your team keeps the secure boot signing key in AWS S3: follow
      [docs/cloud-key-storage-aws.md](docs/cloud-key-storage-aws.md) to turn the AWS tools on.

5. **Clone the Repository**:

    - Clone the repository:
        ```bash
        git clone git@github.com:your-github/project.git
        ```
    - Ensure you clone the repository in a location with good performance, preferably not in a Windows
      filesystem if using WSL.

## Host Tools

ESP-IDF and the other toolchains live in the dev container, so the host needs only the tools below.
`./scripts/check_host.py` checks them: it names each missing one with its section here and installs nothing.

| Tool | Linux | macOS | Windows |
|---|---|---|---|
| Docker, running | Docker Engine | Docker Desktop | Docker Desktop, with WSL integration |
| git | yes | yes | in WSL |
| GitHub CLI (`gh`) | yes | yes | in WSL |
| Python 3.9 or later, as `python3` | yes | yes | in WSL |
| pyserial | for `python3` | not needed | not needed |
| esptool | only for `--bridge` | for `python3` | in Windows |
| USB serial driver | built in | built in | in Windows |
| gitleaks 8.30.1, optional | release archive | release archive | in WSL |

On Windows, run the check in WSL. It asks Windows about esptool and the driver through `powershell.exe`.
gitleaks is optional, so the check leaves it out: without it the commit hook skips its secrets scan with a
warning, and the `Secrets` PR check still runs it.

### Docker

- **Linux**: Docker Engine, from the [installation guide for Linux](https://docs.docker.com/engine/install/).
  Start it with `sudo systemctl enable --now docker`, and add your user to the `docker` group ("Add User to
  Docker Group" below).
- **macOS**: Docker Desktop, from
  [Docker's guide](https://docs.docker.com/desktop/setup/install/mac-install/). Start the Docker Desktop app.
- **Windows**: Docker Desktop, from
  [Docker's guide](https://docs.docker.com/desktop/setup/install/windows-install/), with WSL integration on
  for your Ubuntu (step 2 of "Alternate Development Environment: Windows with WSL"), and your WSL user in the
  `docker` group (step 3 there). Start the Docker Desktop app.

The check asks Docker for its version, so it also fails while Docker is stopped, or while your user may not
use it.

### git

- **Linux and WSL**: `sudo apt install git`, or your distribution's package manager.
- **macOS**: `xcode-select --install`, which brings git with Apple's command line tools, or
  `brew install git`.

### GitHub CLI

- **Linux and WSL**: from GitHub's apt repository, as the
  [Linux install guide](https://github.com/cli/cli/blob/trunk/docs/install_linux.md) says. The distribution's
  own package can be too old.
- **macOS**: `brew install gh`.

Then log in once: `gh auth login`.

### Python 3

The host scripts (`scripts/*.py`) run with `python3`, version 3.9 or later.

- **Linux and WSL**: `sudo apt install python3`. Ubuntu has it already.
- **macOS**: `brew install python`, or the `python3` of Apple's command line tools (`xcode-select --install`)
  when it is 3.9 or later.

### pyserial

Linux only. The board tools find the board with pyserial, so without it a board command needs `--port`
([docs/board_tools.md](docs/board_tools.md)). macOS gets pyserial with esptool, and WSL reaches the board from
Windows ("esptool" below). It has to be installed for the same `python3` the scripts run with.

- **Linux**: `sudo apt install python3-serial` on Debian and Ubuntu, `sudo dnf install python3-pyserial` on
  Fedora. Or `python3 -m pip install pyserial`, where pip may install into the system's Python; Ubuntu 23.04
  and later refuse that, so use the package there.

### esptool

macOS and Windows need it; Linux only for `./scripts/board.py <command> --bridge`. Docker on macOS and Windows
cannot pass the board's USB serial port into the container, so esptool's RFC 2217 server serves it from the
host ("The serial port" under "Flash the Board"). `--bridge` does the same on Linux; without it the port is
passed in.

- **Linux**: the bridge imports `esp_rfc2217_server`, so esptool has to be installed for the `python3` that runs
  `board.py`. `pipx install esptool` does not do: pipx keeps esptool in a virtualenv of its own, not in that
  `python3`. Neither does `sudo apt install esptool`: Ubuntu 24.04's package is 4.7.0, which ships no
  `esp_rfc2217_server` module and is older than the esptool in the dev image. Ubuntu 23.04 and later also
  refuse `pip install` into the system's Python. Use a virtualenv, and run `board.py` with its `python3`
  (esptool brings pyserial, so the board is found too):
    ```bash
    sudo apt install python3-venv    # Debian and Ubuntu; the venv module is a package of its own there
    python3 -m venv ~/.venvs/board-tools
    ~/.venvs/board-tools/bin/python3 -m pip install esptool
    ~/.venvs/board-tools/bin/python3 ./scripts/board.py info --bridge
    ```
- **macOS**: `python3 -m pip install esptool`, for the same `python3` the scripts run with: the board tools
  start the server with it.
- **Windows**: in Windows, not in WSL. Install [Python for Windows](https://www.python.org/downloads/windows/)
  with its "Add python.exe to PATH" option, then run `py -m pip install esptool` in PowerShell. The check
  looks for the `esp_rfc2217_server` command this adds.

### USB Serial Driver

The board's USB-to-UART chip, CP210x (Silicon Labs) or CH34x (WCH), needs a driver on the computer the board
is plugged into. Linux has both. A board plugged in on the ESP32-S3's own USB port needs none: skip this one.

- **macOS**: macOS carries drivers for both chips (`AppleUSBSLCOM` and `AppleUSBCHCOM`), and the check looks
  for them. If it finds neither, install the chip maker's driver, as for Windows.
- **Windows**: Windows Update usually installs the driver the first time the board is plugged in. Plug the
  board in, wait for its COM port in Device Manager, then run the check again. Otherwise install the chip
  maker's driver: [CP210x](https://www.silabs.com/developers/usb-to-uart-bridge-vcp-drivers) from Silicon
  Labs, or from [WCH](https://www.wch-ic.com/) CH341SER for CH340 and CH341, CH343SER for CH343 and CH9102.

### gitleaks

The commit hook's secrets scan (`scripts/check_secrets.sh`): it refuses a commit that stages a private key
or a token, and names the file and the line. Version 8.30.1, the one the `Secrets` PR check pins. The dev
container has it, so a commit made there is scanned. For a commit made on the host, install it there. Take
the release archive and check it against the release's checksums file (`gitleaks_8.30.1_checksums.txt`), which
`sha256sum --check --ignore-missing` reads:

- **Linux and WSL**: `gitleaks_8.30.1_linux_x64.tar.gz` (`linux_arm64` on ARM), from the
  [v8.30.1 release](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1).
- **macOS**: `gitleaks_8.30.1_darwin_arm64.tar.gz` (`darwin_x64` on Intel), from the same release.
  `brew install gitleaks` installs Homebrew's current version, which may not be 8.30.1.

```bash
gh release download v8.30.1 -R gitleaks/gitleaks -p 'gitleaks_8.30.1_linux_x64.tar.gz' \
    -p 'gitleaks_8.30.1_checksums.txt'
sha256sum --check --ignore-missing gitleaks_8.30.1_checksums.txt
tar -xzf gitleaks_8.30.1_linux_x64.tar.gz gitleaks && sudo install gitleaks /usr/local/bin/
```

On macOS, `shasum -a 256 --check --ignore-missing` does the check. The hook and the scan take `GITLEAKS`, a
path to gitleaks, before the one on PATH.

## Preferred Development Environment: Linux Host

1. **Configure Docker**:

    - Ensure Docker is installed and running on your Linux system.

2. **Add User to Docker Group**:

    - To run Docker commands without `sudo`, add your user to the Docker group:
        ```bash
        sudo usermod -aG docker $USER
        ```
    - Log out and back in for this change to take effect.

3. **Open Repository in VS Code**:

    - Open the cloned folder in VS Code:
        ```bash
        code <repo>
        ```
    - You should be prompted to open the folder inside a development container. Click "Reopen in container".
    - If not prompted, use the button on the bottom left (><) and select "Reopen in container".
    - Your development container is starting. The first time, this will take quite a while because the image
      needs to be built from [Dockerfile](.devcontainer/Dockerfile). Click on "Show Log" to get a progress bar.

4. **Build the Project**:

    - Select `"ESP-IDF: Build Project"` from the bottom of VS Code, or run `idf.py build` in the container's
      terminal.

## Alternate Development Environment: Windows with WSL

Windows without WSL is not supported: the scripts and the dev container run in WSL 2. Windows itself needs
only esptool and the board's USB serial driver ("Host Tools").

1. **Install Ubuntu in WSL**:

    - Install WSL 2 with a current Ubuntu LTS, such as 24.04, the release the dev container uses:
      [Install WSL](https://learn.microsoft.com/en-us/windows/wsl/install).

2. **Configure Docker to Access WSL**:

    - Turn on WSL integration for that Ubuntu in Docker Desktop (Settings > Resources > WSL integration). See
      [Docker Desktop WSL 2 backend](https://docs.docker.com/desktop/features/wsl/).

3. **Configure User in WSL**:

    - Add your WSL user to the Docker group:
        ```bash
        sudo usermod -aG docker $USER
        ```

4. **Copy SSH Keys to WSL (if needed)**:

    - If you generated your SSH key on Windows, copy it to your WSL instance:
        ```bash
        cp -r /mnt/c/Users/USERNAME/.ssh ~/.ssh
        chmod 600 ~/.ssh/id_ed25519
        eval `ssh-agent -s`
        ssh-add ~/.ssh/id_ed25519
        ```

5. **Set Up SSH Agent in WSL**:

    - Ensure SSH agent is correctly configured in WSL:
        ```bash
        if [ -z "$SSH_AUTH_SOCK" ]; then
           RUNNING_AGENT="`ps -ax | grep 'ssh-agent -s' | grep -v grep | wc -l | tr -d '[:space:]'`"
           if [ "$RUNNING_AGENT" = "0" ]; then
                ssh-agent -s &> $HOME/.ssh/ssh-agent
           fi
           eval `cat $HOME/.ssh/ssh-agent`
        fi
        ssh-add <path to ssh key>
        ```

6. **Open Repository in VS Code**:

    - Open the repository in VS Code using WSL:
        ```bash
        code <repo>
        ```
    - You should be prompted to open the folder inside a development container. Click "Reopen in container".
    - Your development container is starting. The first time, this will take quite a while because the image
      needs to be built from [Dockerfile](.devcontainer/Dockerfile). Click on "Show Log" to get a progress
      bar.
    - The container can use a lot of RAM (over 10 GB), enough to slow Windows down or force a reboot. To cap
      what WSL takes, set `memory` and `processors` in `%UserProfile%\.wslconfig`, with no spaces after the
      values: [WSL settings](https://learn.microsoft.com/en-us/windows/wsl/wsl-config). Docker Desktop must use
      the WSL 2 based engine for that to apply to the container.

7. **Build the Project**:

    - Select `"ESP-IDF: Build Project"` from the bottom of VS Code, or run `idf.py build` in the container's
      terminal.

## Flash the Board

Build, flash and watch the board from the dev container's terminal or from VS Code. Each kind of build has its
own folder: `build/` for the plain dev build, `build_dev/` and `build_release/` for the ZIP builds, and more
([docs/standards/build-system.md](docs/standards/build-system.md), "Build folders").

### From the command line

```bash
idf.py build                          # dev build in build/
./scripts/board.py info               # is this board the one the build is for? (chip, flash, PSRAM)
idf.py -p /dev/ttyACM0 flash          # write build/ to the board
./scripts/board.py monitor            # watch it run, backtraces decoded; Ctrl+] quits
```

`idf.py -B <folder> -p <port> flash` writes another build folder. `-p` can be left out when only one board is
connected.

### From VS Code

- "ESP-IDF: Build your project", then "ESP-IDF: Flash your project", with the serial port picked in the
  status bar.
- Terminal, Run Task: "Monitor: Start the monitor" and "Erase Flash" call `scripts/board.py`, so they find
  the board and save the monitor log the same way as the command line.

### The serial port

- **Linux**: the board is `/dev/ttyACM0` or `/dev/ttyUSB0`, or a higher number when other USB serial devices
  are connected. `./scripts/board.py info` shows which board it found.
- **macOS and Windows**: Docker cannot pass a USB serial port into the container. Serve it from the host with
  esptool's RFC 2217 server (`pip install esptool`; on Windows install the board's USB serial driver first,
  CP210x or CH34x), then use `rfc2217://host.docker.internal:4000?ign_set_control` as the port in the
  container:
    ```bash
    esp_rfc2217_server -v -p 4000 <port>    # COM6 on Windows, /dev/cu.usbserial-<n> on macOS
    ```
    That server listens on every network interface: anyone on the network can reach the board while it runs.
    The board tools start their own on 127.0.0.1 only (below). Espressif's guide:
    [remote serial ports](https://docs.espressif.com/projects/esptool/en/latest/esp32s3/esptool/remote-serial-ports.html).

### Board tools

`scripts/board.py` covers the debug steps whose flags nobody remembers:

| Command | Does |
|---|---|
| `./scripts/board.py info` | Chip, flash size and in-package PSRAM, compared with the build. Exits 1 on a mismatch. |
| `./scripts/board.py coredump` | The core dump on the board, decoded to the crashing function. `--file` reads a QEMU flash image. |
| `./scripts/board.py monitor` | Serial monitor with decoded backtraces, saved to `<build dir>/monitor/<time>.log`. |
| `./scripts/board.py erase` | Erases the whole flash after asking; `--yes` does not ask. |

They take `--build-dir <folder>` for a build other than `build/`, and `--port <port>`. They run in the dev
container, and on a host without ESP-IDF through Docker in the dev image, which they pull the first time. On
macOS and Windows they start the RFC 2217 bridge themselves. Details and the setup per host:
[docs/board_tools.md](docs/board_tools.md).

### Release ZIPs

A ZIP from `./scripts/build_release.sh` or the release workflow is flashed with any Espressif tool; the
`README.md` inside it says how. A release ZIP locks the unit at its first boot, for good: never flash one to a
dev board, and read [docs/security_hardening.md](docs/security_hardening.md) before flashing a real unit.

## Host Support

The dev container is set up for a Linux host. It shares the host's network and binds Linux paths into the
container (`/dev`, `/run/udev`, `/var/run/dbus`, `/var/lib/bluetooth`, `/tmp/.X11-unix`) for boards, BLE and
Wi-Fi control. A board plugged in after the container started shows up in it.

-   **macOS**: not tested. Docker Desktop binds only the folders it shares from the Mac
    ([File sharing](https://docs.docker.com/desktop/settings-and-maintenance/settings/)), and these paths are
    not among them, so the container is not expected to start as it is set up here. Contributions welcome.
-   **Windows**: the WSL steps above, with the board reached over the network (step 2 of "Flash the Board").
    Not tested.

# Release Process

Documentation outlines the step-by-step [process](docs/release_process.md) to release production-ready
firmware for the project using GitHub Actions CI/CD.

A release unit locks itself at its first boot and cannot be unlocked. Read
[docs/security_hardening.md](docs/security_hardening.md) before flashing one.

# Agentic Development Workflows

This template includes agent configurations to support structured, standard-compliant ESP-IDF project
development. `AGENTS.md` holds the instructions every coding agent reads; `CLAUDE.md` imports it for Claude
Code.

## How It Works

Agents follow the rules in `docs/standards/`:

| Document | Covers |
|---|---|
| `docs/standards/architecture-patterns.md` | Interface/implementation separation, DI, composition root |
| `docs/standards/coding-standards.md` | Naming, file organization, C++17, git conventions |
| `docs/standards/testing-strategy.md` | 3-tier testing: host, on-target, E2E |
| `docs/standards/build-system.md` | ESP-IDF CMake, managed components, sdkconfig |
| `docs/standards/security-and-release.md` | Secure boot, flash encryption, release process |
| `docs/standards/change-management.md` | Minimal-change principle, interface changes, behaviour patterns, regression checklist |
| `docs/standards/definition-of-done.md` | What every task meets before it is done; leftovers become issues |
| `docs/standards/new-project.md` | Requirements checklist for a new project; datasheet facts cited with page and quote |

## Development Workflow

The repo's own skills are `/new-project`, which sets up a new project, and `/datasheet-to-part-skill`, which
reads a part's datasheet into the project before driver work. They live in `.agents/skills/`, and Claude Code
reads them through `.claude/skills/`. The other skills come from Matt Pocock's skills plugin
([mattpocock/skills](https://github.com/mattpocock/skills)):

| Skill | Purpose |
|---|---|
| `/new-project` | Set up a copy of the template as a new project, from the host check to the first PR checks |
| `/datasheet-to-part-skill` | Turn a part's datasheet into a part skill, every fact cited and checked against the PDF |
| `/wayfinder` | Chart a new project's requirements as a map of decision tickets |
| `/to-spec` | Write the spec from the map's decisions |
| `/to-tickets` | Cut a spec into build tickets with their blocking edges |
| `/implement-spec` | Build a spec's tickets on one branch, each test-first, then review it |
| `/grill-with-docs` | Question a change until the plan holds; record new terms and decisions |
| `/triage` | Check an issue, reproduce a bug, and write the agent brief |
| `/implement` | Build one issue test-first, then review it |
| `/tdd` | Write a failing test first, then the code that passes it |
| `/diagnosing-bugs` | Diagnosis loop for a hard bug or a performance regression |
| `/mattpocock-skills:code-review` | Review a branch against `docs/standards/` and the issue it came from |

[docs/agent-usage-guide.md](docs/agent-usage-guide.md) puts them in order for a new project, a change, a bug
and a review. Adding a module and choosing a test tier are recipes in `docs/standards/architecture-patterns.md`
and `docs/standards/testing-strategy.md`, which any agent follows when asked.

## Using with Claude Code

Claude Code runs on your computer, not in the dev container: install it there if you want it
([setup](https://code.claude.com/docs/en/setup)). ESP-IDF commands such as `idf.py` exist only in the dev
container. The format hook for agents and the commit hook use the clang-format, ruff, shellcheck and gitleaks
of the machine they run on. Where one is missing, the format hook does nothing and the commit hook skips that
check with a warning; CI still runs every check.

1. Open the repository root in a terminal
2. Install Matt Pocock's skills, once per clone:
    ```bash
    claude plugin install mattpocock-skills@claude-plugins-official --scope project
    ```
3. Run `claude` to enter Claude Code
4. Set up a new project with `/new-project`, then follow the flows in
   [docs/agent-usage-guide.md](docs/agent-usage-guide.md)

`.claude/settings.json` enables the plugin for everyone who trusts the folder, but enabling does not install
it, and the plugin loads only once it is installed. Claude Code's install prompt for a project's plugins may
not appear ([anthropics/claude-code#32606](https://github.com/anthropics/claude-code/issues/32606)), so run the
command in step 2. On a computer where no interactive Claude Code session has run yet, the official
marketplace is not registered: run `claude plugin marketplace add anthropics/claude-plugins-official` first.
A session that is already open loads the plugin with `/reload-plugins`
([plugin docs](https://code.claude.com/docs/en/plugins/loading#enabled-in-project-settings-but-not-installed)).

Codex: install the skills as their
[upstream instructions](https://github.com/mattpocock/skills#installation-30-second-setup) say. Untested with
this template (#68).

# Testing

```bash
# Host unit tests (no hardware required)
./scripts/run_all_tests.sh --host

# All tests (requires ESP32-S3 hardware)
./scripts/run_all_tests.sh --all
```

See [tests/README.md](tests/README.md) for full testing documentation.
