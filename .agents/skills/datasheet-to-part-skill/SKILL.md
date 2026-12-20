---
name: datasheet-to-part-skill
description: "Turn a part's datasheet, and its errata, into a part skill for this project: what the firmware uses and its traps, with registers, init sequence, timing and errata under references/, every fact cited with its PDF page, table and a verbatim quote, and proved by scripts/dev/datasheet.py. Use before writing or changing a driver for a part, or when asked to read a datasheet into the project."
---

# Datasheet to Part Skill

Turns the datasheet of a part the firmware drives into a part skill, `.agents/skills/part-<name>/`, that
agents read before driver work. The rule it follows is the datasheet rule of `docs/standards/new-project.md`:
facts are cited, never assumed. `./scripts/dev/datasheet.py check` proves every cited fact against the PDF.

## The rule

- **Every fact is cited.** A register, a bit, a timing value, a limit, a step of a sequence: each one is an
  entry in `references/facts.json` with the PDF page as a PDF viewer counts it (from 1, not the number
  printed on the page), the table, figure or section, and a verbatim quote of the source text.
- **Nothing is filled in.** A value the datasheet does not give is written as "not in the datasheet", with
  an open question, never taken from memory, from a similar part or from a driver found online.
- **Errata win.** A fact the errata change is cited twice: the datasheet fact, and the errata fact that
  overrides it. The part skill states the errata value.
- **Figures are read by a person.** A value read off a graph or a timing diagram cannot be matched as text:
  it becomes a figure fact, which the check lists for a person to confirm against the PDF.

## Tools

`./scripts/dev/datasheet.py` reads PDFs with pdftotext, which the dev image has, so run it there: from the
host, as `docs/standards/definition-of-done.md`, "Where the Commands Run", shows. Without pdftotext it stops
and says where to run. pdftotext reads a scanned page as empty, and may show a character it cannot read as
U+FFFD.

**Encrypted PDFs.** An encrypted datasheet works when it opens without a password, the way most vendors
encrypt them: an empty user password, RC4 or AES, with an owner password that only limits printing or
copying. The script reads it as it is, and the source pin stays on the vendor's file: no decrypted copy,
no second checksum. A PDF that asks for a password to open does not work: the script stops with exit 2
and says so. Tell the user that such a datasheet cannot be a source, and do not work around it with a
decrypted copy or another tool's text: the check would then prove the quotes against a file the source pin
does not name.

## 1. Get the sources

Ask for the datasheet and its errata (silicon errata, or the datasheet's own errata sheet), or find them on
the vendor's site. Take the newest revision unless the user names one. For each PDF, note:

- the URL it came from, and its revision as the document states it (`Rev. 1.4, 2026-03`);
- its SHA-256: `sha256sum <file>`.

A PDF pdftotext cannot read (step 3 shows it: an error, or empty pages) stops the work: tell the user and
ask for another copy.

## 2. Make the folder

```text
.agents/skills/part-<name>/
    SKILL.md                what the firmware uses and its traps, with citations
    references/
        facts.json          the sources' pins, the facts, the open questions
        registers.md        register map: address, reset value, access, bit fields
        init.md             power-up and init sequence, step by step, with delays
        timing.md           timing and electrical limits the firmware depends on
        errata.md           each erratum that touches the firmware, with its workaround
    source/
        datasheet.pdf       the PDFs, and their text (step 3)
        datasheet.txt
```

`<name>` is the part number in lower case: `part-xs100` for a part numbered XS100. Make its link from the
repo root, as for every skill: `ln -s ../../.agents/skills/part-<name> .claude/skills/part-<name>`.

**The PDFs and their text are committed only in a private repo.** They are the vendor's documents. In a
public repo, add `.agents/skills/part-*/source/` to `.gitignore` before the first commit; the source pins
let anyone download the same files.

## 3. Convert the PDF to text, once

```bash
./scripts/dev/datasheet.py text .agents/skills/part-<name>/source/datasheet.pdf \
    > .agents/skills/part-<name>/source/datasheet.txt
```

The same for the errata. Each page starts with a `[page N]` line, the page as a PDF viewer counts it. Work
from this text: search it, read it, copy quotes from it. The check reads the PDF the same way, so a quote
copied from the text is found.

Look at the PDF itself only for what the text cannot give: figures, and the places where the text shows
the replacement character � (U+FFFD), a character pdftotext could not read. A minus sign lost that way
turns "-40" into "40", so the check refuses a quote that holds a U+FFFD or starts or ends next to one: read
the value off the PDF page and make it a figure fact.

## 4. Read what the firmware needs

Go through the datasheet with this list. Each item ends up in the part skill, or as an open question:

| Item                  | What to find                                                                     |
| --------------------- | -------------------------------------------------------------------------------- |
| Identity              | Part number, variants, how firmware tells them apart (an ID register, its value) |
| Electrical limits     | Supply range, absolute maximum ratings, logic levels, current per mode           |
| Power-up and reset    | Supply order, time to the first access, reset pin or soft reset, its delay       |
| Bus                   | SPI mode and highest clock, I2C address and its pin, speed modes, UART settings  |
| Bus timing            | Setup, hold, chip select and clock stretching times the driver respects          |
| Register map          | Address, size, reset value, access (read, write, read-clear), bit fields         |
| Reserved bits         | What to write to them, and which registers need read-modify-write                |
| Init sequence         | The steps in order, with each delay and each value written                       |
| Modes                 | Operating modes, how to enter and leave each, the time a change takes            |
| Data format           | Byte order, sign, scaling, conversion formulas and units, compensation           |
| Interrupts and status | What raises each interrupt, how to clear it, which status bits latch             |
| Conversion and timing | Conversion times, output data rates, timeouts, auto-increment                    |
| Errata                | Each erratum the firmware can hit, the revisions it affects, its workaround      |

The part skill's `SKILL.md` stays short: what the firmware uses (the bus, the init, the reads) and the traps,
the facts a driver gets wrong without them. The detail goes under `references/`, and `SKILL.md` says which
file holds what. Its frontmatter has the folder's name as `name`, and a `description` that says which part
it is and to use it for driver work on that part.

## 5. Write the facts

`references/facts.json`:

```json
{
  "sources": [
    {"id": "datasheet", "type": "datasheet", "title": "XS100 datasheet",
     "url": "https://vendor.example/xs100.pdf", "revision": "Rev. 1.24, 2024-02",
     "sha256": "<sha256sum of the PDF>", "pdf": "source/datasheet.pdf"},
    {"id": "errata", "type": "errata", "title": "XS100 errata",
     "url": "https://vendor.example/xs100-errata.pdf", "revision": "Rev. A",
     "sha256": "<sha256sum of the PDF>", "pdf": "source/errata.pdf"}
  ],
  "facts": [
    {"id": "chip-id", "source": "datasheet", "page": 27, "where": "Table 18: Memory map",
     "quote": "chip_id[7:0] 0x60"},
    {"id": "chip-id-rev-b", "source": "errata", "page": 2, "where": "Erratum 3",
     "quote": "reads 0x61 on revision B", "overrides": "chip-id"},
    {"id": "startup-time", "source": "datasheet", "page": 12, "where": "Figure 4: Power-on timing",
     "kind": "figure", "reading": "2 ms from VDD at 90 % to the first access, on the time axis"}
  ],
  "open_questions": [
    {"id": "spi-max-clock", "question": "What is the highest SPI clock in the 1.8 V range?",
     "searched": "Section 6, Table 22 and the errata"}
  ]
}
```

- `id`: letters, digits, `.`, `_` and `-`; one per fact or open question.
- `quote`: the source text, copied from the text of step 3. It is matched as whole words and whole
  numbers, a minus sign kept with its number, each run of whitespace as one space, so a quote may run
  across lines and table cells; dashes and quote marks match their plain forms. Quote enough to carry the
  value and what it belongs to, from one page: a fact that spans two pages gets a fact per page. A table
  reads cell by cell, so a row's value may sit between two lines of its description: copy the run as the
  text shows it, not as the PDF looks.
- `kind: "figure"` with a `reading` (what was read, and where on the figure) in place of `quote`.
- `overrides` on every errata fact: the id of the datasheet fact it corrects, or `false` when the datasheet
  has no fact on it.

In the Markdown, each fact carries its citation where it is stated, and each value the datasheet lacks its
open question, in the same paragraph, list item or table row. A datasheet fact the errata correct is cited
with its errata fact beside it:

```markdown
- `chip_id` (0xD0) reads 0x60 [fact:chip-id], but 0x61 on revision B silicon [fact:chip-id-rev-b].
- Wait 2 ms after power-up before the first access [fact:startup-time].
- The highest SPI clock at 1.8 V: not in the datasheet [open:spi-max-clock].
```

## 6. Check it

```bash
./scripts/dev/datasheet.py check .agents/skills/part-<name>
```

In a public repo, where `source/` is not committed, download the PDFs and name them:
`--pdf datasheet=<file> --pdf errata=<file>`. The `Part skills` pull request check runs it on every part
skill whose PDFs are committed, and lists the others as not checked, so a public repo's proof is this run.
Fix every problem it reports and run it again until it passes.
A quote not found on its page is never "fixed" by changing the quote to something the page has: read the
page again, and correct the fact.

Then run the skill checks every skill passes: `./scripts/checks/check_skill_links.py`, and
`./scripts/checks/check_skill_frontmatter.py` in ESP-IDF's environment
(`docs/standards/definition-of-done.md`, "Where the Commands Run").

## 7. Report

Show the user:

- the part skill's files, and the check's output;
- the figure facts the check listed, for them to confirm against the PDF;
- the open questions. Each also goes to the tracker: on the new project's map while requirements are
  charted (`docs/standards/new-project.md`), or as an issue labelled `needs-triage`
  (`docs/agents/issue-tracker.md`).

The user decides when it is committed.
