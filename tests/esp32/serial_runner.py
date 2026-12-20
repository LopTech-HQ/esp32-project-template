#!/usr/bin/env python3
"""Serial side of the on-target test runner (called by run_tests.sh).

    serial_runner.py select-port
        Prints the serial port of the one ESP device connected. With several, asks when running in a
        terminal and fails listing them otherwise. With none, fails.

    serial_runner.py run --port <port> --log <file> [--timeout <seconds>] [--baud <rate>]
        Resets the board, echoes and saves its serial output, and reads the Unity summary.

Exit codes of `run`:
    0  every test passed
    1  a test failed, or no test passed (none ran, or every test was ignored)
    3  panic (run_tests.sh then decodes the backtrace)
    4  unexpected second boot
    5  no Unity summary before the timeout, or the serial port could not be opened or was lost

Needs pyserial, which ships with ESP-IDF's Python environment. The port may be any pyserial URL, for
example socket://localhost:5555 for an emulator; a socket port is read as is, without a reset.
"""

import argparse
import os
import re
import sys
import time

import serial
import serial.tools.list_ports

EXIT_PASS = 0
EXIT_TEST_FAILURE = 1
EXIT_PANIC = 3
EXIT_REBOOT = 4
EXIT_NO_SUMMARY = 5

# USB vendor IDs of the serial bridges found on ESP development boards.
ESP_USB_VENDORS = {
    0x303A: "Espressif USB",
    0x10C4: "Silicon Labs CP210x",
    0x1A86: "WCH CH34x",
    0x0403: "FTDI",
}

# The ROM prints a reset line on every boot; IDF's main task prints the second line once per boot.
ROM_BOOT_RE = re.compile(r"^rst:0x[0-9a-fA-F]+ ")
APP_START_RE = re.compile(r"main_task: Calling app_main\(\)")
# Lines that open a panic report. A bare "Backtrace:" is left out: the task watchdog prints one too
# without panicking.
PANIC_RE = re.compile(
    r"Guru Meditation Error|abort\(\) was called|\*\*\*ERROR\*\*\*|assert failed:"
    r"|Stack smashing protect failure"
)
PANIC_END_RE = re.compile(r"^Rebooting\.\.\.")
SUMMARY_RE = re.compile(r"^(\d+) Tests (\d+) Failures (\d+) Ignored")
# One Unity result line: "<file>:<line>:<test name>:PASS", or ":FAIL: <message>", or ":IGNORE".
RESULT_RE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+):(?P<name>.*):(?P<result>PASS|FAIL|IGNORE)(?::\s*(?P<message>.*))?$"
)

PANIC_GRACE_S = 3.0
SUMMARY_GRACE_S = 1.0
OPEN_WAIT_S = 5.0


class PortError(Exception):
    pass


# --- Port selection ---


def describe(port):
    vendor = ESP_USB_VENDORS.get(port.vid, "unknown")
    return f"{port.device} ({vendor}, {port.description})"


def select_port(ports, interactive, ask=input):
    """Return the device path to use, or raise PortError."""
    candidates = sorted((p for p in ports if p.vid in ESP_USB_VENDORS), key=lambda p: p.device)
    if not candidates:
        raise PortError("No ESP device found. Connect a board, or pass --port / set ESPPORT.")
    if len(candidates) == 1:
        return candidates[0].device
    listing = "\n".join(f"  {i}) {describe(p)}" for i, p in enumerate(candidates, start=1))
    if not interactive:
        raise PortError(f"Several ESP devices found; pass --port or set ESPPORT:\n{listing}")
    print(f"Several ESP devices found:\n{listing}", file=sys.stderr)
    while True:
        answer = ask(f"Port to use [1-{len(candidates)}]: ")
        if not answer:
            raise PortError("No port chosen.")
        answer = answer.strip()
        if answer.isdigit() and 1 <= int(answer) <= len(candidates):
            return candidates[int(answer) - 1].device


def cmd_select_port(_args):
    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    try:
        print(select_port(serial.tools.list_ports.comports(), interactive, ask=_ask_on_stderr))
    except PortError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def _ask_on_stderr(prompt):
    # stdout carries the chosen port back to run_tests.sh, so the prompt goes to stderr.
    print(prompt, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline()


# --- Test run ---


class RunState:
    """Reads the serial log line by line and decides when the run is over and how it ended."""

    def __init__(self):
        self.boots = 0
        self.in_boot = False
        self.failed_tests = []
        self.summary = None
        self.summary_at = None
        self.panic_at = None
        self.outcome = None

    def feed(self, line, now):
        if self.panic_at is not None:
            if PANIC_END_RE.search(line) or ROM_BOOT_RE.search(line):
                self.outcome = EXIT_PANIC
            return
        if PANIC_RE.search(line):
            self.panic_at = now
            return
        if ROM_BOOT_RE.search(line):
            self._boot()
            self.in_boot = True
        elif APP_START_RE.search(line):
            if not self.in_boot:
                self._boot()
            self.in_boot = False
        if self.outcome is not None:
            return
        result = RESULT_RE.match(line)
        if result and result.group("result") == "FAIL":
            self.failed_tests.append(result.group("name"))
        summary = SUMMARY_RE.match(line)
        if summary:
            self.summary = tuple(int(n) for n in summary.groups())
            self.summary_at = now

    def _boot(self):
        self.boots += 1
        if self.boots > 1:
            self.outcome = EXIT_REBOOT

    def tick(self, now):
        """Called after every read; ends the run once the grace period after a panic or summary is over."""
        if self.outcome is not None:
            return
        if self.panic_at is not None:
            if now - self.panic_at >= PANIC_GRACE_S:
                self.outcome = EXIT_PANIC
        elif self.summary_at is not None and now - self.summary_at >= SUMMARY_GRACE_S:
            self.outcome = self._summary_outcome()

    def finish(self):
        """Settles the outcome when reading stopped first (timeout or lost port) using what was seen."""
        if self.outcome is not None:
            return
        if self.panic_at is not None:
            self.outcome = EXIT_PANIC
        elif self.summary is not None:
            self.outcome = self._summary_outcome()
        else:
            self.outcome = EXIT_NO_SUMMARY

    def _summary_outcome(self):
        tests, failures, ignored = self.summary
        # Unity counts ignored tests in its total, so a run of nothing but ignored tests checked nothing.
        passed = tests - ignored
        return EXIT_PASS if passed > 0 and failures == 0 else EXIT_TEST_FAILURE


def set_rts(port, level):
    port.rts = level
    # Windows' usbser.sys sends the line state only when DTR is written; esptool does the same.
    port.dtr = port.dtr


def open_port(url, baud):
    port = serial.serial_for_url(url, do_not_open=True)
    port.baudrate = baud
    port.timeout = 0.2
    port.exclusive = True
    port.open()
    # The OS raises DTR and RTS on open. Drop RTS first: DTR alone never resets the chip, so the lines go
    # (1,1) -> (DTR only) -> (0,0) and the board keeps running until reset_board().
    set_rts(port, False)
    port.dtr = False
    return port


def open_with_retry(url, baud, deadline):
    """Open the port, waiting while it is missing, e.g. built-in USB serial re-enumerating after a reset."""
    while True:
        try:
            return open_port(url, baud)
        except (serial.SerialException, OSError) as error:
            if time.monotonic() >= deadline:
                print(f"Cannot open {url}: {error}", file=sys.stderr)
                return None
            time.sleep(0.2)


def reset_board(port):
    """Hold EN low through RTS with GPIO0 (DTR) released, drop everything received so far, then release, so
    the board boots the flashed app from the start and only that boot is read.

    Same timing as esptool's hard reset; 0.2 s suits both USB-UART bridges and the built-in USB serial.
    """
    port.dtr = False
    set_rts(port, True)
    time.sleep(0.2)
    port.reset_input_buffer()
    set_rts(port, False)


def report(state, log_path, timeout):
    tests_line = ""
    if state.summary is not None:
        tests, failures, ignored = state.summary
        tests_line = f"{tests} tests, {failures} failures, {ignored} ignored"
    print("", flush=True)
    if state.outcome == EXIT_PASS:
        print(f"On-target tests passed: {tests_line}")
    elif state.outcome == EXIT_TEST_FAILURE:
        if state.summary and state.summary[0] == 0:
            print("No on-target test ran. Is every test file in tests/esp32/main, and main WHOLE_ARCHIVE?")
        elif state.summary and state.summary[0] == state.summary[2]:
            print(f"No on-target test passed, every test was ignored: {tests_line}")
        else:
            print(f"On-target tests failed: {tests_line}")
            for name in state.failed_tests:
                print(f"   FAIL: {name}")
    elif state.outcome == EXIT_PANIC:
        print("The board panicked during the run (backtrace below).")
    elif state.outcome == EXIT_REBOOT:
        print("The board rebooted during the run (watchdog, brownout or esp_restart).")
    else:
        print(f"No Unity summary within {timeout:g} s (hang, or the test app never started).")
    print(f"   Serial log: {log_path}")


def cmd_run(args):
    port = open_with_retry(args.port, args.baud, time.monotonic() + OPEN_WAIT_S)
    if port is None:
        return EXIT_NO_SUMMARY

    state = RunState()
    pending = b""
    os.makedirs(os.path.dirname(os.path.abspath(args.log)), exist_ok=True)
    with open(args.log, "w", encoding="utf-8") as log:
        # A socket (an emulator) has no reset line: its run starts when the connection opens, and a flush
        # would throw that run away.
        if not args.port.startswith("socket://"):
            try:
                reset_board(port)
            except (serial.SerialException, OSError):
                pass  # built-in USB serial can drop during reset; the read loop below reconnects
        deadline = time.monotonic() + args.timeout
        while state.outcome is None and time.monotonic() < deadline:
            try:
                chunk = port.read(4096)
            except (serial.SerialException, OSError):
                port.close()
                port = open_with_retry(args.port, args.baud, min(deadline, time.monotonic() + OPEN_WAIT_S))
                if port is None:
                    print(f"\nLost {args.port} and it did not come back.", file=sys.stderr)
                    break
                continue
            pending += chunk
            *lines, pending = pending.split(b"\n")
            now = time.monotonic()
            for raw in lines:
                line = raw.decode("utf-8", errors="replace").rstrip("\r")
                print(line, flush=True)
                log.write(line + "\n")
                state.feed(line, now)
            state.tick(now)
        if pending:
            log.write(pending.decode("utf-8", errors="replace") + "\n")
    if port is not None:
        port.close()

    state.finish()
    report(state, args.log, args.timeout)
    return state.outcome


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("select-port", help="print the port of the one ESP device connected")
    run = commands.add_parser("run", help="reset the board and read one test run")
    run.add_argument("--port", required=True)
    run.add_argument("--log", required=True)
    run.add_argument("--timeout", type=float, default=120.0)
    run.add_argument("--baud", type=int, default=115200)
    args = parser.parse_args()
    return cmd_select_port(args) if args.command == "select-port" else cmd_run(args)


if __name__ == "__main__":
    sys.exit(main())
