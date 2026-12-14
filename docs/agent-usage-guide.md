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

**New project:**
```
/scaffold-project    ← Generates all code files from an approved architecture
        ↓
/setup-ci            ← One-time CI finalisation
```

Both are skills in `.agents/skills/`, and only you start them: `/scaffold-project` in Claude Code,
`$scaffold-project` in Codex. Everything else runs through the issue workflow in `AGENTS.md`, "Agent skills",
and the rules in `docs/standards/`:

| Situation | Use |
|---|---|
| Requirements and architecture of a new project | The issue workflow |
| A change to an existing project | The issue workflow; the agent reads `docs/standards/change-management.md` first |
| A new module | Ask for it: the agent follows `docs/standards/architecture-patterns.md`, "Adding a Module" |
| Tests missing or stale | Ask for them: the agent picks the tier in `docs/standards/testing-strategy.md`, "Choosing a Test Tier" |

---

## Full Project Scaffold (`/scaffold-project`)

### What the agent generates

Given confirmed architecture, generates ALL files:

```
components/app_core/i2c_bus/i2c_bus_if.hpp
components/app_core/i2c_bus/i2c_bus.hpp
components/app_core/i2c_bus/i2c_bus.cpp
components/app_core/gpio_handler/gpio_handler_if.hpp
components/app_core/gpio_handler/gpio_handler.hpp
components/app_core/gpio_handler/gpio_handler.cpp
components/app_core/sensor_manager/sensor_data_if.hpp
components/app_core/sensor_manager/sensor_manager.hpp
components/app_core/sensor_manager/sensor_manager.cpp
components/app_core/uart_command_handler/uart_handler_if.hpp
components/app_core/uart_command_handler/uart_command_handler.hpp
components/app_core/uart_command_handler/uart_command_handler.cpp
components/app_core/led_controller/led_controller.hpp
components/app_core/led_controller/led_controller.cpp
components/app_core/app/app.hpp       (updated with all deps)
components/app_core/app/app.cpp       (init/run implemented)
components/app_core/CMakeLists.txt    (all sources listed)
main/main.cpp                         (composition root, fully wired)

tests/host/sensor_manager_tests.cpp
tests/host/uart_command_handler_tests.cpp
tests/host/led_controller_tests.cpp
tests/host/CMakeLists.txt  (all test targets)
```

### After scaffold

```bash
idf.py build                          # Should compile clean
./scripts/run_all_tests.sh --host     # Host tests should pass
```

---

## CI Setup (`/setup-ci`)

One-time setup to finalise the CI workflow for your project.

### Example input

```
Project name: TemperatureMonitor
Team: @alice, @bob
ESP-IDF version: v5.5.2
Secure Boot: yes (for production)
Signing key master copy: team password manager (default, no cloud)
```

To keep the master copy in AWS S3 instead, answer with the bucket and region. The skill then turns on the
optional AWS tools; see `docs/cloud-key-storage-aws.md`.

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
