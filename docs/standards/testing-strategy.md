# Testing Strategy

All projects follow a 3-tier testing strategy. Agents generating code MUST generate corresponding tests for
every new component. This document describes each tier, when to use it, and the implementation patterns.

---

## The 3-Tier Model

```
Tier 1: Host Tests       Fast, no hardware, no ESP-IDF — run on every commit
Tier 2: On-Target Tests  Require ESP32 hardware — run before releases
Tier 3: E2E Tests        Board, or QEMU for some suites — run before releases
```

Each tier increases confidence but also cost (time, hardware). The goal is to:
- Catch logic bugs cheaply in Tier 1
- Catch hardware-integration bugs in Tier 2
- Catch system-level behaviour bugs in Tier 3

---

## Choosing a Test Tier

Test each behaviour in the cheapest tier that can see it:

| The code | Test | Where |
|---|---|---|
| Business logic: decisions, state, parsing, sequencing, behind `*If` interfaces | Host test, a hand-written mock for each interface it depends on | `tests/host/<module>_tests.cpp` |
| A wrapper: a class whose `.cpp` calls ESP-IDF (a driver, NVS, a timer, FreeRTOS) | On-target test | `tests/esp32/main/<module>_tests.cpp` |
| What only the whole firmware shows: boot, logs, commands over serial, HTTP or BLE | E2E test, in QEMU when the suite needs no real peripheral | `tests/e2e/suites/<suite>/` |
| Recovery from a failure no outside input can cause | Fault injection, in an e2e suite image | `tests/fault_injection/` |

- Every new module gets host tests: at least a happy path and an error or timeout case. A queue dependency
  gets an `X86Queue`, a task runner a `StdThreadRunner` (`tests/host/utils/`).
- An e2e test adds to a suite, or starts one by copying `tests/e2e/suites/smoke/` with its
  `sdkconfig.suite`. It gets an extra image only for what cannot change at runtime ("Suites and images").
- With the TDD skill, a seam here is an `*If` interface: the test drives the module through it, with mocks
  for the interfaces behind it. A wrapper is tested on target.

---

## A New Test Fails First

Run every new test before the code that makes it pass, and read the failure. It must fail because the
behaviour is missing: an assertion that says what was expected and what came back. A failure from a compile
error, a typo or a mock set up wrong is the wrong reason, and the test has shown nothing yet. A run in which
the new test does not appear is no failure at all: it is not registered ("Adding a New Test Target"). For a
bug fix, the test fails because of the bug, then passes with the fix. Reason: a test that has never
failed has not shown it can fail, so it may check nothing at all.

---

## Tier 1: Host Unit Tests

**Location**: `tests/host/`
**Framework**: Unity (C unit test framework bundled with ESP-IDF)
**Language**: C++17
**Hardware required**: None
**No ESP-IDF dependency**: All business-logic components must be compilable without ESP-IDF

### How They Work

Because business-logic components depend only on abstract interfaces (see `architecture-patterns.md`), they
can be tested by replacing all interface dependencies with hand-written mock classes.

Platform-specific replacements in `tests/host/utils/`:
- `x86_queue.hpp` — `QueueIf<T>` backed by `std::queue` + `std::mutex`
- `std_thread_runner.hpp` — `TaskRunner` backed by `std::thread`
- `logger_mock.cpp` — `logger::*` free functions using `printf`

### No ESP-IDF on the Host

Host tests never fake ESP-IDF: there are no shims or stand-in ESP-IDF headers. ESP-IDF calls live only in
wrappers, the concrete classes whose `.cpp` calls the SDK, behind an interface. Business logic gets host tests
with a mock of that interface; the wrapper itself gets an on-target test (Tier 2), because only the real SDK
proves it works.

Time works the same way. Code with a timeout depends on a clock or timer interface; the wrapper reads
`esp_timer`, and the host test injects a fake that the test moves forward by hand, so no test sleeps.
Configuration also comes in through constructors, set in `main.cpp`, so business logic never reads
`sdkconfig.h`.

### Mock Pattern

```cpp
// Hand-written mock — no mocking framework needed
class MockFoo : public FooIf
{
public:
    bool doThingCalled = false;
    int  returnValue   = 0;

    void doThing() override { doThingCalled = true; }
    int  getValue() const override { return returnValue; }
};
```

Mocks:
- Use boolean flags (`wasCalled`, `initCalled`) to verify method was called
- Use captured fields to verify arguments
- Return configurable values for methods that return data
- Pre-populate queues to simulate upstream component responses

### Test File Pattern

```cpp
// my_component_tests.cpp
#include "unity.h"
#include "my_component/my_component.hpp"
#include "x86_queue.hpp"

// Mock dependencies
class MockDep : public DepIf
{
public:
    bool called = false;
    void doThing() override { called = true; }
};

void test_my_component_calls_dep(void)
{
    // Arrange
    auto mockDep = std::make_shared<MockDep>();
    MyComponent component(mockDep);

    // Act
    component.process();

    // Assert
    TEST_ASSERT_TRUE(mockDep->called);
}

void test_my_component_handles_timeout(void)
{
    // Arrange: empty queue simulates timeout
    auto queue = std::make_shared<X86Queue<MyResponse>>(5);
    auto mockDep = std::make_shared<MockDep>();
    MyComponent component(mockDep, queue);

    // Act
    auto result = component.processWithResponse();

    // Assert
    TEST_ASSERT_EQUAL(ResultCode::Timeout, result.code);
}

extern "C" void app_main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_my_component_calls_dep);
    RUN_TEST(test_my_component_handles_timeout);
    UNITY_END();
}
```

### Adding a New Test Target

One helper call in `tests/host/CMakeLists.txt` per `tests/host/<name>_tests.cpp`
(`tests/host/cmake/host_tests.cmake`):

```cmake
add_host_test(my_component SRCS ${APP_CORE_DIR}/my_component/my_component.cpp)
```

It links Unity, the shared test utilities and the logger mock, and registers the test with CTest as
`<name>_tests`. A `*_tests.cpp` file with no helper call fails the host test run: a test that is not
registered passes by not existing.

A test function must be in its file's `RUN_TEST` list too, or it never runs. Then check the count, because
`run_tests.sh` shows only part of it. For a new test file, the configure line `Host tests registered: N` and
CTest's `out of N` rise by one. For a new test case in an existing file, run the file's binary
(`tests/host/build/<name>_tests`, or `ctest -V` run from the same folder): Unity's `N Tests` line rises by one.
`ctest --output-on-failure`, as `run_tests.sh` runs it, prints Unity's summary only when a test fails. A count
that did not move means the new test did not run.

### Running Host Tests

```bash
./tests/host/run_tests.sh
```

---

## Tier 2: On-Target Tests

**Location**: `tests/esp32/`
**Framework**: Unity, with ESP-IDF's `TEST_CASE` registration
**Hardware required**: ESP32-S3 connected via USB (none for `--build-only`)

An on-target test checks one component against real ESP-IDF and real hardware, for behaviour that cannot be
replicated on host:
- Real FreeRTOS scheduling and timing
- Real SPI/I2C/UART peripheral behaviour
- NVS, OTA, partition API behaviour
- PSRAM allocations

All on-target tests run inside the on-target test app: a separate ESP-IDF app in `tests/esp32/` that runs
every registered test once, in one boot, and prints one Unity summary over serial.

- It builds the production code through the shared `app_core` component (ADR 0001), never a copy of it.
- Its configuration chain is the production `sdkconfig.defaults`, then the board file
  (`boards/<board>.defaults`, `-D BOARD=<name>` or the default board), then the test overlay
  `tests/esp32/sdkconfig.test`, always last. It refuses `-D PROJECT_RELEASE_BUILD=ON` and a hand-made
  `SDKCONFIG_DEFAULTS`, so `sdkconfig.release` never reaches it. Its sdkconfig lives in its build folder and
  gets the same drift check as the firmware (`build-system.md`, "Checking the sdkconfig").
- It is not the test build of the firmware: `idf.py -B build_test -D TEST=ON build` builds the production
  firmware with its test hooks on, for e2e tests (`build-system.md`, "Test hooks").
- It has its own partition table, `partitions_test.csv` (NVS, PHY data, one factory app), with automatic
  offsets. Add a partition only when an on-target test needs one.
- It is a minimal build: only `main`, `app_core`, `unity`, what they require and ESP-IDF's common
  components. Every ESP-IDF component that `app_core` uses must be in its `REQUIRES` or `PRIV_REQUIRES`
  (see `build-system.md`). Platform components the production defaults configure (PSRAM, core dump, the
  console) are required by the test app's `main`, or the minimal build would drop their settings.

### Test File Pattern

One file per module: `tests/esp32/main/<module>_tests.cpp`. Every `.cpp` in that folder is built and
`TEST_CASE` registers each test, so a new test needs no list and no CMake change.

```cpp
// tests/esp32/main/settings_store_tests.cpp
#include "unity.h"

#include "settings_store/settings_store.hpp"

TEST_CASE("settings store reads back what it wrote", "[settings_store]")
{
    SettingsStore store("test");

    TEST_ASSERT_TRUE(store.write("key", 42));
    TEST_ASSERT_EQUAL(42, store.read("key"));
}
```

`tests/esp32/main/logger_tests.cpp` is a working example.

### Running On-Target Tests

Needs an ESP-IDF environment (`export.sh` sourced, or the dev container).

```bash
./tests/esp32/run_tests.sh                       # build, flash, reset, run, report
./tests/esp32/run_tests.sh --port /dev/ttyACM0   # pick the board
./tests/esp32/run_tests.sh --build-only          # build only, no board (CI)
```

The runner builds the on-target test app, flashes it, resets the board and reads the serial output. It
exits 0 only when the Unity summary reports at least one test and zero failures, and it names each failing
test. It fails at once on a panic or an unexpected second boot, and fails when no summary arrives in time.
The serial log is saved to `tests/esp32/build/on_target_tests.log`.

- **Port**: `--port`, else `ESPPORT`, else the only ESP device connected. With several connected, the
  runner asks when it runs in a terminal and fails listing them otherwise. With none, it fails.
- **Timeout**: `ON_TARGET_TEST_TIMEOUT` sets the seconds from reset to the Unity summary (default 120).

### Decoding a Backtrace

On a panic the runner prints the backtrace decoded to function names and `file:line`. The decoder works on
any saved serial log too, and picks the Xtensa or RISC-V `addr2line` from the ELF:

```bash
./scripts/dev/decode_backtrace.py tests/esp32/build/on_target_tests.elf tests/esp32/build/on_target_tests.log
./scripts/dev/decode_backtrace.py build/Project.elf < saved_monitor.log
```

---

## Tier 3: E2E Tests

**Location**: `tests/e2e/`
**Framework**: pytest + pytest-embedded (the version ESP-IDF pins, with its QEMU backend)
**Hardware required**: a board, or none in the dev container's QEMU for suites marked `qemu`

E2E tests exercise the production firmware through its **real external interfaces**: serial output, and
whatever else the project has (HTTP, BLE, UART commands). They run the firmware with its test hooks on (the
root `sdkconfig.test`, see `build-system.md`, "Test hooks").

| Project type | E2E verification approach |
|---|---|
| HTTP REST API device | Send HTTP requests, parse JSON responses |
| BLE device | Use `bleak` library to connect, send commands, read characteristics |
| UART command device | Send/receive over serial (`dut.write_line()`, `dut.expect()`) |
| Autonomous device | Parse serial log output (`expect_in_order`, `dut.expect()`) |
| GPIO-triggered device | Monitor GPIO states, trigger inputs |

### Suites and images

Each suite is a folder in `tests/e2e/suites/`:

```
tests/e2e/suites/smoke/
    test_smoke.py       # the tests
    sdkconfig.suite     # overlay for every image of the suite (required, may set nothing)
    sdkconfig.crash     # optional: one extra image, "crash"
```

- The **default image** is built from `sdkconfig.defaults`, the board file, `sdkconfig.test` and
  `sdkconfig.suite`. Each `sdkconfig.<image>` adds one more image on top (`-D SUITE_IMAGE=<image>`).
- Prefer one image and switch behaviour at runtime through test commands (`CONFIG_TEST_HOOK_TEST_COMMANDS`).
  Add an image only for what cannot change at runtime: a compile-time fault, OTA's second version, a crash at
  boot.
- Images build in `build_e2e/<board>/<suite>/<image>/`, from their overlay chain every time.
- A test picks its image with `@pytest.mark.image("<image>")`; without it, the default image. That image is
  flashed (or booted in QEMU) for the test. `image_path("<image>")` gives another image's app binary without
  flashing it, for example to serve it as an OTA update.
- `smoke` boots to App and checks that a crash at boot leaves a core dump. Copy it to start a suite.
<!-- TEMPLATE-EXAMPLE-BEGIN faults -->
- The template's example suites: `fault_injection` forces failures and checks the recovery (see "Fault
  injection"), and `psram` is board only. A new project removes them with
  `scripts/setup/strip_template_examples.py`.
<!-- TEMPLATE-EXAMPLE-END faults -->

### Board or QEMU

- A suite runs in QEMU only when its test modules carry `pytestmark = pytest.mark.qemu`. Without it, QEMU
  skips the suite and says why. Mark a suite `qemu` only when it needs no radio, sensor or other real
  peripheral: boot, crash and core dump, OTA rollback, NVS.
- QEMU is the board `boards/esp32s3-qemu.defaults`: the default chip and flash, PSRAM off (QEMU 9.2.2 does not
  boot octal PSRAM).
- The template's `main.cpp` boots in QEMU as it is. A product whose `main.cpp` starts Wi-Fi or sensors at
  boot needs fakes behind the same interfaces before its firmware boots in QEMU: add a QEMU board file, a
  `CONFIG_` option it sets, and wire the fakes in `main.cpp` under that option. Add them only when a QEMU
  suite is worth it.

### Helpers and guards

`tests/e2e/e2e_helpers.py` and `tests/e2e/conftest.py`:

- `expect_in_order(dut, markers, timeout)` waits for each marker (exact text or a compiled regex) in turn,
  each wait with its own deadline. Out of order or missing, the test fails with the expected order, the order
  seen in the log and the missing markers.
- A panic (Guru Meditation, `abort()`, failed assert, stack overflow, heap corruption) fails a test unless it
  is marked `expect_crash`. The decoded core dump is saved as `coredump.txt` in the test's log folder.
- `read_coredump(dut)` reads the core dump from flash (on a board through the test's own serial connection,
  since the test holds the port; in QEMU from its flash image), decodes it against the ELF and returns the
  text.
- Device tests are off unless `E2E_TARGET` is `board` or `qemu`; plain `pytest` skips them and says why.
- A device run where zero tests passed fails, also when every test was skipped or deselected.
- Each test's serial log is saved in `build_e2e/<board>/logs/`.

### E2E Test Pattern

```python
# tests/e2e/suites/my_suite/test_my_suite.py
import pytest

from e2e_helpers import expect_in_order, read_coredump

pytestmark = pytest.mark.qemu  # only if the suite needs no real peripheral


def test_boots(dut):
    expect_in_order(dut, ["main_task: Calling app_main()", "App: Application running."], timeout=15)


@pytest.mark.image("crash")
@pytest.mark.expect_crash
def test_crash_leaves_a_core_dump(dut):
    expect_in_order(dut, ["abort() was called", "Core dump has been saved to flash."], timeout=15)
    assert "testHookCrashAtBoot" in read_coredump(dut)
```

Project-specific fixtures (an HTTP client, a BLE client) go in `tests/e2e/conftest.py` or a suite's own
`conftest.py`.

### Running E2E Tests

Needs an ESP-IDF environment (`export.sh` sourced, or the dev container).

```bash
./tests/e2e/run_e2e.sh smoke                   # build, flash and run on the board
./tests/e2e/run_e2e.sh smoke --qemu            # in QEMU, no board
./tests/e2e/run_e2e.sh all --qemu              # every suite; board-only suites are skipped
./tests/e2e/run_e2e.sh smoke -- -k boots       # pass arguments to pytest
```

- **Port**: `--port`, else `ESPPORT`, else the only ESP board connected (the on-target runner's rule).
- `all` builds every suite and runs them in one pytest run. A suite whose build fails is reported and left
  out, and the run fails.
- Exit code 0 only when every build succeeded and pytest passed with at least one passed test.

---

## Fault injection

How a test forces a failure (a sensor read error, a full queue, a failed flash write) to check the firmware's
recovery, without putting test code into production modules or release images.

**Rules**

- Fault code lives only in the test-only component `tests/fault_injection/`, in the `fault_injection`
  namespace. Never in `app_core` or `main`.
- The component compiles to nothing unless `CONFIG_TEST_HOOK_FAULT_INJECTION` is on and the fault's own option
  (`tests/fault_injection/Kconfig`) is on. Each fault option is off by default, because the hook is on in
  every test build; a suite image turns one on (`sdkconfig.<image>`, see Tier 3).
- Name fault options `CONFIG_TEST_HOOK_FAULT_<what>`, so the release guards cover them, and pin them off in
  `sdkconfig.release`. `build_release.sh` also fails on any `fault_injection::` symbol in the ELF.
- Host tests need none of this: they inject mocks through the constructor interfaces.

**Pattern 1: link-time override** (replace a whole module of your own)

1. Declare a factory in `components/app_core/common/factories.hpp`, for example
   `std::shared_ptr<FooIf> makeFoo();`.
2. In `main.cpp`, define it weak and return the real module, and create the module through it:

```cpp
__attribute__((weak)) std::shared_ptr<FooIf> makeFoo()
{
    return std::make_shared<Foo>();
}
```

3. In `tests/fault_injection/`, define the same function for real, returning a faulty class in the
   `fault_injection` namespace. The component links `WHOLE_ARCHIVE`, so the linker takes the strong
   definition over the weak one.

Add a factory only for a module a device test must replace; every other module stays a plain
`std::make_shared` in `main.cpp`.

**Pattern 2: linker wrap** (fail one C function you do not own, such as an ESP-IDF call inside a wrapper)

1. In `tests/fault_injection/CMakeLists.txt`, when the fault's option is on, add
   `target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=<function>")`.
2. Define `extern "C" __wrap_<function>(...)`, with the function's own signature, to return the error. Every
   call to `<function>()` in the firmware now lands there; `__real_<function>()` still reaches the original.
3. Keep the work in a `fault_injection::` function, so the release check finds it.

**Which one**

| You want to fail | Use |
|---|---|
| A whole module of your own, with many methods or state | Link-time override |
| One call into ESP-IDF or another C library, keeping the real module around it | Linker wrap |
| C++ code inside your own module | Neither: split it behind an interface first |

<!-- TEMPLATE-EXAMPLE-BEGIN faults -->
**Example**: the `fault_injection` e2e suite. Its default image counts boots with `BootCounter`.
`boot_counter_fails` replaces the module (pattern 1, `tests/fault_injection/failing_boot_counter.cpp`) and
`nvs_set_fails` makes `nvs_set_u32()` fail (pattern 2, `tests/fault_injection/nvs_set_wrap.cpp`). In both, the
test checks that `App` warns and still reaches "Application running.". It runs in QEMU.
<!-- TEMPLATE-EXAMPLE-ELSE faults
**Example**: the template this project started from has a worked example of both patterns, with its e2e
suite: https://github.com/LopTech-HQ/esp32-project-template
TEMPLATE-EXAMPLE-END faults -->

---

## Working with a Board

- **A boot loop after flashing: check the chip first.** Run
  `./scripts/dev/board.py info --build-dir <the folder you flashed from>` before reading any log: it compares
  the board's chip, flash size and PSRAM with that build, and exits 1 on a mismatch (`docs/board_tools.md`).
  Reason: a build made for another flash size or PSRAM than the board has fails at boot, and the symptom is a
  reset loop that looks like a firmware bug.
- **One reader per serial port.** Before you open a port, check who holds it (`lsof <port>`). A second reader
  (an open monitor, a test run, a flash) takes bytes from the first or fails with a busy port, so a run's log
  comes back partial or a flash stops half way. Stop only a process you started, by its PID; never kill by
  name (`pkill python`). Reason: on a shared machine the process may be someone else's run, and killing it
  wrecks their result and can leave their board half written.
- **Every wait has a deadline.** A test, a script or a command that waits for the board, a log line or an
  answer gets a time limit: the `timeout` of `expect_in_order()` and `dut.expect()`,
  `ON_TARGET_TEST_TIMEOUT` for an on-target run, the shell's `timeout` for any other command that could
  block. Reason: a wait with no limit hangs the whole run, and a hang looks like a slow pass.

---

## Running All Tests

```bash
./scripts/run_all_tests.sh --all     # Host + on-target + E2E
./scripts/run_all_tests.sh --host    # Host only (no hardware needed)
./scripts/run_all_tests.sh --esp32   # On-target only
./scripts/run_all_tests.sh --e2e     # E2E suites on a board (tests/e2e/run_e2e.sh all)
```
