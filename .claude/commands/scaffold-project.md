# Scaffold Project

Generate the complete project scaffold from the approved Phase 2 architecture.

## Steps

1. Read ALL docs/skills/*.md files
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
- `tests/host/CMakeLists.txt` — one `add_logic_test()` or `add_unit_test()` call per test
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
