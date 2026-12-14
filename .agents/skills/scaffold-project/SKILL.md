---
name: scaffold-project
description: "Generate the complete project scaffold from the approved architecture, with its interfaces, modules, host tests, composition root and CMake lists. Started only by the user."
disable-model-invocation: true
---

# Scaffold Project

Generate the complete project scaffold from the approved Phase 2 architecture.

## Steps

<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
First, strip the template's example code: run `./scripts/strip_template_examples.py`, then commit the staged
result as `chore: Strip the template examples`. It refuses a tree with uncommitted changes.

<!-- TEMPLATE-EXAMPLE-END strip -->
1. Read ALL docs/standards/*.md files
2. Ask user to confirm/paste the approved architecture

## Files to Generate

All production code goes in the shared `components/app_core` component; `main/` keeps only `main.cpp`.

For each interface:
- `components/app_core/<name>/<name>_if.hpp`

For each component:
- `components/app_core/<name>/<name>.hpp`
- `components/app_core/<name>/<name>.cpp`
- `tests/host/<name>_tests.cpp`

Always update:
- `main/main.cpp` — full composition root wiring
- `components/app_core/app/app.hpp` — constructor params for all top-level components
- `components/app_core/app/app.cpp` — init() and run() implementations
- `components/app_core/CMakeLists.txt` — SRCS list
- `tests/host/CMakeLists.txt` — one `add_host_test()` call per test
- `components/app_core/common/commands.hpp` — if queued messaging needed

## Quality Checklist

Before writing files:
- [ ] No ESP-IDF headers in `*_if.hpp` or module `.hpp` headers
- [ ] Rule of Five on every concrete class
- [ ] TAG on every class
- [ ] m_ prefix on all members
- [ ] All interface methods pure virtual
- [ ] Include guards on all headers
- [ ] At least 2 test cases per component
- [ ] CMakeLists files updated with all new files
