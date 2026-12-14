# Generate Tests

Generate or update host unit tests and E2E tests for specified components.

## Steps

1. Read `docs/standards/testing-strategy.md`
2. Read `docs/standards/coding-standards.md`

Ask the user:
1. Which components need tests?
2. New tests or update existing?
3. Important test cases (happy path, errors, timeouts, edge cases)?
4. Does the project have E2E tests? External interface type? (serial, HTTP, BLE, UART)

## Host Tests

For each component, generate `tests/host/<snake>_tests.cpp`:
- Hand-written mock for each `*If` dependency
- Happy path + failure/timeout test cases
- Use `X86Queue` for queue deps, `StdThreadRunner` for task runner deps
- Register it in `tests/host/CMakeLists.txt` with one call: `add_host_test(<snake> SRCS ...)`
- Never fake ESP-IDF on the host: mock the module's interfaces; a wrapper that calls ESP-IDF gets an
  on-target test

## E2E Tests (if applicable)

Add the tests to a suite, `tests/e2e/suites/<suite>/test_<feature>.py` (a new suite: copy
`tests/e2e/suites/smoke/`, including its `sdkconfig.suite`). See `docs/standards/testing-strategy.md`, Tier 3.
- Serial log verification: `expect_in_order(dut, markers, timeout=N)` from `e2e_helpers`, or
  `dut.expect(pattern, timeout=N)`
- `pytestmark = pytest.mark.qemu` only when the suite needs no radio, sensor or other real peripheral
- An extra firmware image only for what cannot change at runtime: `sdkconfig.<image>` in the suite, picked
  with `@pytest.mark.image("<image>")`
- Protocol fixtures (HTTP/BLE/UART) added to `tests/e2e/conftest.py` or the suite's own `conftest.py`
- Run with `./tests/e2e/run_e2e.sh <suite>` (`--qemu` for QEMU)
