# Testing Strategy

All projects follow a 3-tier testing strategy. Agents generating code MUST generate corresponding tests for
every new component. This document describes each tier, when to use it, and the implementation patterns.

---

## The 3-Tier Model

```
Tier 1: Host Tests       Fast, no hardware, no ESP-IDF — run on every commit
Tier 2: On-Target Tests  Require ESP32 hardware — run before releases
Tier 3: E2E Tests        Require full hardware setup — run before releases
```

Each tier increases confidence but also cost (time, hardware). The goal is to:
- Catch logic bugs cheaply in Tier 1
- Catch hardware-integration bugs in Tier 2
- Catch system-level behaviour bugs in Tier 3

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

In `tests/host/CMakeLists.txt`, add a new executable:

```cmake
add_executable(my_component_tests
    my_component_tests.cpp
    ${PROJECT_ROOT}/components/app_core/my_component/my_component.cpp
    utils/src/logger_mock.cpp)

target_include_directories(my_component_tests PRIVATE
    ${PROJECT_ROOT}/components/app_core
    utils/include
    ${UNITY_DIR})

target_link_libraries(my_component_tests unity_lib)
add_test(NAME my_component_tests COMMAND my_component_tests)
```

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
./scripts/decode_backtrace.py tests/esp32/build/on_target_tests.elf tests/esp32/build/on_target_tests.log
./scripts/decode_backtrace.py build/Project.elf < saved_monitor.log
```

---

## Tier 3: E2E / Integration Tests

**Location**: `tests/e2e/`
**Framework**: pytest + pytest-embedded
**Hardware required**: Full hardware setup with the device flashed

E2E tests exercise the firmware through its **real external interfaces** — whatever those are for the
specific project. The verification strategy is not fixed:

| Project type | E2E verification approach |
|---|---|
| HTTP REST API device | Send HTTP requests, parse JSON responses |
| BLE device | Use `bleak` library to connect, send commands, read characteristics |
| UART command device | Send/receive over serial (`dut.write_line()`, `dut.expect()`) |
| Autonomous device | Parse serial log output (`dut.expect(pattern)`) |
| GPIO-triggered device | Monitor GPIO states, trigger inputs |

The base `conftest.py` provides the device-under-test via pytest-embedded serial. Each project adds its own
protocol-specific fixtures on top.

### Base conftest.py Pattern

```python
# tests/e2e/conftest.py
import pytest

@pytest.fixture(scope="session")
def build_firmware(request):
    """Build firmware before running E2E tests."""
    import subprocess
    subprocess.run(["idf.py", "build"], check=True)

@pytest.fixture
def dut(request):
    """Device under test via pytest-embedded serial connection."""
    # pytest-embedded provides the `dut` fixture automatically when configured
    # in pytest.ini. This fixture exists to document the dependency.
    return request.getfixturevalue("dut")
```

### E2E Test Pattern

```python
# test_my_feature.py
import pytest

@pytest.mark.esp32s3
def test_boot_message(dut):
    """Verify device logs expected boot message."""
    dut.expect("Application running", timeout=10)

@pytest.mark.esp32s3
def test_sensor_reading(dut):
    """Verify device logs sensor readings periodically."""
    dut.expect(r"Temperature: \d+\.\d+ C", timeout=30)

@pytest.mark.esp32s3
def test_uart_command_response(dut):
    """Verify device responds to UART command."""
    dut.write_line("GET_STATUS")
    dut.expect("STATUS:OK", timeout=5)
```

### Adding Project-Specific Fixtures

If your project has HTTP, BLE, or another protocol, add fixture files alongside `conftest.py`:

```python
# fixtures/http_client.py — for HTTP REST API projects
import pytest, requests

@pytest.fixture
def http_client(esp32_ip):
    return requests.Session()
```

### Running E2E Tests

```bash
cd tests/e2e && pytest --target esp32s3 -m esp32s3
```

---

## Running All Tests

```bash
./scripts/run_all_tests.sh --all     # Host + on-target + E2E
./scripts/run_all_tests.sh --host    # Host only (no hardware needed)
./scripts/run_all_tests.sh --esp32   # On-target only
./scripts/run_all_tests.sh --e2e     # E2E only
```
