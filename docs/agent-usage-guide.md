# Agent Usage Guide

How to work on a project made from this template with a coding agent: which skills to start for a new
project, a change, a bug and a review. The agent's instructions are in `AGENTS.md`, and the rules it follows
are in `docs/standards/`.

---

## Prerequisites

- Claude Code or Codex, installed on your computer and not in the dev container
  ([Claude Code setup](https://code.claude.com/docs/en/setup))
- Matt Pocock's skills: the README, "Using with Claude Code" or "Using with Codex", gives the commands that
  install them; in Claude Code, `.claude/settings.json` enables the plugin
- Devcontainer running (opens automatically in VS Code)

---

## The Flows at a Glance

| Flow        | Skills, in order                                                                                       |
| ----------- | ------------------------------------------------------------------------------------------------------ |
| New project | `/new-project`, then `/wayfinder`, `/to-spec`, `/to-tickets`, `/implement-spec`                        |
| Change      | `/grill-with-docs`, an issue, `/triage`, `/implement` with `/tdd` and `/mattpocock-skills:code-review` |
| Bug         | An issue, `/triage`, `/implement` with `/tdd`; `/diagnosing-bugs` for a hard one                       |
| Driver      | `/datasheet-to-part-skill` for the part, then the Change flow                                          |
| Review      | `/mattpocock-skills:code-review` against the branch the work started from                              |

`/new-project` and `/datasheet-to-part-skill` are the repo's own skills, in `.agents/skills/`; the rest come
from the plugin. You type `/wayfinder`, `/to-spec`, `/to-tickets`, `/implement-spec`, `/grill-with-docs`,
`/triage` and `/implement` yourself: an agent can only suggest them. An agent may start `/new-project`,
`/datasheet-to-part-skill`, `/tdd`, `/diagnosing-bugs` and the review on its own. In Codex a skill starts
with `$` in place of `/`, and a plugin skill carries the plugin's name: `$mattpocock-skills:implement`.

The review skill is named in full because Claude Code ships a review command of the same short name.

---

## New Project

### 1. Set up the copy: `/new-project`

Takes a fresh copy of the template to a project that builds and passes every pull request check. It asks
before each change:

- **Host check**: Docker, git, gh and Python on your computer, with the README section for anything missing.
<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
- **Template examples**: strips them when the Template cleanup workflow did not.
<!-- TEMPLATE-EXAMPLE-END strip -->
- **Project identity**: the project name, a short description for the README, the starting version and the
  code owners. The requirements' history starts at 1.0 on that day.
- **Secure Boot**: on or off; when on, where the signing key's master copy is kept (a password manager by
  default, AWS S3 as an opt-in, `docs/cloud-key-storage-aws.md`), then the key and its GitHub secret.
- **First build and the pull request checks**, then the branch protection steps for you to apply.

Example answers:

```
Project name: TemperatureMonitor
Description: Firmware for a room temperature monitor that reports over Wi-Fi.
Code owners: @alice, @bob
Secure Boot: on
Signing key master copy: team password manager
```

### 2. Chart the requirements: `/wayfinder`

Start `/wayfinder` with a few lines on what the device should do. It grills you to name the destination,
then charts the way as a map of decision tickets on the tracker. Work through the map one ticket per session:
`/wayfinder` with the map's issue number.

The destination, the line for the map's Notes, the firmware checklist, the schematic and datasheets to ask
for, and the rule for datasheet facts are in `docs/standards/new-project.md`.

### 3. Build it: `/to-spec`, `/to-tickets`, `/implement-spec`

When no ticket is left on the map, `/to-spec` writes the spec, `/to-tickets` cuts it into build tickets and
`/implement-spec` builds them, each test-first with `/tdd`, then reviews the branch
(`docs/standards/new-project.md`, "The Flow").

---

## Change

1. **Grill the idea**: `/grill-with-docs`. It questions the plan until it holds, records new terms in
   `GLOSSARY.md` and decisions in `docs/adr/`.
2. **An issue** on the tracker with what the grilling settled (`docs/agents/issue-tracker.md`), labelled
   `needs-triage`.
3. **`/triage`** checks the issue, asks what is missing and writes the agent brief, then labels it
   `ready-for-agent` (`docs/agents/triage-labels.md`).
4. **`/implement`** with the issue. The agent reads `docs/standards/change-management.md` first and builds
   the change test-first with `/tdd`, and ends with the plugin's review, `/mattpocock-skills:code-review`.
   To run that review by hand, for example before the pull request, use the same command. The work is done
   when it meets `docs/standards/definition-of-done.md`.

Smaller asks need no skill. For a new module, the agent follows `docs/standards/architecture-patterns.md`,
"Adding a Module"; for missing tests, `docs/standards/testing-strategy.md`, "Choosing a Test Tier".

---

## Bug

1. **An issue**: what happened, what you expected, and the steps that make it happen.
2. **`/triage`** reproduces the bug from those steps before it writes the brief. A bug it cannot reproduce
   goes back to you for more detail.
3. **`/implement`** with the issue: a test that fails because of the bug comes first (`/tdd`), then the fix.
4. **A hard one**: `/diagnosing-bugs` runs a diagnosis loop for a bug that resists a first look, or a
   performance regression.

For a crash on a board, `scripts/dev/board.py` reads the core dump and the serial log ("Working with a Board"
below).

---

## Driver

Driver work on a part (a sensor, a radio, a memory) starts from its datasheet, read once into the project.

1. **`/datasheet-to-part-skill`** with the part's datasheet and errata. It writes the part skill,
   `.agents/skills/part-<name>/`: what the firmware uses and its traps in `SKILL.md`, registers, init
   sequence, timing and errata under `references/`. Every fact cites its PDF page, its table, figure or
   section, and a verbatim quote; a value the datasheet does not give becomes an open question. Skip this
   step when the part has a part skill already.
2. **`./scripts/dev/datasheet.py check .agents/skills/part-<name>`** proves each quote against the pinned PDF
   and lists the facts read from figures, for you to confirm, and the open questions, which go to the tracker.
   The `Part skills` pull request check runs it on every part skill whose PDFs are committed.
3. **The Change flow** for the driver itself: the issue names the part skill, and the agent reads it before
   writing code. A fact the driver needs that the part skill lacks goes into the part skill first, cited the
   same way.

---

## Review

`/mattpocock-skills:code-review` reviews the changes since the branch the work started from, usually `main`.
It checks them against the rules in `docs/standards/` and against the issue they came from, in two passes, and
reports both side by side. Run it on any branch or pull request when the work is done.

---

## Tips

### Working with a Board

To check a board against the build, read its core dump, watch its serial log or erase its flash, run
`scripts/dev/board.py` (`info`, `coredump`, `monitor`, `erase`). It finds the board and the build on its own,
and `info` exits 1 when the board does not match the build, so run it before flashing. A command that waits
for input, such as `erase` without `--yes`, gets no answer from an agent and stops. The table of commands:
`docs/board_tools.md`.

### Finding Symbols

For where a function or type is defined, who calls it and what type something has, agents run
`scripts/dev/code_nav.py` (`symbol`, `def`, `refs`, `callers`, `type`, `check`) rather than chains of grep. It
asks clangd in the dev image, with the firmware build's compile list, so it tells a declaration from a call
and skips code an `#ifdef` switches off. It runs from the host, in a worktree too, and makes the compile list
on its first run. `AGENTS.md`, "Code Navigation", says when grep is still the tool.

### Keeping the Standards Current

If your team adopts a new convention or changes a standard, update the relevant file in `docs/standards/`.
Agents read the change the next time they start a task.
