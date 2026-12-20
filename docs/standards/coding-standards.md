# Coding Standards

All generated C++ code MUST follow these standards exactly. Agents generating code must reference this
document before producing any output.

---

## Language Standard

- **C++17** for all production code and host tests
- C is only permitted in ESP-IDF component glue code that explicitly requires it (e.g., `extern "C"` hooks)

---

## Naming Conventions

| Entity | Convention | Example |
|---|---|---|
| Namespaces | `snake_case` | `logger` |
| Classes | `PascalCase` | `SpiManager`, `HealthManager` |
| Interfaces | `PascalCase` + `If` suffix | `SpiHandlerIf`, `QueueIf<T>` |
| Methods | `camelCase` | `processRequest()`, `getValue()` |
| Member variables | `m_` prefix + `camelCase` | `m_spiHandler`, `m_requestQueue` |
| Static constexpr TAG | `TAG` | `static constexpr std::string_view TAG = "MyClass"` |
| Constants | `SCREAMING_SNAKE_CASE` | `MAX_RETRY_COUNT`, `DEFAULT_TIMEOUT_MS` |
| Enum classes | `PascalCase` name, `PascalCase` values | `enum class State { Idle, Running, Done };` |
| Files | `snake_case` | `spi_manager.hpp`, `health_manager.cpp` |
| Test files | `<component>_tests.cpp` | `health_manager_tests.cpp` |
| Include guards | `PATH_STYLE_HPP_` | `#ifndef COMPONENTS_APP_CORE_SPI_MANAGER_SPI_MANAGER_HPP_` |
| Type aliases | `PascalCase` | `using TaskRunnerPtr = std::shared_ptr<TaskRunner>;` |
| Free functions | `snake_case` (in namespace) | `logger::info(tag, msg)` |

---

## File Organization

```
main/
├── CMakeLists.txt                        # SRCS main.cpp, REQUIRES app_core
└── main.cpp                              # Composition root — wires all components
components/
└── app_core/                             # Shared component: all production code
    ├── CMakeLists.txt                    # Lists every production .cpp in SRCS; INCLUDE_DIRS "."
    ├── Kconfig.projbuild                 # Kconfig options used by production code
    ├── app/
    │   ├── app.hpp                       # Application orchestrator declaration
    │   └── app.cpp                       # App implementation
    ├── common/                           # Shared contracts with several implementations
    │   ├── queue.hpp                     # QueueIf<T> template interface
    │   ├── task_runner.hpp               # TaskRunner interface
    │   └── commands.hpp                  # std::variant command/response types
    ├── logger/
    │   ├── logger.hpp                    # Free-function logging declarations
    │   └── logger.cpp                    # Only file allowed to include <esp_log.h>
    └── foo/                              # One folder per module
        ├── foo_if.hpp                    # Pure abstract interface
        ├── foo.hpp                       # Concrete implementation header
        └── foo.cpp                       # Implementation (ESP-IDF calls here only)
```

Rules:
- **Production code goes in `components/app_core`**, never in `main/` — `main/` holds only the composition
  root, so a second app (the on-target test app) can build the same code (ADR 0001)
- **One folder per module** (ADR 0003): `foo/foo_if.hpp`, `foo/foo.hpp`, `foo/foo.cpp`, all `snake_case`
- **An interface lives in the folder of the module that implements it**, even when named for its role
  (`sensor_manager/sensor_data_if.hpp`)
- **Shared contracts** that several modules implement or pass around go in `common/`, never in a module folder
- **One class per file** — no exceptions
- Includes name the module folder: `#include "foo/foo_if.hpp"`, `#include "common/queue.hpp"`
- **Include another module's interface, never its concrete header.** Everything in `components/app_core` is on
  one include path, so the build cannot stop `#include "foo/foo.hpp"` where `foo/foo_if.hpp` is meant;
  `./scripts/checks/check_interface_includes.py` does, and the `Interface includes` PR check runs it. A file may
  include:
  - any `<module>/*_if.hpp`, and anything in `common/`;
  - any header of its own module: the files in its folder, and its host or on-target test, named
    `<module>_tests.cpp`;
  - any header of a module with no interface, a free-function API such as `logger/logger.hpp`;
  - anything, when it is `main/main.cpp`, the composition root.
- Header and source file names mirror each other exactly

### Scripts

The host scripts sit in `scripts/`, one folder per kind of job:

| Folder             | Holds                                                                         |
| ------------------ | ----------------------------------------------------------------------------- |
| `scripts/checks/`  | what the PR checks and the commit hook run: `check_*`, lint, format, secrets  |
| `scripts/release/` | the release build and its ZIP, the version check, the Secure Boot signing key |
| `scripts/dev/`     | tools for the work: board, code navigation, backtraces, datasheets, the image |
| `scripts/setup/`   | setting up a new project: the host check, the identity, the template strip    |

`scripts/run_all_tests.sh` stays at the top, since it runs every test tier. A new script goes in the folder of
its job. A script finds the repository root two folders up (`Path(__file__).resolve().parents[2]`), and
imports a script from another folder by putting that folder on `sys.path`, as
`scripts/setup/project_identity.py` does for `scripts/release/check_release_version.py`. The tests of all the
scripts stay together in `tests/scripts/`.

---

## Include Guards

Always use include guards (not `#pragma once`):

```cpp
#ifndef COMPONENTS_APP_CORE_MY_COMPONENT_MY_COMPONENT_HPP_
#define COMPONENTS_APP_CORE_MY_COMPONENT_MY_COMPONENT_HPP_

// ... content ...

#endif // COMPONENTS_APP_CORE_MY_COMPONENT_MY_COMPONENT_HPP_
```

The guard name reflects the full path from the repo root, with `/` replaced by `_` and all uppercase.

---

## Formatting

`.clang-format` decides the layout and include order of C and C++, and `ruff.toml` the layout of Python
(`ruff format` with its default settings and a line length of 110); nobody formats by hand. A Claude Code
hook formats each C, C++ and Python file an agent edits, and the pre-commit hook and the `Format` PR check
refuse unformatted files. To format everything: `./scripts/checks/check_format.sh --fix`.

The formatter does not wrap a string or a comment that is too long. A Python line over 110 characters that it
leaves is still refused: the `Lint` check (`./scripts/checks/lint.sh`, rule `E501`) fails it. Shorten such a line by
hand.

### No Emojis

No emojis anywhere in the repository: code, comments, log and script output, docs, commit messages and PR
text. Write the word instead (`Error:`, `PASSED`, `WARNING`). Plain text survives every terminal, CI log
and grep.

No box-drawing separator lines (`─`, `═`) either. A file's description in C and C++ is a Doxygen block
(`/** @file @brief ... */`); a section comment in shell, CMake and Python is `# --- Title ---`. Directory
trees in docs are fine.

---

## Class Structure Order

```cpp
class MyClass : public MyIf
{
public:
    // 1. Constructor(s)
    explicit MyClass(std::shared_ptr<DepIf> dep);

    // 2. Rule of Five
    MyClass(const MyClass &) = delete;
    MyClass &operator=(const MyClass &) = delete;
    MyClass(MyClass &&) = delete;
    MyClass &operator=(MyClass &&) = delete;
    ~MyClass() override = default;

    // 3. Public interface methods (override keyword required)
    void doThing() override;
    int  getValue() const override;

private:
    // 4. TAG first
    static constexpr std::string_view TAG = "MyClass";
    // 5. Constants
    static constexpr uint32_t TIMEOUT_MS = 3000;
    // 6. Member variables (m_ prefix)
    std::shared_ptr<DepIf> m_dep;
};
```

---

## Git Conventions

### Conventional Commits

Format: `<type>(<scope>): <Subject>`

The subject starts with a capital letter, is an imperative or a short noun phrase, and has no trailing period.
Pull requests are squash-merged, so the PR title is the commit subject on `main`: it follows this rule and is
at most 72 characters, not counting the ` (#NN)` that GitHub appends on merge. `CONTRIBUTING.md`, "Commit
Messages", states the same rule.

| Type | When to use |
|---|---|
| `feat` | New feature or capability |
| `fix` | Bug fix |
| `refactor` | Code change with no functional change |
| `test` | Adding or updating tests |
| `docs` | Documentation only |
| `build` | Build system or dependency changes |
| `ci` | CI/CD changes |
| `chore` | Housekeeping (gitignore, formatting, etc.) |

Examples:
```
feat(spi): Add DMA transfer support
fix(health): Handle NXP timeout correctly
test(gpio): Host unit tests for the interrupt handler
build(cmake): Add new component to SRCS list
```

### Branch Naming

Format: `<type>/<short-description>` (lowercase, hyphens, max 40 chars)

Examples: `feature/spi-dma-support`, `bugfix/health-timeout`, `release/v1.2.0`

Types: `feature/`, `bugfix/`, `release/`, `hotfix/`

### PR Process

- 1 approval required before merge
- Self-review the diff before requesting review
- Address all review comments before merge
- One logical change per PR
