# CLAUDE.md

The rules for every coding agent are in `AGENTS.md`, imported here. The lines below apply to Claude Code only.

@AGENTS.md

## Claude Code only

- Formatting is automatic: a hook (`.claude/hooks/format_edited_file.py`, registered in
  `.claude/settings.json`) runs clang-format on every C and C++ file you edit, so Hard Rule 7 needs no step
  from you.
- The engineering skills under "Agent skills" come from the
  [mattpocock-skills](https://github.com/mattpocock/skills) Claude Code plugin. `.claude/settings.json` enables
  it, and the README, "Using with Claude Code", gives the command that installs it.
