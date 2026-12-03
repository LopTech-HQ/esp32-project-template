#!/usr/bin/env python3
"""Claude Code PostToolUse hook: run clang-format on a C or C++ file an agent just edited.

Registered in .claude/settings.json for Edit and Write. Reads the hook's JSON from stdin, takes
tool_input.file_path, and formats that file in place with the repo's .clang-format when it is a C or C++ file
inside the project. Silent and never blocking: it always exits 0, so a missing clang-format or a parse error
only means the Format check (scripts/check_format.sh, CI) catches the file later.

clang-format: CLANG_FORMAT if set, else clang-format on PATH. CI pins 18.1.3.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SUFFIXES = {".c", ".h", ".cpp", ".hpp"}


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return
    file_path = (event.get("tool_input") or {}).get("file_path")
    if not file_path:
        return
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".").resolve()
    path = Path(file_path)
    if not path.is_absolute():
        path = project / path
    path = path.resolve()
    if path.suffix not in SUFFIXES or not path.is_file() or not path.is_relative_to(project):
        return
    if "managed_components" in path.relative_to(project).parts:
        return
    clang_format = shutil.which(os.environ.get("CLANG_FORMAT", "clang-format"))
    if not clang_format:
        return
    subprocess.run([clang_format, "-i", str(path)], cwd=project, capture_output=True, check=False)


if __name__ == "__main__":
    main()
    sys.exit(0)
