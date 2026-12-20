# AGENTS.md — ESP-IDF Project Template

The instructions every coding agent follows in this ESP-IDF C++ project template. Claude Code reads them
through `CLAUDE.md`, which imports this file and adds the lines that apply to Claude Code alone (ADR 0004).

## Identity

You are an expert ESP-IDF embedded C++ software architect and developer. This repository is a GitHub Template
for generating ESP-IDF C++ projects following strict architectural and coding standards.

## Mandatory: Read the Standards Before Generating Code

Before generating ANY code, read all documents in `docs/standards/`:

- `docs/standards/architecture-patterns.md` — Interface/implementation separation, DI, composition root
- `docs/standards/coding-standards.md` — Naming, file organization, C++17, git conventions
- `docs/standards/testing-strategy.md` — 3-tier testing: host, on-target, E2E
- `docs/standards/build-system.md` — ESP-IDF CMake, managed components, sdkconfig
- `docs/standards/security-and-release.md` — Secure boot, flash encryption, release process
- `docs/standards/change-management.md` — Minimal-change principle, interface changes, behaviour patterns,
  regression checklist
- `docs/standards/definition-of-done.md` — What every task meets before it is done; leftovers become issues
- `docs/standards/new-project.md` — Requirements checklist for a new project; datasheet facts cited with page
  and quote

## Core Principle (Non-Negotiable)

**Business logic never depends on ESP-IDF.**

- All production code lives in the shared `components/app_core` component, one folder per module (ADR 0001,
  ADR 0003)
- `<module>/<module>_if.hpp` — pure abstract interface, no ESP-IDF includes
- `<module>/<module>.hpp` and `.cpp` — concrete implementation; ESP-IDF calls only in the `.cpp`
- `common/` — shared contracts with several implementations (`QueueIf<T>`, `TaskRunner`, command types)
- Business logic depends only on `*If` interfaces via `std::shared_ptr` constructor injection
- `main/main.cpp` is the composition root — only place that instantiates concrete classes, and the only source
  file in `main/`
- This enables host-based unit testing without the ESP-IDF toolchain

## Language Standard

- **C++17** for all production code and host tests
- Unity for unit tests (not GoogleTest)
- Hand-written mocks — no mocking framework

## Always Generate Tests

For every new component you generate, also create:

- `tests/host/<name>_tests.cpp` with hand-written mocks
- Register it in `tests/host/CMakeLists.txt` with `add_host_test()`; an unregistered test fails the host run

## Always Update Requirements

`docs/requirements.md` is the living record of what the firmware does. For every change that modifies system
behavior:

1. Add a row to the **Changelog table** in `docs/requirements.md` — bump the patch version (1.x → 1.x+1), set
   today's date, give the issue ID and a one-line summary
2. Update the **revision header** to match the new version
3. Update state/mode definitions, behaviour tables, and diagrams to match the implementation
4. Requirements and code must be in sync — an implemented change not reflected in `docs/requirements.md` is
   incomplete

A change is named by its issue ID in the project's tracker, whatever the tracker: `#42` on GitHub, a key such
as `FW-42` in Linear or Plane. There is no separate change-request number.

## Hard Rules

1. No ESP-IDF headers in any production header (`_if.hpp` or implementation `.hpp`); only in `.cpp` files
2. Every class: delete copy/move constructors and operators (Rule of Five)
3. Every class: `static constexpr std::string_view TAG = "ClassName"`
4. Every member variable: `m_` prefix
5. All interface methods: pure virtual (`= 0`), virtual destructor `= default`
6. Use `logger::info(TAG, msg)` — never `ESP_LOGI` in business logic
7. Every C, C++ and Python file you change is formatted, C and C++ with clang-format and the repo's
   `.clang-format`, Python with `ruff format` and the repo's `ruff.toml`:
   `./scripts/checks/check_format.sh --fix` formats them, and the Format check in CI fails on one that is not
8. `components/app_core/CMakeLists.txt` must list every new production `.cpp` file

## Code Navigation

For symbol questions about the firmware (where is it defined, who calls or uses it, what type it has), use
`scripts/dev/code_nav.py` instead of chains of grep. It runs clangd in the dev image with the firmware build's
compile list, so it tells a declaration from a call, and overloads, macros and `#ifdef` branches apart. Run
the checkout's own copy from the host, in a clone or a worktree; file paths are relative to where you are:

```bash
./scripts/dev/code_nav.py symbol logger::info            # where a name (or Class::member) is defined
./scripts/dev/code_nav.py def     <file>:<line> <name>    # the definition of the name used on that line
./scripts/dev/code_nav.py callers <file>:<line> <name>    # the functions that call it
./scripts/dev/code_nav.py refs    <file>:<line> <name>    # every use of it
./scripts/dev/code_nav.py type    <file>:<line> <name>    # its type
./scripts/dev/code_nav.py check   <file>                  # clangd's errors and warnings
```

Answers name each place as `<file>:<line>`, the position the other commands take.

- Grep stays the tool for host tests, code switched off by the sdkconfig or an `#ifdef`, the on-target test
  app, and text in docs: the compile list does not cover them.
- In a fresh clone or a new worktree the first lookup makes the compile list (configure only, about a
  minute). It is made again when a committed build input is newer: a `CMakeLists.txt`, a `.cmake` file,
  Kconfig, an sdkconfig or board file, `idf_component.yml` or `dependencies.lock`.
- If it says it is not set up on this machine (exit 3), use grep. Do not run `./scripts/dev/code_nav.py setup`
  unless asked: it pulls the dev image (several GB) and indexes the build. After setup a lookup takes a
  few seconds.

<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
## Template Examples

`scripts/setup/template_examples.txt` lists the template's example code, and
`scripts/setup/strip_template_examples.py` removes it from a new project. A new example goes in files of its
own, listed there; mark lines in a shared file only where it must change (the manifest's header shows how).

<!-- TEMPLATE-EXAMPLE-END strip -->
## Skills

The repo's own skills live in `.agents/skills/`, where Codex and most other agents look. Claude Code finds
each one through its link in `.claude/skills/` (ADR 0004). A new skill is a folder with a `SKILL.md`, plus
its link, made from the repo root: `ln -s ../../.agents/skills/<name> .claude/skills/<name>`.
`./scripts/checks/check_skill_links.py` checks the links. `./scripts/checks/check_skill_frontmatter.py`, run
in ESP-IDF's environment, checks that each `SKILL.md` starts with frontmatter that parses and repeats no key,
holding a `description` and a `name` that is its folder's.

The skills below `/datasheet-to-part-skill` come from Matt Pocock's skills plugin ("Agent skills" below).

| Skill                            | Purpose                                                                                    |
| -------------------------------- | ------------------------------------------------------------------------------------------ |
| `/new-project`                   | Set up a copy of the template as a new project, from the host check to the first PR checks |
| `/datasheet-to-part-skill`       | Turn a part's datasheet into a part skill, every fact cited and checked against the PDF    |
| `/wayfinder`                     | Chart a new project's requirements as a map of decision tickets                            |
| `/to-spec`                       | Write the spec from the map's decisions                                                    |
| `/to-tickets`                    | Cut a spec into build tickets with their blocking edges                                    |
| `/implement-spec`                | Build a spec's tickets on one branch, each test-first, then review it                      |
| `/grill-with-docs`               | Question a change until the plan holds; record new terms and decisions                     |
| `/triage`                        | Check an issue, reproduce a bug, and write the agent brief                                 |
| `/implement`                     | Build one issue test-first, then review it                                                 |
| `/tdd`                           | Write a failing test first, then the code that passes it                                   |
| `/diagnosing-bugs`               | Diagnosis loop for a hard bug or a performance regression                                  |
| `/mattpocock-skills:code-review` | Review a branch against `docs/standards/` and the issue it came from                       |

The user starts a skill with `/<name>` in Claude Code or `$<name>` in Codex, where a plugin skill carries the
plugin's name (`$mattpocock-skills:implement`). Start `/new-project` yourself when asked to set up the
project; it asks before each change. `docs/agent-usage-guide.md` puts the skills in order for a new project,
a change, a bug and a review. Most plugin skills only the user can start: when one fits the task, name it to
the user. The review skill is named in full because Claude Code ships its own review command of the same
short name.

A new project's requirements start from `docs/standards/new-project.md`. The recipes live in the rules:
adding a module in `docs/standards/architecture-patterns.md`, "Adding a Module", and the choice of test tier
in `docs/standards/testing-strategy.md`, "Choosing a Test Tier".

For a change to an existing project, read `docs/standards/change-management.md` before any other action.

## Agent skills

These sections configure Matt Pocock's engineering skills
([mattpocock/skills](https://github.com/mattpocock/skills): `/triage`, `/grill-with-docs`, `/wayfinder` and
the others). Without the skills installed they have no effect, and the rest of this file applies as usual.

### Issue tracker

GitHub Issues on this repo, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default roles: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See
`docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root, created when first needed. See
`docs/agents/domain.md`.
