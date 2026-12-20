# Change Management

This document defines how agents MUST handle changes and incremental feature additions to an existing
project. Follow these rules any time you are modifying code that already exists — do NOT scaffold an existing
codebase again as if it were a new project. The change itself is described by its issue: what to build, its
acceptance criteria and what is out of scope.

---

## The Minimal-Change Principle

Every change must be implemented with the smallest possible footprint:

- Prefer adding behavior over changing behavior
- Prefer adding a new method to an interface over changing an existing method signature
- Prefer adding a new component over modifying an existing one that has dependents
- Never rename, move, or restructure existing files unless the issue explicitly requires it
- Never "clean up" or refactor code not touched by the change

Rationale: every line changed is a regression risk. Unrelated edits make code review harder and obscure the
intent of the change.

---

## Read Before Writing

Before making ANY modification, you MUST:

1. Read the affected source files (`.cpp` and `.hpp`) in full
2. Read the interface header(s) for any interface you are about to change
3. Read the existing test file(s) for every component you will modify
4. Identify the composition root wiring in `main/main.cpp` — check if new injection is needed
5. Read the affected sections of `docs/requirements.md` — state/behaviour tables, diagrams, requirement
   statements

Do not infer file contents from filenames. Read them.

---

## When to Change an Interface vs. Add to It vs. Leave It Alone

| Situation                                   | Action                                                            |
| ------------------------------------------- | ----------------------------------------------------------------- |
| New behavior, new callers                   | Add a new method to the interface                                 |
| Existing behavior needs a parameter added   | Add overload; deprecate old signature if needed                   |
| Behavior change that all callers must adopt | Change method, update all call sites and mocks                    |
| Change isolated to one implementation       | Modify the `.cpp` only — leave interface unchanged                |
| New component needed to coordinate behavior | Add a module (`architecture-patterns.md`, "Adding a Module")      |

**Never remove a method from an interface** without first verifying no call sites exist.

---

## Regression Checklist (Before Submitting Changes)

- [ ] All existing tests that were valid still pass (no unintended behavior changes)
- [ ] Any test whose expected behavior changed has been updated with the new expectation and a comment
      explaining why
- [ ] Any test that no longer compiles due to signature changes has been updated
- [ ] No test was deleted, ignored or weakened (its assertions loosened) to make a run pass: a failing test
      is fixed by fixing the code, and a wrong test is corrected as above, not dropped
- [ ] A test is removed only when the behaviour it covers was removed on purpose, and the PR names the
      requirement that was removed; git history keeps the test, so no ignored placeholder stays behind
- [ ] New test cases cover every acceptance criterion of the issue
- [ ] No unrelated files were modified
- [ ] `components/app_core/CMakeLists.txt` SRCS list is updated if any new `.cpp` files were added
- [ ] `tests/host/CMakeLists.txt` is updated if any new test executables were added
- [ ] `main/main.cpp` wiring is updated if new components or dependencies were introduced
- [ ] `docs/requirements.md` updated: a changelog row with the issue ID, the revision header, and every state
      definition, behaviour table, diagram and requirement statement the change touches
- [ ] The rest of the definition of done is met: `docs/standards/definition-of-done.md`

---

## Common Patterns for Behavioral Changes

### Guard Pattern (block behavior in a certain state)

Do not modify the protected component. Instead, have the decision-maker read a new or existing state query:

```cpp
// In PowerManager::shutdown():
if (m_charger->getState() == ChargingState::Charging)
{
    logger::info(TAG, "Shutdown blocked: device is charging.");
    return ShutdownResult::Blocked;
}
// ... existing shutdown logic
```

The `ChargerManagerIf::getState()` method may already exist. Check before adding anything.

### Observer/Callback Pattern (react to state transitions)

If component A needs to react when component B changes state, add a callback registration to B's interface:

```cpp
class ChargerManagerIf
{
public:
    // New method — existing callers are unaffected
    virtual void registerStateChangeCallback(std::function<void(ChargingState)> cb) = 0;
};
```

The existing `getState()` call sites are untouched. Only the new consumer registers a callback.

### Feature Flag Pattern (compile-time or runtime gating)

For changes that need to be toggleable, use Kconfig (compile-time) or NVS (runtime) rather than hardcoding:

```kconfig
config CHARGING_KEEPS_DEVICE_ACTIVE
    bool "Keep device active while charging"
    default y
```

```cpp
#if CONFIG_CHARGING_KEEPS_DEVICE_ACTIVE
    if (m_charger->getState() == ChargingState::Charging) { return ShutdownResult::Blocked; }
#endif
```
