#!/usr/bin/env python3
"""Claude Code PostToolUse hook: format a C, C++ or Python file an agent just edited.

Registered in .claude/settings.json for Edit and Write. Reads the hook's JSON from stdin, takes
tool_input.file_path, and formats that file in place when it is inside the project: a C or C++ file with
clang-format and the repo's .clang-format, a Python file with ruff format and the repo's ruff.toml. Silent and
never blocking: it always exits 0, so a missing tool or a parse error only means the Format check
(scripts/checks/check_format.sh, CI) catches the file later.

clang-format: CLANG_FORMAT if set, else clang-format on PATH. CI pins clang-format 19.1.2.
ruff: RUFF if set, else ruff on PATH. CI pins ruff 0.17.6.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# The formatter of each file type: (environment variable naming the binary, the binary's default name, the
# arguments before the file).
C_FORMATTER = ("CLANG_FORMAT", "clang-format", ["-i"])
PYTHON_FORMATTER = ("RUFF", "ruff", ["format", "--no-cache"])
FORMATTERS = {
    ".c": C_FORMATTER,
    ".h": C_FORMATTER,
    ".cpp": C_FORMATTER,
    ".hpp": C_FORMATTER,
    ".py": PYTHON_FORMATTER,
}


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
    if path.suffix not in FORMATTERS or not path.is_file() or not path.is_relative_to(project):
        return
    if "managed_components" in path.relative_to(project).parts:
        return
    variable, default, arguments = FORMATTERS[path.suffix]
    formatter = shutil.which(os.environ.get(variable, default))
    if not formatter:
        return
    subprocess.run([formatter, *arguments, str(path)], cwd=project, capture_output=True, check=False)


if __name__ == "__main__":
    main()
    sys.exit(0)
