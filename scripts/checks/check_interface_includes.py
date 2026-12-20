#!/usr/bin/env python3
"""Check that a file includes another module's interface, never its concrete header.

All of components/app_core sits on one include path (ADR 0003), so nothing in the build stops a module or a
host test from writing #include "foo/foo.hpp" where "foo/foo_if.hpp" is meant. This check reads every C and
C++ file in the repository and fails on that include. A module is a folder directly in components/app_core;
an include that names none, such as "unity.h" or <vector>, is not looked at.

A file may include:

- an interface of any module: a header ending in _if.hpp;
- anything in common/, the shared contracts;
- any header of its own module: a file in components/app_core/<module>/, or a test named <module>_tests.cpp;
- any header of a module that has no interface, a free-function API such as logger/logger.hpp;
- anything, when it is main/main.cpp, the composition root.

Every other include of a module's header fails, with the file, the line and the interface to include instead.

An include is a line that starts with #include and a quoted path, so a commented-out one does not count. The
check reads the files of the working tree that git tracks or would track (not the git-ignored ones), so it
also runs before a commit.

Usage: ./scripts/checks/check_interface_includes.py. Exit code: 0 when every include is allowed, 1 otherwise.
Standard library only.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CORE = "components/app_core"
SOURCE_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
# The one file that wires every concrete class together (AGENTS.md, "Core Principle").
COMPOSITION_ROOT = "main/main.cpp"
SHARED = "common"
INTERFACE_SUFFIX = "_if.hpp"
TEST_SUFFIX = "_tests"

INCLUDE = re.compile(r'^\s*#\s*include\s+"([^"]+)"')


def source_files():
    """Return the repository paths of the C and C++ files git tracks or would track, in a stable order."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    paths = {p for p in out.split("\0") if p and Path(p).suffix in SOURCE_SUFFIXES}
    # A file git still lists may be gone from the working tree, as after the template strip.
    return sorted(p for p in paths if (ROOT / p).is_file())


def interfaces_by_module():
    """Return {module: sorted interface headers} for every module folder in the shared component."""
    core = ROOT / CORE
    return {
        folder.name: sorted(f.name for f in folder.glob(f"*{INTERFACE_SUFFIX}"))
        for folder in sorted(core.iterdir())
        if folder.is_dir() and not folder.name.startswith(".")
    }


def own_module(path, modules):
    """Return the module a file belongs to, or None: its folder in app_core, or the name its test carries."""
    parts = path.split("/")
    if path.startswith(CORE + "/") and len(parts) > 3:
        return parts[2]
    stem = Path(path).stem
    if stem.endswith(TEST_SUFFIX) and stem[: -len(TEST_SUFFIX)] in modules:
        return stem[: -len(TEST_SUFFIX)]
    return None


def advice(module, interfaces):
    names = " or ".join(f'"{module}/{name}"' for name in interfaces)
    return f"include {names} instead"


def problems_in(path, modules):
    """Return one line per include in the file that the rules do not allow."""
    if path == COMPOSITION_ROOT:
        return []
    own = own_module(path, modules)
    found = []
    text = (ROOT / path).read_text(encoding="utf-8", errors="replace")
    for number, line in enumerate(text.splitlines(), start=1):
        match = INCLUDE.match(line)
        if not match:
            continue
        header = match.group(1)
        module, _, rest = header.partition("/")
        interfaces = modules.get(module)
        if not rest or interfaces is None:
            continue  # not a module's header
        if module in (SHARED, own) or not interfaces or rest.endswith(INTERFACE_SUFFIX):
            continue
        found.append(f'{path}:{number}: includes "{header}"; {advice(module, interfaces)}')
    return found


def main():
    if not (ROOT / CORE).is_dir():
        print(f"Interface include check FAILED: {CORE} not found.")
        return 1
    modules = interfaces_by_module()
    files = source_files()
    found = [problem for path in files for problem in problems_in(path, modules)]
    for problem in found:
        print(problem)
    if found:
        print(f"Interface include check FAILED: {len(found)} problem(s).")
        return 1
    print(f"Interface include check PASSED: {len(files)} files, {len(modules)} modules.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
