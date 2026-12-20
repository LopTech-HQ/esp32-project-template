#!/usr/bin/env python3
"""A part's datasheet as text, page by page, and the check that proves a part skill's facts against it.

A part skill (.agents/skills/part-<name>/, made with the datasheet-to-part-skill skill) states what the
firmware needs from a part's datasheet. Every fact it states cites an entry of its references/facts.json, and
every entry names the PDF page, the table, figure or section, and a verbatim quote. This script checks that.

    ./scripts/dev/datasheet.py text <pdf> > <pdf>.txt
        Prints the text of every page under a "[page N]" line, N the page as a PDF viewer counts it, from 1.
        The datasheet is converted once, and the work goes on from that text. A character pdftotext cannot
        read may show as U+FFFD.

    ./scripts/dev/datasheet.py check .agents/skills/part-<name> [--pdf <source>=<file>]...
        Checks the part skill. Each source's PDF is the file its pin names, relative to the part skill's
        folder (committed in a private repo only), or the file --pdf gives (a public repo downloads it).

references/facts.json holds three lists:

    sources         {id, type: datasheet or errata, title, url, revision, sha256, pdf}
    facts           {id, source, page, where, quote}; kind "figure" with a reading in place of the quote for
                    a value read from a figure; overrides, on an errata fact, the id of the datasheet fact it
                    corrects, or false when it corrects none
    open_questions  {id, question, searched}: a value the datasheet does not give

The Markdown of the part skill (SKILL.md, references/**/*.md) cites them as [fact:<id>] and [open:<id>].

The check fails, naming the entry and the problem, when:

- a source's pin has no url, revision, sha256 or pdf, its type is neither datasheet nor errata, its PDF is
  not there, the PDF's SHA-256 is not the pin's, or the PDF cannot be read;
- a fact has no page, a page its PDF does not have, no where, an unknown source or kind, no quote, a quote
  not found on its page (it names the page that has it), a quote with U+FFFD in it, or a quote whose only
  places on the page start or end next to a U+FFFD (a lost minus sign must not make "40" look right);
- a figure fact has no reading, an errata fact names no datasheet fact, or another fact overrides one;
- an open question has no question or does not say where the datasheet was searched;
- an id is missing, is not letters, digits, ".", "_" and "-", or two entries share it;
- the Markdown has a citation with an empty id or a space in it, cites an id facts.json does not have,
  writes "not in the datasheet" with no [open:<id>] in the same item (a paragraph, a list item with its
  wrapped lines, a table row), or cites a datasheet fact the errata correct with none of its errata facts
  in the same item.

Quotes are matched as whole words, each run of whitespace (a line break too) as one space, Unicode
compatibility forms folded (ligatures, full-width forms), and dashes and quote marks in their plain forms:
"12" does not match "1 2", and "0x6" does not match "0x60". A minus sign stays with its number: "40" does
not match "-40", and "-40" does not match the dash of "0 -40", though "3.6" matches in "1.71-3.6". Figure
facts cannot be matched as text: the check lists them for a person to check by the PDF, with the open
questions, and passes.

pdftotext, from poppler-utils, reads the PDFs, so the script runs in the dev image, which has it, with the
image's python3 and its standard library (docs/standards/definition-of-done.md, "Where the Commands Run").
pdftotext reads a PDF encrypted with an empty user password (RC4 or AES), as vendors encrypt datasheets to
limit printing or copying, so the source pin stays on the vendor's file. A PDF that needs a password to
open stops the script with exit 2: it takes no password. A scanned page has no text: make the facts read
from it figure facts. The text of a PDF comes from one function, extract_pages.

Exit code: 0 when the text is printed or the check passes, 1 when the check fails (a pinned PDF that
pdftotext cannot read among the reasons), 2 when pdftotext is missing, the text command cannot read its
PDF, a PDF needs a password to open, a file cannot be opened, facts.json is not JSON of the right shape, a
Markdown file is not UTF-8, or --pdf is not SOURCE=FILE for a source.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

# --- Text of a PDF ---

UNREADABLE = "\ufffd"
PDFTOTEXT_TIMEOUT_S = 300


class PdfError(Exception):
    """A PDF pdftotext cannot read."""


class PasswordError(Exception):
    """A PDF that needs a password to open. The script takes none, so this stops a run (exit 2)."""


def extract_pages(data):
    """The text of each page of the PDF file whose bytes are data, in page order, or PdfError.

    The one place the commands read a PDF. pdftotext (poppler) does the reading: it ends each page with a
    form feed. A missing pdftotext is an OSError that names the dev image, which has it; a PDF that needs a
    password to open is PasswordError."""
    if b"%PDF-" not in data[:1024]:
        raise PdfError(
            "not a PDF: no %PDF- header in its first 1024 bytes (a failed download is often an HTML page)"
        )
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "source.pdf"
        path.write_bytes(data)
        try:
            result = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", str(path), "-"],
                capture_output=True,
                timeout=PDFTOTEXT_TIMEOUT_S,
            )
        except FileNotFoundError:
            raise OSError(
                "pdftotext not found: run this in the dev image, which has it "
                '(docs/standards/definition-of-done.md, "Where the Commands Run")'
            ) from None
        except subprocess.TimeoutExpired:
            raise PdfError(f"pdftotext did not finish in {PDFTOTEXT_TIMEOUT_S} s") from None
    if result.returncode != 0:
        # pdftotext reports a broken file line by line as it reads; its last line says why it stopped.
        lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
        if lines and "Incorrect password" in lines[-1]:
            raise PasswordError(
                "the PDF needs a password to open, and the script takes none: a source must open without one"
            )
        reason = lines[-1] if lines else f"exit code {result.returncode}"
        raise PdfError(f"pdftotext cannot read it: {reason}")
    pages = result.stdout.decode("utf-8", "replace").split("\f")
    return [page.rstrip("\n") for page in pages[:-1]]


def format_pages(texts):
    return "".join(f"[page {number}]\n{text}\n\n" for number, text in enumerate(texts, start=1))


# --- Checking a part skill ---


SOURCE_TYPES = ("datasheet", "errata")
FACTS_FILE = "references/facts.json"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# A citation in a part skill's Markdown, [fact:<id>] or [open:<id>], as written: the id may be empty or
# hold spaces, which the check reports.
CITATION = re.compile(r"\[(fact|open):([^\]]*)\]")
NOT_IN_DATASHEET = re.compile(r"not\s+in\s+the\s+datasheet", re.IGNORECASE)
# A line that starts an item of its own in Markdown: a list item, a table row, a heading, a code fence.
ITEM_START = re.compile(r"^\s*([-*+]\s|\d+[.)]\s|\||#|```|~~~)")


# What to do with a value next to a character the script cannot read.
READ_IT_OFF_THE_PAGE = "read that place on the PDF page and make the fact a figure fact"


def label(entry, key, number):
    """How a message names an entry: its id, or its place in its list when it has no usable id."""
    entry_id = entry.get("id")
    return entry_id if isinstance(entry_id, str) and ID.fullmatch(entry_id) else f"{key} entry {number}"


def markdown_items(text):
    """The items of a Markdown text, each a list of (line number, line): a paragraph, a list item with its
    wrapped lines, a table row, a heading. A blank line ends an item."""
    items, item = [], []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or ITEM_START.match(line):
            if item:
                items.append(item)
            item = [(number, line)] if line.strip() else []
        else:
            item.append((number, line))
    if item:
        items.append(item)
    return items


def line_of(item, offset):
    """The line number of the character at offset in an item's lines joined with one space each."""
    for number, line in item:
        if offset <= len(line):
            return number
        offset -= len(line) + 1
    return item[-1][0]


def plural(count, word):
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def ids(entries):
    """The ids of the entries that have a string id."""
    return {entry["id"] for entry in entries if isinstance(entry.get("id"), str)}


def is_text(value):
    """True for a string with more than whitespace in it."""
    return isinstance(value, str) and bool(value.strip())


# Dashes and quote marks fold to the plain forms a person types: hyphen, minus sign, en and em dash to "-",
# curly single and double quotes to ' and ".
PLAIN_FORMS = str.maketrans(
    {
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"),
        **dict.fromkeys("\u2018\u2019\u201a\u201b", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u201f", '"'),
    }
)


def normalized(text):
    """Text as quotes are matched: Unicode compatibility forms folded, dashes and quote marks in their plain
    forms, each run of whitespace (a line break too) one space."""
    return " ".join(unicodedata.normalize("NFKC", text).translate(PLAIN_FORMS).split())


def occurrences(text, part):
    """The start of every place part occurs in text as whole words and whole numbers.

    A quote that starts or ends with a letter or digit does not match inside a longer word or number ("0x6"
    is not in "0x60"). A sign is kept with its number: a quote that starts with a number does not match
    right after a minus sign ("40" is not in "-40"), though it does after a dash between two numbers (the
    "3.6" of "1.71-3.6"); a quote that starts with a minus sign does not match a dash after a number (the
    "0 -40" of a range from 0 to 40), though it does after a name that ends in a digit ("A113 -65")."""
    start = text.find(part)
    while start >= 0:
        if whole(text, start, part):
            yield start
        start = text.find(part, start + 1)


# A number at the end of a text: not the digits that end a name (GPIO45, A113), nor a number a full stop ends.
ENDS_IN_A_NUMBER = re.compile(r"(?<![\w.])\d(?:[\d.]*\d)?$")


def whole(text, start, part):
    """True when part, found in text at start, is whole words and whole numbers there (see occurrences)."""
    end = start + len(part)
    if start > 0 and text[start - 1].isalnum() and part[0].isalnum():
        return False
    if end < len(text) and text[end].isalnum() and part[-1].isalnum():
        return False
    before = text[:start]
    if part[0].isdigit() and before.endswith("-") and not before[:-1][-1:].isdigit():
        return False  # the number's own minus sign is left out
    if part[0] == "-" and ENDS_IN_A_NUMBER.search(before.rstrip(" ")):
        return False  # a dash after a number, not a minus sign
    return True


def touches_unreadable(text, start, length):
    """True when the part of text from start, length long, has an unreadable character right before or after
    it, a space between them or not."""
    before = text[max(start - 2, 0) : start].rstrip(" ")[-1:]
    after = text[start + length : start + length + 2].lstrip(" ")[:1]
    return UNREADABLE in (before, after)


class PartSkillCheck:
    """Checks one part skill folder against its pinned PDFs and collects what it finds."""

    def __init__(self, folder, pdf_paths):
        self.folder = folder
        self.pdf_paths = pdf_paths  # {source id: path} given on the command line
        self.problems = []
        self.by_hand = []
        self.matched = 0
        self.pages = {}  # {source id: [normalized page text]}
        self.sources = {}  # {source id: source}
        self.open_questions = []

    def run(self, data):
        sources = data.get("sources", [])
        facts = data.get("facts", [])
        self.open_questions = data.get("open_questions", [])
        self.check_ids([("sources", sources)])
        self.check_ids([("facts", facts), ("open_questions", self.open_questions)])
        self.sources = {source["id"]: source for source in sources if isinstance(source.get("id"), str)}
        if not sources:
            self.problems.append("no sources: pin the datasheet in sources")
        for source in self.sources.values():
            self.check_source(source)
        for number, fact in enumerate(facts, start=1):
            self.check_fact(fact, label(fact, "facts", number))
        datasheet_facts = ids(fact for fact in facts if self.source_of(fact).get("type") == "datasheet")
        for number, fact in enumerate(facts, start=1):
            self.check_overrides(fact, label(fact, "facts", number), datasheet_facts)
        for number, question in enumerate(self.open_questions, start=1):
            self.check_open_question(question, label(question, "open_questions", number))
        self.check_citations(facts)

    def source_of(self, fact):
        """The source a fact names, or an empty dict when it names none of the sources."""
        source = fact.get("source")
        return self.sources.get(source, {}) if isinstance(source, str) else {}

    def check_open_question(self, question, question_id):
        if not is_text(question.get("question")):
            self.problems.append(f"{question_id}: no question")
        if not is_text(question.get("searched")):
            self.problems.append(
                f"{question_id}: no searched: say where the datasheet and errata were searched"
            )

    def check_citations(self, facts):
        """Check the skill's Markdown, item by item (a paragraph, a list item, a table row, a heading).

        Every [fact:<id>] and [open:<id>] names an entry of facts.json. A value written as not in the
        datasheet carries its open question in the same item. A datasheet fact the errata correct is cited
        with an erratum that corrects it."""
        fact_ids, question_ids = ids(facts), ids(self.open_questions)
        corrections = {}  # {datasheet fact id: the errata fact ids that override it}
        for fact in facts:
            if isinstance(fact.get("overrides"), str) and isinstance(fact.get("id"), str):
                corrections.setdefault(fact["overrides"], set()).add(fact["id"])
        files = [self.folder / "SKILL.md"] + sorted((self.folder / "references").rglob("*.md"))
        for path in files:
            if not path.is_file():
                continue
            rel = path.relative_to(self.folder).as_posix()
            try:
                markdown = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                raise ValueError(f"{path}: not UTF-8 text") from None
            for item in markdown_items(markdown):
                text = " ".join(line for _, line in item)
                cited = {
                    (kind, entry_id) for kind, entry_id in CITATION.findall(text) if ID.fullmatch(entry_id)
                }
                for number, line in item:
                    for kind, entry_id in CITATION.findall(line):
                        if not ID.fullmatch(entry_id):
                            self.problems.append(
                                f"{rel}:{number}: [{kind}:{entry_id}] is no citation the "
                                f"check can read: write [{kind}:<id>], with no spaces"
                            )
                        elif entry_id not in (fact_ids if kind == "fact" else question_ids):
                            self.problems.append(
                                f"{rel}:{number}: [{kind}:{entry_id}] is not in {FACTS_FILE}"
                            )
                        elif (
                            kind == "fact"
                            and entry_id in corrections
                            and not any(("fact", erratum) in cited for erratum in corrections[entry_id])
                        ):
                            errata = " or ".join(f"[fact:{e}]" for e in sorted(corrections[entry_id]))
                            self.problems.append(
                                f"{rel}:{number}: [fact:{entry_id}] is corrected by the "
                                f"errata: cite {errata} with it"
                            )
                match = NOT_IN_DATASHEET.search(text)
                if match and not any(kind == "open" for kind, _ in cited):
                    number = line_of(item, match.start())
                    self.problems.append(
                        f'{rel}:{number}: "not in the datasheet" with no [open:<id>] in the '
                        f"same item: add the question to open_questions"
                    )

    def check_ids(self, groups):
        """Every entry has an id a citation can name, and no two entries of the groups share one."""
        seen = set()
        for key, entries in groups:
            for number, entry in enumerate(entries, start=1):
                entry_id = entry.get("id")
                if entry_id is None:
                    self.problems.append(f"{key} entry {number}: no id")
                elif not isinstance(entry_id, str) or not ID.fullmatch(entry_id):
                    self.problems.append(
                        f'{key} entry {number}: id "{entry_id}" is not letters, digits, ".", "_" and "-"'
                    )
                elif entry_id in seen:
                    self.problems.append(f"{entry_id}: two entries have this id; each needs its own")
                else:
                    seen.add(entry_id)

    def check_source(self, source):
        source_id = source.get("id")
        missing = [key for key in ("url", "revision", "sha256", "pdf") if not is_text(source.get(key))]
        for key in missing:
            self.problems.append(f"{source_id}: no {key} in its pin")
        if source.get("type") not in SOURCE_TYPES:
            self.problems.append(f'{source_id}: type "{source.get("type")}" is not datasheet or errata')
        if missing:
            return
        name = source["pdf"]
        path = self.pdf_paths.get(source_id) or self.folder / name
        if source_id in self.pdf_paths:
            name = str(path)
        if not path.is_file():
            self.problems.append(
                f"{source_id}: {name} not found: download {source['revision']} from "
                f"{source['url']}, then pass --pdf {source_id}=<file>"
            )
            return
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != source["sha256"].lower():
            self.problems.append(
                f"{source_id}: checksum mismatch: the pin says {source['sha256']}, {name} is {digest}"
            )
            return
        try:
            self.pages[source_id] = [normalized(text) for text in extract_pages(data)]
        except PdfError as error:
            self.problems.append(f"{source_id}: {name}: {error}")
        except PasswordError as error:
            raise PasswordError(f"{source_id}: {name}: {error}") from None

    def check_fact(self, fact, fact_id):
        kind = fact.get("kind", "text")
        if kind not in ("text", "figure"):
            self.problems.append(f'{fact_id}: kind "{kind}" is not text or figure')
            return
        if not self.source_of(fact):
            self.problems.append(f'{fact_id}: source "{fact.get("source")}" is not in sources')
            return
        page = fact.get("page")
        if type(page) is not int or page < 1:
            self.problems.append(f"{fact_id}: no page: give the PDF page as a PDF viewer counts it, from 1")
            return
        if not is_text(fact.get("where")):
            self.problems.append(f"{fact_id}: no where: name the table, figure or section")
            return
        pages = self.pages.get(fact["source"])
        if pages is None:
            return  # its source failed already
        if page > len(pages):
            self.problems.append(
                f"{fact_id}: page {page} is not in {fact['source']}, which has {plural(len(pages), 'page')}"
            )
            return
        if kind == "figure":
            self.check_figure_fact(fact, fact_id)
        else:
            self.check_text_fact(fact, fact_id, pages)

    def check_overrides(self, fact, fact_id, datasheet_facts):
        """Errata win over the datasheet: an errata fact names the datasheet fact it corrects."""
        source = self.source_of(fact)
        if not source:
            return
        overrides = fact.get("overrides")
        if source.get("type") != "errata":
            if overrides is not None:
                self.problems.append(f"{fact_id}: only an errata fact overrides a datasheet fact")
        elif overrides is False:
            return  # the erratum adds what the datasheet does not say
        elif not is_text(overrides):
            self.problems.append(
                f"{fact_id}: an errata fact needs overrides: the id of the datasheet fact "
                f"it corrects, or false when it corrects none"
            )
        elif overrides not in datasheet_facts:
            self.problems.append(f'{fact_id}: overrides "{overrides}", which is no datasheet fact')

    def check_figure_fact(self, fact, fact_id):
        if not is_text(fact.get("reading")):
            self.problems.append(f"{fact_id}: no reading: say what was read from the figure, and where on it")
            return
        self.by_hand.append(
            f"{fact_id}: {fact['source']} page {fact['page']}, {fact['where']}: {fact['reading']}"
        )

    def check_text_fact(self, fact, fact_id, pages):
        quote = fact.get("quote")
        if not is_text(quote):
            self.problems.append(f"{fact_id}: no quote: copy the source text the fact comes from")
            return
        if UNREADABLE in quote:
            self.problems.append(
                f"{fact_id}: the quote has a character pdftotext could not read (U+FFFD): "
                f"{READ_IT_OFF_THE_PAGE}"
            )
            return
        page, wanted = fact["page"], normalized(quote)
        found = list(occurrences(pages[page - 1], wanted))
        if any(not touches_unreadable(pages[page - 1], start, len(wanted)) for start in found):
            self.matched += 1
            return
        if found:
            self.problems.append(
                f"{fact_id}: the quote on {fact['source']} page {page} starts or ends next "
                f"to a character pdftotext could not read (U+FFFD): {READ_IT_OFF_THE_PAGE}"
            )
            return
        problem = f'{fact_id}: quote not found on {fact["source"]} page {page}: "{quote}"'
        elsewhere = [
            str(number)
            for number, text in enumerate(pages, start=1)
            if next(occurrences(text, wanted), None) is not None
        ]
        if elsewhere:
            problem += f" (it is on page {', '.join(elsewhere)})"
        elif not pages[page - 1].replace(UNREADABLE, ""):
            problem += (
                " (the page has no text pdftotext can read: for a fact read from a figure or a "
                "scanned page, make it a figure fact)"
            )
        self.problems.append(problem)

    def report(self):
        if self.by_hand:
            print("Check by hand, read from a figure:")
            for line in self.by_hand:
                print(f"  {line}")
        if self.open_questions:
            print("Open questions:")
            for number, question in enumerate(self.open_questions, start=1):
                print(
                    f"  {label(question, 'open_questions', number)}: {question.get('question')} "
                    f"(searched: {question.get('searched')})"
                )
        for problem in self.problems:
            print(problem)
        if self.problems:
            print(f"Part skill check FAILED: {plural(len(self.problems), 'problem')}.")
            return 1
        print(
            f"Part skill check PASSED: {plural(self.matched, 'fact')} found on their pages, "
            f"{len(self.by_hand)} to check by hand, {plural(len(self.open_questions), 'open question')}."
        )
        return 0


def read_facts(facts_file):
    """The facts file's contents, after a check of its shape. Raises ValueError with what is wrong."""
    if not facts_file.is_file():
        raise ValueError(
            f"{facts_file} not found: a part skill pins its sources and lists its facts and "
            f"open questions there"
        )
    try:
        data = json.loads(facts_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"{facts_file}: not JSON: line {error.lineno}, column {error.colno}: {error.msg}")
    if not isinstance(data, dict):
        raise ValueError(f"{facts_file}: must be an object with sources, facts and open_questions")
    for key in ("sources", "facts", "open_questions"):
        entries = data.setdefault(key, [])
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            raise ValueError(f"{facts_file}: {key} must be a list of objects")
    return data


# --- Command line ---


def command_text(args):
    try:
        texts = extract_pages(args.pdf.read_bytes())
    except (OSError, PdfError, PasswordError) as error:
        print(f"Error: {args.pdf}: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(format_pages(texts))
    return 0


def command_check(args):
    facts_file = args.folder / FACTS_FILE
    try:
        data = read_facts(facts_file)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    pdf_paths = {}
    for value in args.pdf:
        source_id, equals, path = value.partition("=")
        if not equals:
            print(f"Error: --pdf {value}: write SOURCE=FILE, the id of a source and its PDF", file=sys.stderr)
            return 2
        pdf_paths[source_id] = Path(path)
    unknown = sorted(set(pdf_paths) - ids(data["sources"]))
    if unknown:
        print(f"Error: --pdf {unknown[0]}=: no source has this id in {facts_file}", file=sys.stderr)
        return 2
    check = PartSkillCheck(args.folder, pdf_paths)
    try:
        check.run(data)
    except (OSError, ValueError, PasswordError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return check.report()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    text = commands.add_parser("text", help="print the text of a PDF, page by page")
    text.add_argument("pdf", type=Path)
    check = commands.add_parser("check", help="check a part skill's facts against its PDFs")
    check.add_argument("folder", type=Path, help="the part skill's folder, .agents/skills/part-<name>")
    check.add_argument(
        "--pdf",
        action="append",
        default=[],
        metavar="SOURCE=FILE",
        help="the PDF of a source, where the part skill does not commit it",
    )
    args = parser.parse_args(argv)
    return command_text(args) if args.command == "text" else command_check(args)


if __name__ == "__main__":
    sys.exit(main())
