# One folder per module inside `app_core`

Each module in `components/app_core` gets one folder holding its interface, implementation header and source
(`sensor_manager/sensor_manager_if.hpp`, `sensor_manager.hpp`, `sensor_manager.cpp`). Contracts that several
modules implement or pass around, such as `QueueIf<T>`, `TaskRunner` and the command types, go in `common/`.
The component root is the include directory, so includes name the module: `#include "logger/logger.hpp"`.

Everything about one module sits in one place, so it is easy to find, review, move to another project or split
into its own ESP-IDF component later. The old split into `component_interfaces/` and `components/` enforced
nothing: the rule that headers never include ESP-IDF applies per file either way.

## Considered options

-   **Keep `component_interfaces/` and `components/`**: interfaces listed together, but one module is spread
    over three folders, and the split hides which interface belongs to which implementation.
-   **Per module, with `include/` and `src/` kept apart**: the usual ESP-IDF public/private split, but two
    places to look per module, and `app_core` is an app component with no outside users to hide sources from.
-   **One ESP-IDF component per module**: the strongest boundaries, with dependencies stated in
    `REQUIRES`, but much more CMake per module, and it reverses ADR 0001's single shared component. A module
    can still become its own component later: its files move one level down (`components/logger/logger/`)
    and include lines stay the same.

## Consequences

-   Include lines and include guards name the module folder.
-   `QueueIf<T>` and `TaskRunner` moved from the host test utilities into `common/`; `tests/host/utils` keeps
    only host implementations of them.
