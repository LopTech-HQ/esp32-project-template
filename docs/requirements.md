# Software Requirements

| Field    | Value            |
| -------- | ---------------- |
| Project  | `<project name>` |
| Revision | 1.2              |
| Date     | 2026-12-05       |
| Status   | Draft            |

This is the single source of truth for what the firmware does. Code and this document change together: a
change that is implemented but not reflected here is incomplete (`docs/standards/change-management.md`).

Fill the sections from the `/decompose-requirements` output, then keep them current with every change.

---

## Changelog

Newest row first. For every change that modifies system behaviour, add a row, bump the patch version (1.0 to
1.1, 1.1 to 1.2), and set the Revision and Date fields in the header to match. Issue is the change's ID in the
project's tracker: `#42` on GitHub, a key such as `FW-42` in Linear or Plane.

| Version | Date       | Issue | Summary                                                                                     |
| ------- | ---------- | ----- | ------------------------------------------------------------------------------------------- |
| 1.2     | 2026-12-05 | #11   | Release ZIPs use Espressif's standard flashing files, with no flash script and no `--force` |
| 1.1     | 2026-12-04 | #7    | Release builds encrypt NVS and core dumps, and print nothing on serial                      |
| 1.0     | YYYY-MM-DD | -     | Initial requirements baseline                                                               |

---

## 1. Purpose and Scope

What the device is for, who uses it, and what is out of scope.

## 2. Hardware

ESP32 variant, flash and PSRAM size, peripherals, buses (SPI, I2C, UART, GPIO, CAN), and known constraints
(timing, memory, power, safety).

## 3. Functional Requirements

| ID     | Requirement          |
| ------ | -------------------- |
| FR-001 | The device shall ... |

## 4. Non-Functional Requirements

| ID      | Requirement                                     |
| ------- | ----------------------------------------------- |
| NFR-001 | The system latency for X shall not exceed Y ms. |

## 5. Hardware Abstraction Requirements

One row per peripheral interface.

| ID      | Interface | ESP-IDF APIs wrapped | Methods |
| ------- | --------- | -------------------- | ------- |
| HAL-001 | `XxxIf`   | ...                  | ...     |

## 6. Inter-Task Communication Requirements

| ID      | Queue | Item type | Producer | Consumer |
| ------- | ----- | --------- | -------- | -------- |
| ITC-001 | ...   | ...       | ...      | ...      |

## 7. States and Modes

| State | Description | Entered when |
| ----- | ----------- | ------------ |
| ...   | ...         | ...          |

## 8. Behaviour and Transitions

| From | Event | Guard | To  | Action |
| ---- | ----- | ----- | --- | ------ |
| ...  | ...   | ...   | ... | ...    |

## 9. Diagrams

State machine, sequence and data-flow diagrams, in Mermaid so they stay diffable.

```mermaid
stateDiagram-v2
    [*] --> Init
    Init --> Idle
```

## 10. Components

| Component | Responsibility | Depends on | Used by |
| --------- | -------------- | ---------- | ------- |
| ...       | ...            | ...        | ...     |
