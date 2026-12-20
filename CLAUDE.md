# CLAUDE.md

The rules for every coding agent are in `AGENTS.md`, imported here. The lines below apply to Claude Code only.

@AGENTS.md

## Claude Code only

- Formatting is automatic: a hook (`.claude/hooks/format_edited_file.py`, registered in
  `.claude/settings.json`) runs clang-format on every C and C++ file you edit and `ruff format` on every Python
  file, so Hard Rule 7 needs no step from you. Where clang-format or ruff is not installed the hook does
  nothing, and `./scripts/checks/check_format.sh` is the check.
- The engineering skills under "Agent skills" come from the
  [mattpocock-skills](https://github.com/mattpocock/skills) Claude Code plugin. `.claude/settings.json` enables
  it, and the README, "Using with Claude Code", gives the command that installs it.
- Two reviews share the short name `code-review`: the plugin's, which checks a branch against
  `docs/standards/` and the issue it came from, and Claude Code's own review command, which is a different
  review. When a skill such as `/implement` or `/implement-spec` says to run `code-review`, run
  `mattpocock-skills:code-review`, the plugin's, by its full name.
