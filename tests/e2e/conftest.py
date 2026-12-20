"""E2E fixtures and guards on top of pytest-embedded.

tests/e2e/run_e2e.sh builds each suite's images and runs pytest with:
  E2E_TARGET       board | qemu. Unset: every device test is skipped, with the reason.
  E2E_BUILD_ROOT   build_e2e/<board>; a test's image is built in <E2E_BUILD_ROOT>/<suite>/<image>.

Markers (pytest.ini):
  qemu              module level: the suite also runs in QEMU. Without it the suite is skipped in QEMU.
  image("<name>")   flash this image of the suite for the test (default: the default image).
  expect_crash      the test expects a panic. Without it, a panic fails the test.

Guards: a device run where zero tests passed fails, and a panic fails a test not marked expect_crash.
See docs/standards/testing-strategy.md, Tier 3.
"""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_helpers import find_panic, read_coredump, read_log  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TARGETS = ("board", "qemu")
E2E_TARGET = os.environ.get("E2E_TARGET", "")
SKIP_UNSET = (
    "E2E device tests are off: set E2E_TARGET=board or E2E_TARGET=qemu, or run "
    "tests/e2e/run_e2e.sh <suite> [--qemu], which builds the firmware and sets it."
)
SKIP_QEMU = "board only: this suite has no qemu marker (QEMU has no radio, no sensors and no octal PSRAM)"

_passed_tests = 0


def pytest_configure(config):
    if E2E_TARGET and E2E_TARGET not in TARGETS:
        raise pytest.UsageError(f"E2E_TARGET={E2E_TARGET}: use one of {', '.join(TARGETS)}.")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if not E2E_TARGET:
            item.add_marker(pytest.mark.skip(reason=SKIP_UNSET))
        elif E2E_TARGET == "qemu" and item.get_closest_marker("qemu") is None:
            item.add_marker(pytest.mark.skip(reason=SKIP_QEMU))


def _suite(node):
    return Path(node.path).parent.name


def _image(node):
    marker = node.get_closest_marker("image")
    return marker.args[0] if marker else "default"


def _build_root():
    root = os.environ.get("E2E_BUILD_ROOT")
    if not root:
        pytest.fail("E2E_BUILD_ROOT is not set: run the suites with tests/e2e/run_e2e.sh.")
    return Path(root)


# pytest-embedded fixtures, overridden: the app is the project at the root, built per suite and image.
@pytest.fixture
def app_path():
    return str(PROJECT_ROOT)


@pytest.fixture
def build_dir(request):
    path = _build_root() / _suite(request.node) / _image(request.node)
    if not (path / "project_description.json").is_file():
        pytest.fail(f"Image not built: {path}. Run tests/e2e/run_e2e.sh {_suite(request.node)}.")
    return str(path)


@pytest.fixture
def image_path(request):
    """Returns a function giving the app binary of another image of this suite, without flashing it."""

    def lookup(image):
        build = _build_root() / _suite(request.node) / image
        description = build / "project_description.json"
        if not description.is_file():
            pytest.fail(f"Image not built: {build}.")
        with open(description, encoding="utf-8") as handle:
            return str(build / json.load(handle)["app_bin"])

    return lookup


@pytest.hookimpl(wrapper=True)
def pytest_pyfunc_call(pyfuncitem):
    result = yield
    dut = pyfuncitem.funcargs.get("dut")
    if dut is not None and pyfuncitem.get_closest_marker("expect_crash") is None:
        panic = find_panic(read_log(dut))
        if panic:
            try:
                read_coredump(dut)
                saved = f" Decoded core dump: {os.path.join(dut.logdir, 'coredump.txt')}."
            except Exception as error:  # the panic is the failure; a missing dump must not hide it
                saved = f" No core dump read ({error})."
            pytest.fail(
                f"Firmware panic in a test not marked expect_crash: {panic}.{saved} Log: {dut.logfile}"
            )
    return result


def pytest_runtest_logreport(report):
    global _passed_tests
    if report.when == "call" and report.passed:
        _passed_tests += 1


def pytest_sessionfinish(session, exitstatus):
    if E2E_TARGET and _passed_tests == 0:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter:
            reporter.write_line(
                f"E2E: zero tests passed on {E2E_TARGET}. A device run must pass at least "
                "one test, so this run fails.",
                red=True,
            )
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
