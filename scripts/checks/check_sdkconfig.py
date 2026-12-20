#!/usr/bin/env python3
"""Check a generated sdkconfig against the overlay chain it was built from.

CMake runs this on every configure, after ESP-IDF writes <build dir>/sdkconfig (cmake/sdkconfig_layers.cmake).
It regenerates clean configs from the same chain with ESP-IDF's own generator (kconfgen), in a temp folder,
and reports:

- drift: every key whose value in the sdkconfig differs from a clean config of the whole chain. Causes:
  menuconfig, a hand edit, or an overlay file changed after the sdkconfig was made (ESP-IDF keeps an existing
  sdkconfig value over the defaults).
- UNRESOLVED: every key an overlay file sets that does not take effect, judged against a clean config of the
  chain up to and including that file, so a later overlay may still override it. Causes: a typo or an option
  this ESP-IDF does not have (kconfgen's "unknown kconfig symbol" warning, which also catches a pin to n), or
  an unmet dependency.

Without --strict both are WARNING lines and the exit code is 0. With --strict (release builds and CI) they
are errors. The chip and the flash size are compared with the board file itself (--board-file; without
it, with the whole chain): a difference is an error in every mode, from menuconfig or from a later overlay.

Usage:
    check_sdkconfig.py --sdkconfig <build dir>/sdkconfig [--board-file <file>] [--strict] \\
        -- <kconfgen command>

The kconfgen command is the one ESP-IDF runs (python -m kconfgen ... --defaults <file> ... --env-file
<build dir>/config.env), without --config and the --output options; this script adds them. The --defaults
files, in order, are the overlay chain.

Exit codes: 0 clean or warnings only, 1 check failed, 2 usage or generator error.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile

UNKNOWN_SYMBOL = re.compile(r"unknown kconfig symbol '([A-Za-z0-9_]+)' assigned to '([^']*)' in (.+?)\s*$")
ASSIGNMENT = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=(.*)$")
NOT_SET = re.compile(r"^# (CONFIG_[A-Za-z0-9_]+) is not set$")
# ESP-IDF appends the old names of renamed options after this line. A clean config regenerated without an
# existing sdkconfig does not have the block, so drift is compared only above it.
DEPRECATED_MARKER = "# Deprecated options for backward compatibility"
# Keys that come only from the board file. A difference in them fails every build.
BOARD_KEYS = re.compile(r"^CONFIG_(IDF_TARGET(_[A-Za-z0-9_]+)?|ESPTOOLPY_FLASHSIZE(_[0-9]+MB)?)$")
DOC = 'docs/standards/build-system.md, "Checking the sdkconfig"'


def parse_config(text, stop_at_deprecated=False):
    """Returns {key: value} from sdkconfig text. '# CONFIG_X is not set' gives 'n'. A later line wins."""
    values = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if stop_at_deprecated and line == DEPRECATED_MARKER:
            break
        match = ASSIGNMENT.match(line)
        if match:
            values[match.group(1)] = match.group(2).strip()
            continue
        match = NOT_SET.match(line)
        if match:
            values[match.group(1)] = "n"
    return values


def normalize(value):
    """Makes equal numbers compare equal (0x10000 and 0x010000, 08 and 8). Strings stay as written."""
    if value is None:
        return None
    if re.fullmatch(r"0[xX][0-9a-fA-F]+", value):
        return hex(int(value, 16))
    if re.fullmatch(r"-?[0-9]+", value):
        return str(int(value))
    return value


def describe(value):
    return "not set" if value is None else value


def find_drift(expected, actual):
    """Returns [(key, expected, actual)] for every key whose value differs; None means the key is absent."""
    drift = []
    for key in sorted(set(expected) | set(actual)):
        want = expected.get(key)
        have = actual.get(key)
        if normalize(want) != normalize(have):
            drift.append((key, want, have))
    return drift


def find_unresolved(overlay_values, generated):
    """Returns [(key, set_to, got)] for each overlay key that did not take effect in the generated config.

    An option whose dependencies are off does not appear in the generated config at all, so an overlay that
    sets it to n is in effect.
    """
    unresolved = []
    for key, value in overlay_values.items():
        got = generated.get(key)
        if got is None and normalize(value) == "n":
            continue
        if normalize(value) != normalize(got):
            unresolved.append((key, value, got))
    return unresolved


def split_kconfgen_command(command):
    """Splits the kconfgen command into (command without --defaults, [defaults files in order])."""
    base = []
    defaults = []
    tokens = iter(command)
    for token in tokens:
        if token in ("--config", "--output"):
            raise ValueError(f"the kconfgen command must not have {token}; this script adds it")
        if token == "--defaults":
            path = next(tokens, None)
            if path is None:
                raise ValueError("--defaults without a file in the kconfgen command")
            defaults.append(path)
        else:
            base.append(token)
    if not defaults:
        raise ValueError("the kconfgen command has no --defaults files")
    return base, defaults


def generate(base, defaults, workdir, name):
    """Runs kconfgen on the defaults alone (no existing sdkconfig).

    Returns (generated config text, [(key, value, file)] for each option kconfgen does not know).
    """
    output = os.path.join(workdir, name)
    command = list(base)
    for path in defaults:
        command += ["--defaults", path]
    command += ["--config", os.path.join(workdir, name + ".missing"), "--output", "config", output]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"kconfgen failed (exit {result.returncode}): {' '.join(command)}\n{result.stdout}{result.stderr}"
        )
    unknown = []
    for line in (result.stdout + result.stderr).splitlines():
        match = UNKNOWN_SYMBOL.search(line)
        if match:
            unknown.append(("CONFIG_" + match.group(1), match.group(2), match.group(3)))
    with open(output, encoding="utf-8") as handle:
        return handle.read(), unknown


def board_values(values):
    return {key: value for key, value in values.items() if BOARD_KEYS.match(key)}


def display(path):
    relative = os.path.relpath(path)
    return path if relative.startswith("..") else relative


def check(sdkconfig, kconfgen_command, strict, board_file=None):
    """Prints the report and returns the exit code."""
    base, chain = split_kconfgen_command(kconfgen_command)
    for path in [sdkconfig] + chain:
        if not os.path.isfile(path):
            raise RuntimeError(f"file not found: {path}")
    board_index = len(chain) - 1
    if board_file is not None:
        # The board file, or its <file>.<target> sibling right after it.
        matches = [
            index
            for index, path in enumerate(chain)
            if path == board_file or path.startswith(board_file + ".")
        ]
        if not matches:
            raise ValueError(f"the board file {board_file} is not in the overlay chain")
        board_index = matches[-1]
    with open(sdkconfig, encoding="utf-8") as handle:
        actual = parse_config(handle.read(), stop_at_deprecated=True)

    unresolved = []
    prefixes = []
    with tempfile.TemporaryDirectory(prefix="check_sdkconfig_") as workdir:
        # One clean config per prefix of the chain; the last one is the clean config of the whole chain.
        for index, path in enumerate(chain):
            text, unknown = generate(base, chain[: index + 1], workdir, f"prefix{index}")
            prefixes.append(text)
            unknown_here = {
                key: value
                for key, value, source in unknown
                if os.path.abspath(source) == os.path.abspath(path)
            }
            for key, value in unknown_here.items():
                unresolved.append((path, key, value, "no such option"))
            with open(path, encoding="utf-8") as handle:
                overlay_values = parse_config(handle.read())
            known = {key: value for key, value in overlay_values.items() if key not in unknown_here}
            for key, set_to, got in find_unresolved(known, parse_config(text)):
                unresolved.append((path, key, set_to, f"the generated config has {describe(got)}"))

    expected = parse_config(prefixes[-1], stop_at_deprecated=True)
    board_expected = parse_config(prefixes[board_index], stop_at_deprecated=True)
    board_source = "the board file" if board_file is not None else "the overlay chain"
    board_drift = find_drift(board_values(board_expected), board_values(actual))
    drift = [item for item in find_drift(expected, actual) if not BOARD_KEYS.match(item[0])]
    level = "ERROR" if strict else "WARNING"

    for key, want, have in board_drift:
        print(f"ERROR: sdkconfig drift: {key} is {describe(have)}, {board_source} gives {describe(want)}")
    for key, want, have in drift:
        print(
            f"{level}: sdkconfig drift: {key} is {describe(have)}, the overlay chain gives {describe(want)}"
        )
    for path, key, set_to, reason in unresolved:
        print(
            f"{level}: sdkconfig UNRESOLVED: {key}={set_to} in {display(path)} does not take effect "
            f"({reason})"
        )

    if board_drift:
        where = f" ({display(board_file)})" if board_file is not None else ""
        print(
            f"  The chip and the flash size come only from the board file{where}. Remove any other overlay "
            f"line that sets them, or delete {display(sdkconfig)} if menuconfig changed them. See {DOC}."
        )
    if drift:
        print(
            f"  {display(sdkconfig)} no longer matches its overlay chain. Delete it to go back to the "
            f"chain, or move the value into an overlay file. See {DOC}."
        )
    if unresolved:
        print(f"  Fix or remove each UNRESOLVED line in its overlay file. See {DOC}.")

    if board_drift or (strict and (drift or unresolved)):
        return 1
    if not drift and not unresolved:
        print(f"sdkconfig check: {display(sdkconfig)} matches its overlay chain ({len(chain)} files)")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--" not in argv:
        print(
            "Usage: check_sdkconfig.py --sdkconfig <path> [--board-file <file>] [--strict] -- "
            "<kconfgen command>",
            file=sys.stderr,
        )
        return 2
    split = argv.index("--")
    parser = argparse.ArgumentParser(description="Check a generated sdkconfig against its overlay chain.")
    parser.add_argument("--sdkconfig", required=True, help="the generated sdkconfig to check")
    parser.add_argument("--board-file", help="the board file in the chain; chip and flash size must match it")
    parser.add_argument("--strict", action="store_true", help="drift and UNRESOLVED keys fail the check")
    args = parser.parse_args(argv[:split])
    try:
        return check(args.sdkconfig, argv[split + 1 :], args.strict, args.board_file)
    except (ValueError, RuntimeError, OSError) as error:
        print(f"ERROR: sdkconfig check: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
