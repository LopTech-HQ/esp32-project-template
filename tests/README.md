# Tests

This project uses a 3-tier testing strategy. See `docs/standards/testing-strategy.md` for full details.

## Tier 1: Host Unit Tests (`tests/host/`)

Run on any x86 Linux machine. No ESP32 hardware or ESP-IDF toolchain needed (only `IDF_PATH` for Unity
headers).

```bash
./tests/host/run_tests.sh
```

## Tier 2: On-Target Tests (`tests/esp32/`)

On-target tests run inside the on-target test app (`tests/esp32/`), on an ESP32-S3 connected via USB. Needs
an ESP-IDF environment (`export.sh` sourced, or the dev container).

```bash
./tests/esp32/run_tests.sh                       # build, flash, reset, run, report
./tests/esp32/run_tests.sh --port /dev/ttyACM0   # pick the board (ESPPORT works too)
./tests/esp32/run_tests.sh --build-only          # build only, no board needed
ON_TARGET_TEST_TIMEOUT=300 ./tests/esp32/run_tests.sh   # seconds to the Unity summary (default 120)
```

Without `--port` or `ESPPORT`, the runner uses the only ESP device connected. With several, it asks in a
terminal and fails elsewhere. On a panic it prints the decoded backtrace. Decode any saved serial log with
`./scripts/dev/decode_backtrace.py <elf> <log>`.

## Tier 3: E2E Tests (`tests/e2e/`)

Suites in `tests/e2e/suites/`, each with its own firmware images. `run_e2e.sh` builds them and runs the tests
on a board, or in the dev container's QEMU for suites marked `qemu`. Needs an ESP-IDF environment.

```bash
./tests/e2e/run_e2e.sh smoke              # build, flash and run on the board
./tests/e2e/run_e2e.sh all --qemu         # every suite in QEMU; board-only suites are skipped
```

## Run All

```bash
./scripts/run_all_tests.sh --all      # All tiers
./scripts/run_all_tests.sh --host     # Host only (CI-safe, no hardware)
./scripts/run_all_tests.sh --esp32    # On-target only
./scripts/run_all_tests.sh --e2e      # E2E suites on a board
```
