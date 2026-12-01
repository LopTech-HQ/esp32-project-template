# Unity, not GoogleTest, for host and on-target tests

All tests use Unity, the C test framework that ships with ESP-IDF, on the host and on the target. It suits
embedded work: the on-target test app needs no extra dependency, a test reads the same in every tier, and the
on-target runner relies on Unity's `TEST_CASE` registration and its summary line.

## Considered options

-   **GoogleTest with gmock**: richer C++ matchers, fixtures and generated mocks, but it is not part of
    ESP-IDF. Using it would mean one framework on the host and another on the target, or carrying a port to
    the target.

## Consequences

-   Mocks are hand-written, since there is no gmock (see `CLAUDE.md`).
-   Switching frameworks later means rewriting every test.
