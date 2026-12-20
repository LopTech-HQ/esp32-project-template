# Agent setup works with any coding agent

The repo's agent setup is not tied to one tool: Claude Code, Codex and the other coding agents read the same
instructions, follow the same rules and use the same skills.

-   **Instructions**: `AGENTS.md` is the one instructions file, the name Codex and most other agents read.
    `CLAUDE.md` imports it with an `@AGENTS.md` line and adds only what applies to Claude Code alone: the
    format hook and the plugin that brings the engineering skills.
-   **Rules**: the standards live in `docs/standards/`. They used to sit in a `skills` folder, but they are
    rules, not skills. They are the only home of the rules for skills: a skill points there and never
    repeats them. `AGENTS.md` keeps the short list of rules every agent must see before it reads further.
-   **Skills**: each skill lives once in `.agents/skills/<name>/`, where Codex looks, and `.claude/skills/`
    holds one symlink per skill for Claude Code (#60). One symlink per skill, because Claude Code documents a
    symlinked skill folder but not a symlinked `skills` folder.
-   **Workflow**: work runs through Matt Pocock's engineering skills. A new project goes through `/wayfinder`,
    `/to-spec`, `/to-tickets` and `/implement-spec`; a change goes through grilling, an issue, `/triage` and
    `/implement`, built with `/tdd` and checked with `/mattpocock-skills:code-review`.
-   **Change IDs**: a change is named by its issue ID in the project's own tracker, whatever the tracker: a
    GitHub `#N`, or a Linear or Plane key. The template's own change-request numbers are gone; the issue and
    its triage brief or spec carry what the impact report and the delta document used to.
    `docs/requirements.md` stays the living record of what the firmware does.
-   **Windows**: supported through WSL2 only, with the agent run inside WSL (#58). Native Windows is not.

## Considered options

-   **`CLAUDE.md` as the only instructions file**: no change, but other agents never read it, so a team using
    Codex works without the rules.
-   **One file with the other as a symlink**: a single file, but Claude-only lines reach every agent, and a
    symlinked instructions file depends on how each tool and each checkout treats links.
-   **A copy of the rules per agent**: each tool gets its own file, and the copies drift apart.
-   **Skills only in `.claude/skills/`, or a symlinked `skills` folder**: one place, but Codex does not look
    there, and a symlinked folder is not documented to work in Claude Code.
-   **Keep the change-request numbers**: a second ID next to the tracker's, which every PR, changelog row and
    issue would have to carry and keep in step.

## Consequences

-   The agent doc checker (`scripts/checks/check_agent_docs.py`) reads `AGENTS.md` and `docs/standards/`, and
    reports a dead import line in `CLAUDE.md`, which would otherwise drop every rule without a word.
-   The changelog in `docs/requirements.md` has an Issue column; its two earlier rows now carry #7 and #11.
-   `docs/standards/change-management.md` keeps the minimal-change rule, read before writing, the
    interface-change table, the behaviour patterns and the regression checklist, and nothing about the
    impact report or the delta format.
-   `.claude/commands/` is gone (#60). `/scaffold-project` and `/setup-ci` became skills in `.agents/skills/`,
    then one, `/new-project` (#61); the other six commands' jobs went to the issue workflow and to recipes in
    `docs/standards/`.
    `scripts/checks/check_skill_links.py` fails a PR when a skill has no right link in `.claude/skills/`.
