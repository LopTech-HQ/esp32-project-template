# Agent Usage Guide

Step-by-step guide for using the AI agentic workflows to develop and evolve ESP-IDF projects from this
template.

---

## Prerequisites

- Claude Code, installed on your computer and not in the dev container
  ([setup](https://code.claude.com/docs/en/setup))
- Devcontainer running (opens automatically in VS Code)
- A rough idea of what your ESP32 device should do (greenfield) OR an existing project to modify

---

## Workflows at a Glance

**New project:** `/new-project`, a skill in `.agents/skills/`. Start it yourself (`/new-project` in Claude
Code, `$new-project` in Codex), or ask an agent to set up the project. Everything else runs through the issue
workflow in `AGENTS.md`, "Agent skills", and the rules in `docs/standards/`:

| Situation | Use |
|---|---|
| Requirements and architecture of a new project | The issue workflow |
| A change to an existing project | The issue workflow; the agent reads `docs/standards/change-management.md` first |
| A new module | Ask for it: the agent follows `docs/standards/architecture-patterns.md`, "Adding a Module" |
| Tests missing or stale | Ask for them: the agent picks the tier in `docs/standards/testing-strategy.md`, "Choosing a Test Tier" |

---

## New Project (`/new-project`)

Takes a fresh copy of the template to a project that builds and passes every pull request check. It asks
before each change:

- **Host check**: Docker, git, gh and Python on your computer, with the README section for anything missing.
<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
- **Template examples**: strips them when the Template cleanup workflow did not.
<!-- TEMPLATE-EXAMPLE-END strip -->
- **Project identity**: the project name, the starting version and the code owners.
- **Secure Boot**: on or off; when on, where the signing key's master copy is kept (a password manager by
  default, AWS S3 as an opt-in, `docs/cloud-key-storage-aws.md`), then the key and its GitHub secret.
- **First build and the pull request checks**, then the branch protection steps for you to apply.

### Example answers

```
Project name: TemperatureMonitor
Code owners: @alice, @bob
Secure Boot: on
Signing key master copy: team password manager
```

Then write the requirements and the architecture through the issue workflow.

---

## Tips

### Providing Hardware Information

You don't need complete hardware details to start. The agent handles partial information:

- **Early in hardware development**: Describe peripherals in words. The agent will design interfaces that can
  be replaced when pin assignments are finalized.
- **Late in hardware development**: Provide a schematic image or netlist — Claude Code can parse image
  attachments.
- **Pin assignments can change**: They only affect the concrete implementation (`.cpp` files), not the
  interfaces or business logic.

### Working with a Board

To check a board against the build, read its core dump, watch its serial log or erase its flash, run
`scripts/board.py` (`info`, `coredump`, `monitor`, `erase`). It finds the board and the build on its own, and
`info` exits 1 when the board does not match the build, so run it before flashing. A command that waits for
input, such as `erase` without `--yes`, gets no answer from an agent and stops. The table of commands:
`docs/board_tools.md`.

### Keeping the Standards Current

If your team adopts a new convention or changes a standard, update the relevant file in `docs/standards/`.
Agents read the change the next time they start a task.
