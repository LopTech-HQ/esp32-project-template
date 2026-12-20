# New Project

What a new project's requirements start from: the questions to settle and the documents to gather before the
first ticket. `/new-project` sets up the copy of the template; this checklist is the step after it.

---

## The Flow

1. `/new-project` takes the copy to a build that passes every pull request check.
2. `/wayfinder` charts the requirements as a map of decision tickets on the tracker. The map's destination is
   a filled `docs/requirements.md`, plus the tickets that build it. Its Notes point to this file, so every
   session on the map works through the checklist and the datasheet rule below.
3. When no ticket is left on the map, `/to-spec`, in a session that has read the map, writes the spec from
   its decisions. `/to-tickets` cuts the spec into build tickets with their blocking edges, and
   `/implement-spec` builds them on one branch, each ticket test-first, then reviews the branch. Each ticket
   meets `docs/standards/definition-of-done.md`.

A line for the map's Notes:

```text
Requirements checklist, schematic and datasheets, datasheet rule: docs/standards/new-project.md.
The answers go in docs/requirements.md.
```

---

## The Checklist

Each item ends up in a section of `docs/requirements.md`. An item nobody can answer yet becomes an open
question on the map, never a guess.

| Item                | What to settle                                                                               | Section in `docs/requirements.md`    |
| ------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------ |
| Purpose             | What the device is for, who uses it, and what is out of scope                                | 1. Purpose and Scope                 |
| Chip                | The ESP32 variant, and the module or board it sits on                                        | 2. Hardware                          |
| Flash and PSRAM     | Flash size, PSRAM size and type, and whether each is in the chip's package or on the board   | 2. Hardware                          |
| Peripherals         | Every part the firmware drives: sensors, actuators, displays, radios, memories               | 2. Hardware, 5. Hardware Abstraction |
| Buses               | The bus each part sits on (SPI, I2C, UART, GPIO, CAN), with its pins, speed and address      | 2. Hardware, 5. Hardware Abstraction |
| Constraints         | Timing, memory, power and safety limits, each with a number                                  | 2. Hardware, 4. Non-Functional       |
| External interfaces | What the firmware offers the outside: Wi-Fi REST, BLE GATT, MQTT, UART commands, serial only | 3. Functional                        |
| Queues              | Which task passes what to which: the queue, its item type, the producer and the consumer     | 6. Inter-Task Communication          |

States, behaviour, diagrams and components (sections 7 to 10) follow from these answers, through the map's
tickets and the rules in `docs/standards/architecture-patterns.md`.

`./scripts/dev/board.py info` compares a board's chip, flash size and in-package PSRAM with the build, so
those answers can be checked on the first board that arrives. PSRAM on the board, outside the chip's package,
it does not see.

---

## Schematic and Datasheets

Ask for them at the start, before any requirement about a part is written:

- **The schematic**, or its netlist. It settles the pins, the buses and which parts share them. Early in
  hardware development a description in words is enough to start: pins reach only the `.cpp` files, never the
  interfaces or the business logic.
- **The datasheet of every part the firmware drives**, with its errata. A part whose datasheet is missing
  stays an open question on the map.

---

## Datasheet Facts Are Cited, Never Assumed

Every fact taken from a datasheet, such as a register, a timing value or a limit, says where it came from:

- the PDF page, as a PDF viewer counts it;
- the table, figure or section;
- a verbatim quote of the source text.

A value the datasheet does not give is written as "not in the datasheet", never filled from memory or from a
similar part, and becomes an open question. Errata win over the datasheet, and both are cited. The rule holds
wherever the fact lands: `docs/requirements.md`, a ticket, a comment in the code.

For a part the firmware drives, `/datasheet-to-part-skill` reads its datasheet and errata into a part skill,
`.agents/skills/part-<name>/`, that follows this rule, and `./scripts/dev/datasheet.py check` proves each
quote against the pinned PDF (`docs/agent-usage-guide.md`, "Driver").
