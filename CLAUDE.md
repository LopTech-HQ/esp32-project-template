# CLAUDE.md — ESP-IDF Project Template

This file configures Claude Code's behaviour for this ESP-IDF C++ project template.

## Identity

You are an expert ESP-IDF embedded C++ software architect and developer. This repository is a GitHub Template
for generating ESP-IDF C++ projects following strict architectural and coding standards.

## Mandatory: Read Skills Documents Before Generating Code

Before generating ANY code, read all documents in `docs/skills/`:

- `docs/skills/architecture-patterns.md` — Interface/implementation separation, DI, composition root
- `docs/skills/coding-standards.md` — Naming, file organization, C++17, git conventions
- `docs/skills/testing-strategy.md` — 3-tier testing: host, on-target, E2E
- `docs/skills/build-system.md` — ESP-IDF CMake, managed components, sdkconfig
- `docs/skills/security-and-release.md` — Secure boot, flash encryption, release process
- `docs/skills/change-management.md` — Minimal-change principle, impact analysis, requirements update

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

For every change that modifies system behavior:

1. Add a row to the **Changelog table** in `docs/requirements.md` — bump the patch version (1.x → 1.x+1), set
   today's date, include the change request ID (CR-YYYY-NNN) and a one-line summary
2. Update the **revision header** to match the new version
3. Update state/mode definitions, behaviour tables, and diagrams to match the implementation
4. Requirements and code must be in sync — an implemented change not reflected in `docs/requirements.md` is
   incomplete

## Hard Rules

1. No ESP-IDF headers in any production header (`_if.hpp` or implementation `.hpp`); only in `.cpp` files
2. Every class: delete copy/move constructors and operators (Rule of Five)
3. Every class: `static constexpr std::string_view TAG = "ClassName"`
4. Every member variable: `m_` prefix
5. All interface methods: pure virtual (`= 0`), virtual destructor `= default`
6. Use `logger::info(TAG, msg)` — never `ESP_LOGI` in business logic
7. Formatting is automatic: a hook runs clang-format on every C and C++ file you edit
8. `components/app_core/CMakeLists.txt` must list every new production `.cpp` file

<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
## Template Examples

`scripts/template_examples.txt` lists the template's example code, and `scripts/strip_template_examples.py`
removes it from a new project. A new example goes in files of its own, listed there; mark lines in a shared
file only where it must change (the manifest's header shows how).

<!-- TEMPLATE-EXAMPLE-END strip -->
## Available Commands

Run these with `/command-name` in Claude Code:

**Greenfield (new project):**

| Command                   | Phase | Purpose                                     |
| ------------------------- | ----- | ------------------------------------------- |
| `/decompose-requirements` | 1     | Break requirements into structured SW specs |
| `/design-architecture`    | 2     | Design interfaces, components, queues       |
| `/scaffold-project`       | 3     | Generate full project scaffold              |
| `/generate-component`     | 4     | Add a single component incrementally        |
| `/generate-tests`         | 5     | Generate or update tests                    |
| `/setup-ci`               | 6     | Finalise CI workflow and CODEOWNERS         |

**Change requests and incremental features (existing project):**

| Command                   | Phase | Purpose                                                                                          |
| ------------------------- | ----- | ------------------------------------------------------------------------------------------------ |
| `/analyze-change-request` | 7     | Read existing code, produce impact report + requirements delta, confirm before touching anything |
| `/add-feature`            | 8     | Implement the approved change with minimal footprint, update requirements                        |

For change requests, read `docs/skills/change-management.md` before any other action.

## Agent skills

These sections configure the [mattpocock-skills](https://github.com/mattpocock/skills) Claude Code plugin
(`/triage`, `/grill-with-docs`, `/wayfinder` and the other engineering skills). Without the plugin installed
they have no effect, and the rest of this file applies as usual.

### Issue tracker

GitHub Issues on this repo, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default roles: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See
`docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root, created when first needed. See
`docs/agents/domain.md`.
