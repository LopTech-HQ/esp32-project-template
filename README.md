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

`/scaffold-project` runs the same script as its first step when it is still there. The script needs a clean
git tree, fails if any example name is left behind, and removes itself, this section included.

<!-- TEMPLATE-EXAMPLE-END strip -->

# Development Environment Setup

**Note**: We recommend using a Linux host for development. One key reason is that attaching BLE devices to the
Docker container is fully supported in Linux, but it is not possible in Windows when using WSL. This is needed
for testing BLE provisioning with Python script.

## Common Setup

1. **Install Docker**:

    - **Linux**: Follow the
      [official Docker installation guide for Linux](https://docs.docker.com/engine/install/).
    - **Windows**: Install Docker for Windows Desktop from
      [Docker's guide](https://docs.docker.com/desktop/setup/install/windows-install/).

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

This section explains how to flash your binary application into the board. The process differs slightly
depending on whether you're using a Linux host or Windows with WSL.

### 1. Install Drivers for Serial Communication

#### **Windows only**:

-   [Download CP210X driver](https://www.silabs.com/documents/public/software/CP210x_Windows_Drivers.zip) and
    install it.
-   After installation, connect your USB to serial cable and note the new `COM<X>` port in `Device Manager`.

### 2. Set Up Telnet for Serial Port Access

#### **Windows only**:

Since we are developing in remote container we need to tunnel serial port access towards real physical Windows
ports e.g. COM6. Here we will use the TELNET protocol to access the device communication port to flash and
monitor:

-   Download the latest version of `esp-tools` from [here](https://github.com/espressif/esptool/releases).
-   Extract the release and navigate to the extracted directory.
-   In `PowerShell`, run:
    ```bash
    .\esp_rfc2217_server.exe -v -p 4000 COM<X>
    ```

#### **Linux**:

-   Typically, your device will be recognized as `/dev/ttyACM0` or `/dev/ttyUSB0`.
-   If other USB devices are connected, these device names might be assigned different numbers (e.g.,
    `/dev/ttyACM1`). Ensure you're using the correct device for flashing.

### 3. Flash Your Project

-   In VS Code, click on the flash button or select `"ESP-IDF: Flash your project"`.
-   Ensure you've selected the correct serial port:
    -   **Linux**: Use `/dev/ttyACM0`, `/dev/ttyUSB0`, or the appropriate device name.
    -   **Windows**: Use the `rfc2217://host.docker.internal:4000?ign_set_control` port to flash over RFC
        server.

For more detailed information, check out the
[official espressif documentation on remote ports](https://docs.espressif.com/projects/esptool/en/latest/esp8266/esptool/remote-serial-ports.html)
and [this useful blog post](https://www.hackster.io/leoribg/esp-idf-in-docker-dev-container-e8510f).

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

This template includes **Claude Code** agent configurations to support structured, standard-compliant ESP-IDF
project development.

## How It Works

Agents use the skill documents in `docs/skills/` as their knowledge base:

| Document | Covers |
|---|---|
| `docs/skills/architecture-patterns.md` | Interface/implementation separation, DI, composition root |
| `docs/skills/coding-standards.md` | Naming, file organization, C++17, git conventions |
| `docs/skills/testing-strategy.md` | 3-tier testing: host, on-target, E2E |
| `docs/skills/build-system.md` | ESP-IDF CMake, managed components, sdkconfig |
| `docs/skills/security-and-release.md` | Secure boot, flash encryption, release process |
| `docs/skills/change-management.md` | Minimal-change principle, impact analysis, requirements update |

## Development Workflow

Phases 1 to 6 build a new project; 7 and 8 handle change requests in an existing one.

| Phase | Claude Command | Purpose |
|---|---|---|
| 1 | `/decompose-requirements` | Requirements decomposition |
| 2 | `/design-architecture` | Architecture design |
| 3 | `/scaffold-project` | Full project scaffold |
| 4 | `/generate-component` | Add a component |
| 5 | `/generate-tests` | Generate tests |
| 6 | `/setup-ci` | Finalise CI |
| 7 | `/analyze-change-request` | Impact report and requirements delta, confirmed before any change |
| 8 | `/add-feature` | Implement the approved change with the smallest footprint |

## Using with Claude Code

Claude Code runs on your computer, not in the dev container: install it there if you want it
([setup](https://code.claude.com/docs/en/setup)). ESP-IDF commands such as `idf.py` exist only in the dev
container. The format hook for agents and the commit hook use the clang-format, ruff and shellcheck of the
machine they run on. Where one is missing, the format hook does nothing and the commit hook skips that check
with a warning; CI still runs every check.

1. Open the repository root in a terminal
2. Run `claude` to enter Claude Code
3. Use `/decompose-requirements` to start Phase 1
4. Confirm requirements before proceeding to each next phase

See [docs/agent-usage-guide.md](docs/agent-usage-guide.md) for a detailed walkthrough with examples.

# Testing

```bash
# Host unit tests (no hardware required)
./scripts/run_all_tests.sh --host

# All tests (requires ESP32-S3 hardware)
./scripts/run_all_tests.sh --all
```

See [tests/README.md](tests/README.md) for full testing documentation.
