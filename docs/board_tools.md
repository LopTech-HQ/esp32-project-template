# Board Tools

`scripts/dev/board.py` runs the everyday ESP-IDF debug steps with the right tool and flags, so nobody has to look
them up again. Run it from the repository root. Each command finds the board and reads the build on its own.

| Command | What it does | When to use it |
|---|---|---|
| `./scripts/dev/board.py info` | Reads the chip type, the flash size and the in-package PSRAM with esptool, and compares them with the build's `sdkconfig`. Exits 1 on any mismatch. | Before flashing a board for the first time, or when a build does not boot on it. A script or skill calls it to stop before flashing the wrong build. |
| `./scripts/dev/board.py coredump` | Reads the core dump from the board's `coredump` partition and prints the crashed task's registers and call stack, decoded against the build's ELF. | After a crash, once the board has rebooted or halted. |
| `./scripts/dev/board.py coredump --file <file>` | The same from a file: a QEMU flash image, a saved copy of the partition, or an ELF core file. | Crashes in QEMU, or a dump someone sent you. |
| `./scripts/dev/board.py monitor` | `idf.py monitor`, with backtraces decoded against the build's ELF. Every session is also saved to `<build dir>/monitor/<time>.log`. Ctrl+] quits. | Watching the app run. The saved log goes to `scripts/dev/decode_backtrace.py` or into a bug report. |
| `./scripts/dev/board.py erase` | Erases the whole flash, after showing the port and the chip and asking y/N. `--yes` does not ask. | Starting clean: NVS, the core dump and every app partition go. |

## Options

- `--port <port>`: the serial port, or a pyserial URL. Without it: `$ESPPORT`, else the only ESP board
  connected. With several boards it asks in a terminal and fails otherwise. This is the on-target test
  runner's rule (`tests/esp32/serial_runner.py`).
- `--build-dir <folder>`: the build to compare with and decode against. Default `build/`. Others are
  `build_dev/`, `build_release/`, `build_test/`, `build_e2e/<board>/<suite>/<image>/` and so on
  (`docs/standards/build-system.md`, "Build folders"). The folder must hold a built ELF, or the command stops
  and says so. `erase` needs no build.
- `--bridge`: serve the port to the container over RFC 2217, as on macOS and Windows, on Linux too. It tests
  the macOS route on a Linux machine, and there it needs esptool for the Python that runs `board.py`.
  Everyday use on Linux needs neither: the port is passed into the container.

## Where it runs

- **With `idf.py` on PATH** (inside the dev container, or on a host with ESP-IDF's `export.sh` sourced), the
  tools run right there.
- **Otherwise in the dev image**, the dev container's image, so the tools are the same ESP-IDF, esptool and
  Python packages as in the dev container. `scripts/dev/dev_image.py` finds the image published for this
  checkout, and `board.py` pulls it the first time (about 13 GB). It never builds the image. When none is
  published for this checkout, it stops and says what to do: run the tools inside the dev container, or
  publish the image (`CONTRIBUTING.md`, "Dev Image").

In the dev image the project is mounted where the dev container mounts it, so build folders made in the dev
container work as they are. On Linux the container runs as your user, so the monitor logs are yours.

### Host setup

| Host | Needs | How the board reaches the container |
|---|---|---|
| Linux | Docker, Python 3, pyserial (with `--port` it is not needed) | The port is passed in (`docker run --device`). |
| macOS | Docker Desktop, Python 3, esptool | RFC 2217 bridge |
| Windows | Docker Desktop, Python 3, esptool, the USB serial driver of the board (CP210x, CH34x) | RFC 2217 bridge |

The README's "Host Tools" section says how to install each of them on your system.

Tested on a Linux host, in the dev image and with `--bridge` on Linux. Not tested on macOS or Windows. The
dev image is x86-64 only, so on an Apple Silicon Mac it runs under Docker Desktop's emulation, more slowly.

### The RFC 2217 bridge

Docker on macOS and Windows cannot pass a USB serial port into a container. There, and on Linux with
`--bridge`, `board.py` starts esptool's RFC 2217 server (`esp_rfc2217_server`) for the port on the host and
points the tools in the container at it. It stops the server when the command ends.

esptool's server listens on every network interface and has no option to change that, so anyone on the
network could reach the board while it runs. `board.py` makes it listen on 127.0.0.1 only. On Linux the
container reaches it through the host's network; Docker Desktop reaches the host's 127.0.0.1 at
`host.docker.internal`.

## Locked release units

A unit that booted a release image is in secure download mode: esptool can still write the flash and read
`get_security_info`, but no longer read the flash or erase it (`docs/security_hardening.md`). `info`,
`coredump` and `erase` detect this and stop with a plain message ("Locked release unit: ...") instead of an
esptool error. A locked unit's core dump comes out through the app.

## Exit codes

0 on success. 1 on a mismatch, a locked unit, an empty core dump partition, an answer other than y, or a
failed tool. 2 on a usage or setup error: no board, no build, no Docker, no published image.
