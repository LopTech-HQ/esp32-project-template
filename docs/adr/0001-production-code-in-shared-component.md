# Production code lives in a shared component; `main` is only the composition root

Production sources and headers move out of `main/` into a shared ESP-IDF component (`components/app_core`),
and `main/` keeps only `main.cpp`. ESP-IDF gives each app its own `main` component, so code that stays in
`main/` cannot be built into a second app such as the on-target test app; a shared component can, and its
Kconfig options and `REQUIRES` travel with it.

## Considered options

-   **Shared source list** included by both apps: keeps today's layout, but every app still compiles its own
    copy of the sources and dependencies have to be repeated in each app.
-   **Test app lists production files by path**: the quickest start, but the list drifts from
    `main/CMakeLists.txt` and new files are easy to miss.

## Consequences

Host test paths, `/generate-component`, `/scaffold-project` and the `CLAUDE.md` rule about listing every
`.cpp` in `main/CMakeLists.txt` change to point at the shared component.
