"""Tests for scripts/dev/datasheet.py: the datasheet's text, page by page, and the part skill check.

Every test runs the script at its command line, the way a person or an agent does, on fixtures the test
builds: short PDFs written byte by byte here (no PDF library needed), and part skills that cite them.

The script reads PDFs with pdftotext, which the dev image has. Where pdftotext is missing, as on a host
without poppler-utils, the tests that read a PDF skip, and the runs that end before a PDF is read still run.
The Script tests PR check sets REQUIRE_PDFTOTEXT=1, which turns a missing pdftotext into failures there.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import hashlib
import json
import os
import subprocess
import sys
import shutil
import tempfile
import unittest
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "dev" / "datasheet.py"
# The pages of DATASHEET_PAGES, encrypted with AES-256 and an empty user password, which the standard library
# cannot do: made once with `qpdf --encrypt "" owner 256 -- plain.pdf datasheet-aes256.pdf` (qpdf 11.9.0).
AES_DATASHEET = Path(__file__).resolve().parent / "fixtures" / "datasheet-aes256.pdf"
# REQUIRE_PDFTOTEXT=1, set by the Script tests PR check, turns a missing pdftotext into failures, never skips.
needs_pdftotext = unittest.skipIf(
    shutil.which("pdftotext") is None and os.environ.get("REQUIRE_PDFTOTEXT") != "1",
    "pdftotext is missing: run these in the dev image, which has it",
)


# --- Building PDFs ---


def pdf_string(text):
    """A PDF literal string for text: parentheses and backslashes escaped."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"({escaped})"


def text_ops(lines):
    """A content stream that shows each line under the one before it, in font F1 at 10 points."""
    ops = ["BT /F1 10 Tf 72 720 Td"]
    for number, line in enumerate(lines):
        if number:
            ops.append("0 -14 Td")
        ops.append(f"{pdf_string(line)} Tj")
    ops.append("ET")
    return "\n".join(ops)


def stream(text):
    """An object body: a Flate-compressed stream of text."""
    raw = zlib.compress(text.encode("latin-1"))
    return f"<< /Length {len(raw)} /Filter /FlateDecode >>\nstream\n".encode("latin-1") + raw + b"\nendstream"


def build_pdf(objects):
    """A PDF file of objects ({number: body}), object 1 the catalog, with its xref table."""
    body = {
        number: (text.encode("latin-1") if isinstance(text, str) else text)
        for number, text in objects.items()
    }
    out = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
    offsets = {}
    for number in sorted(body):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode("latin-1") + body[number] + b"\nendobj\n"
    xref = len(out)
    size = max(body) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode("latin-1")
    for number in range(1, size):
        if number in offsets:
            out += f"{offsets[number]:010d} 00000 n \n".encode("latin-1")
        else:
            out += b"0000000000 65535 f \n"
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("latin-1")
    return out


# The padding string of the PDF standard security handler (PDF 1.7, 7.6.3.3).
PASSWORD_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def rc4(key, data):
    """RC4, the cipher of the standard security handler at revision 2."""
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    out, i, j = bytearray(), 0, 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(out)


HELVETICA = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"


def page_objects(contents, content_stream):
    """The objects of a PDF with one page per content stream in contents, every page with Helvetica as /F1:
    1 catalog, 2 page tree, 3 the font, then a page and its content per page, from number 10 on.
    content_stream(number, content) makes the body of content object number."""
    objects = {1: "<< /Type /Catalog /Pages 2 0 R >>", 3: HELVETICA}
    kids = []
    for index, content in enumerate(contents):
        page, body = 10 + 2 * index, 11 + 2 * index
        kids.append(f"{page} 0 R")
        objects[page] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {body} 0 R >>"
        )
        objects[body] = content_stream(body, content)
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    return objects


def pdf_of_pages(contents, extra=None):
    """A PDF with one page per content stream in contents (see page_objects); extra adds objects from
    number 50 on, for a test that needs more."""
    objects = page_objects(contents, lambda number, content: stream(content))
    objects.update(extra or {})
    return build_pdf(objects)


def encrypted_pdf(pages, user=b"", owner=b"owner", permissions=-4):
    """A PDF of pages (each a list of lines), encrypted with the standard security handler, revision 2 (RC4,
    40-bit key), every content stream with its object's key; permissions is /P, everything allowed by
    default. With the default empty user password it is encrypted the way vendors encrypt datasheets: a
    viewer opens it with no password, and the owner password only limits what it may do."""
    file_id = bytes(range(16))
    padded_user = (user + PASSWORD_PAD)[:32]
    owner_key = hashlib.md5((owner + PASSWORD_PAD)[:32]).digest()[:5]
    o_entry = rc4(owner_key, padded_user)
    key = hashlib.md5(
        padded_user + o_entry + permissions.to_bytes(4, "little", signed=True) + file_id
    ).digest()[:5]
    u_entry = rc4(key, PASSWORD_PAD)

    def encrypted_stream(number, content):
        object_key = hashlib.md5(key + number.to_bytes(3, "little") + (0).to_bytes(2, "little")).digest()[:10]
        data = rc4(object_key, zlib.compress(content.encode("latin-1")))
        header = f"<< /Length {len(data)} /Filter /FlateDecode >>\nstream\n".encode("latin-1")
        return header + data + b"\nendstream"

    objects = page_objects([text_ops(lines) for lines in pages], encrypted_stream)
    objects[50] = (
        f"<< /Filter /Standard /V 1 /R 2 /O <{o_entry.hex()}> /U <{u_entry.hex()}> /P {permissions} >>"
    )
    trailer = f"/Encrypt 50 0 R /ID [<{file_id.hex()}> <{file_id.hex()}>]".encode("latin-1")
    return build_pdf(objects).replace(b"/Root 1 0 R >>", b"/Root 1 0 R " + trailer + b" >>")


class ScriptTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_script(self, *args, env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, env=env
        )

    def without_pdftotext(self):
        """An environment whose PATH finds no programs, pdftotext among them."""
        empty = self.tmp / "no-programs"
        empty.mkdir(exist_ok=True)
        return {**os.environ, "PATH": str(empty)}

    def write_pdf(self, data, name="datasheet.pdf"):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def text_of(self, data):
        """Run the text command on a PDF of data and return its result."""
        return self.run_script("text", self.write_pdf(data))


# --- The text command ---


@needs_pdftotext
class TextTests(ScriptTestCase):
    def test_prints_each_page_under_its_number(self):
        result = self.text_of(
            pdf_of_pages([text_ops(["Supply voltage 1.8 V"]), text_ops(["Register map", "WHO_AM_I (0x0F)"])])
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout, "[page 1]\nSupply voltage 1.8 V\n\n[page 2]\nRegister map\nWHO_AM_I (0x0F)\n\n"
        )

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a file with no read permission"
    )
    def test_a_pdf_it_may_not_read_fails_with_a_message(self):
        path = self.write_pdf(pdf_of_pages([text_ops(["Locked"])]))
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        result = self.run_script("text", path)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("Permission denied", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_reads_a_pdf_encrypted_with_an_empty_user_password(self):
        result = self.text_of(encrypted_pdf([["Supply voltage 1.8 V"]]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nSupply voltage 1.8 V\n\n")

    def test_a_pdf_that_needs_a_user_password_fails(self):
        result = self.text_of(encrypted_pdf([["Supply voltage 1.8 V"]], user=b"secret"))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("the PDF needs a password to open, and the script takes none", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_reads_a_pdf_that_forbids_printing_and_copying(self):
        # The owner password's limits: no printing (bit 3) and no copying of text (bit 5) in /P.
        result = self.text_of(encrypted_pdf([["Supply voltage 1.8 V"]], permissions=-4 - 4 - 16))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nSupply voltage 1.8 V\n\n")

    def test_reads_a_pdf_encrypted_with_aes_and_an_empty_user_password(self):
        result = self.run_script("text", AES_DATASHEET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[page 2]\nTable 18: Memory map\nchip_id 0xD0 reads 0x60\n", result.stdout)

    def test_a_file_that_is_no_pdf_fails(self):
        result = self.run_script("text", self.write_pdf(b"<html>Download failed</html>"))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("not a PDF: no %PDF- header in its first 1024 bytes", result.stderr)

    def test_a_pdf_with_no_pages_fails(self):
        result = self.text_of(
            build_pdf({1: "<< /Type /Catalog /Pages 2 0 R >>", 2: "<< /Type /Pages /Kids [] /Count 0 >>"})
        )
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("pdftotext cannot read it: Command Line Error: Wrong page range given", result.stderr)
        self.assertNotIn("\n", result.stderr.rstrip("\n"))

    def test_a_page_with_no_text_keeps_its_number(self):
        # A scanned page or a drawing: the page after it is still page 3.
        result = self.text_of(
            pdf_of_pages([text_ops(["Features"]), "0 0 m 100 100 l S", text_ops(["Pin map"])])
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nFeatures\n\n[page 2]\n\n\n[page 3]\nPin map\n\n")


# --- The check command ---

DATASHEET_PAGES = [
    ["Digital pressure sensor", "Supply voltage VDD 1.71 V to 3.6 V"],
    ["Table 18: Memory map", "chip_id 0xD0 reads 0x60"],
    ["Figure 4: Power-on timing"],
]
ERRATA_PAGES = [["Erratum 1: the chip_id register reads 0x61 on revision B silicon"]]

SKILL_MD = """---
name: part-sensor
description: The pressure sensor: what the firmware uses and its traps.
---

# Pressure Sensor

- VDD is 1.71 V to 3.6 V [fact:vdd-range].
- chip_id reads 0x61 on revision B silicon [fact:chip-id-rev-b], and 0x60 on the others [fact:chip-id].
- Wait 2 ms after power-on before the first read [fact:power-on-delay].
- The highest SPI clock: not in the datasheet [open:spi-max-clock].
"""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def good_facts(datasheet, errata):
    """The facts.json of a part skill that is right in every way, for the PDFs datasheet and errata."""
    return {
        "sources": [
            {
                "id": "datasheet",
                "type": "datasheet",
                "title": "Pressure sensor datasheet",
                "url": "https://example.com/sensor.pdf",
                "revision": "Rev. 1.2, 2026-03",
                "sha256": sha256(datasheet),
                "pdf": "source/datasheet.pdf",
            },
            {
                "id": "errata",
                "type": "errata",
                "title": "Pressure sensor errata",
                "url": "https://example.com/sensor-errata.pdf",
                "revision": "Rev. A",
                "sha256": sha256(errata),
                "pdf": "source/errata.pdf",
            },
        ],
        "facts": [
            {
                "id": "vdd-range",
                "source": "datasheet",
                "page": 1,
                "where": "Section 1, Specification",
                "quote": "Supply voltage VDD 1.71 V to 3.6 V",
            },
            {
                "id": "chip-id",
                "source": "datasheet",
                "page": 2,
                "where": "Table 18: Memory map",
                "quote": "chip_id 0xD0 reads 0x60",
            },
            {
                "id": "chip-id-rev-b",
                "source": "errata",
                "page": 1,
                "where": "Erratum 1",
                "quote": "the chip_id register reads 0x61 on revision B silicon",
                "overrides": "chip-id",
            },
            {
                "id": "power-on-delay",
                "source": "datasheet",
                "page": 3,
                "where": "Figure 4: Power-on timing",
                "kind": "figure",
                "reading": "2 ms from VDD up to the first read, on the figure's time axis",
            },
        ],
        "open_questions": [
            {
                "id": "spi-max-clock",
                "question": "What is the highest SPI clock?",
                "searched": "Section 5, Table 22 and the errata",
            },
        ],
    }


class PartSkillCase(ScriptTestCase):
    """A part skill to check: its folder, its facts, and the check run on it."""

    def setUp(self):
        super().setUp()
        self.datasheet = pdf_of_pages([text_ops(lines) for lines in DATASHEET_PAGES])
        self.errata = pdf_of_pages([text_ops(lines) for lines in ERRATA_PAGES])

    def part_skill(self, facts=None, skill_md=SKILL_MD, references=None, pdfs=True):
        """Write a part skill folder and return it: SKILL.md, references/facts.json (as facts, a dict, or the
        good facts), other reference files ({name: text}), and the PDFs under source/ unless pdfs is False."""
        folder = self.tmp / "part-sensor"
        (folder / "references").mkdir(parents=True)
        (folder / "SKILL.md").write_text(skill_md, encoding="utf-8")
        facts = good_facts(self.datasheet, self.errata) if facts is None else facts
        (folder / "references" / "facts.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
        for name, text in (references or {}).items():
            (folder / "references" / name).write_text(text, encoding="utf-8")
        if pdfs:
            (folder / "source").mkdir()
            (folder / "source" / "datasheet.pdf").write_bytes(self.datasheet)
            (folder / "source" / "errata.pdf").write_bytes(self.errata)
        return folder

    def facts_with(self, change):
        """The good facts, after change(facts) edits them."""
        facts = good_facts(self.datasheet, self.errata)
        change(facts)
        return facts

    def fact(self, facts, fact_id):
        return next(fact for fact in facts["facts"] if fact["id"] == fact_id)

    def check(self, folder, *args):
        return self.run_script("check", folder, *args)

    def assert_fails_with(self, result, message):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message, result.stdout)
        self.assertIn("Part skill check FAILED", result.stdout)


class NoPdfReadTests(PartSkillCase):
    """Runs that end before a PDF is read, so they run where pdftotext is missing too."""

    def test_without_pdftotext_the_text_command_says_where_to_run(self):
        result = self.run_script("text", self.write_pdf(self.datasheet), env=self.without_pdftotext())
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("pdftotext not found: run this in the dev image", result.stderr)

    def test_without_pdftotext_the_check_says_where_to_run(self):
        result = self.run_script("check", self.part_skill(), env=self.without_pdftotext())
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("pdftotext not found: run this in the dev image", result.stderr)

    def test_a_pdf_from_the_command_line_with_no_source_is_an_error(self):
        path = self.write_pdf(self.datasheet)
        result = self.check(self.part_skill(), "--pdf", path)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn(f"--pdf {path}: write SOURCE=FILE, the id of a source and its PDF", result.stderr)

    def test_a_pdf_from_the_command_line_for_no_source_is_an_error(self):
        result = self.check(self.part_skill(), "--pdf", f"manual={self.write_pdf(self.datasheet)}")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("--pdf manual=: no source has this id", result.stderr)

    def test_a_part_skill_with_no_facts_file_is_an_error(self):
        folder = self.part_skill()
        (folder / "references" / "facts.json").unlink()
        result = self.check(folder)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn(
            "references/facts.json not found: a part skill pins its sources and lists its facts "
            "and open questions there",
            result.stderr,
        )

    def test_a_facts_file_that_is_no_json_is_an_error(self):
        folder = self.part_skill()
        (folder / "references" / "facts.json").write_text('{"sources": [}\n', encoding="utf-8")
        result = self.check(folder)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("facts.json: not JSON: line 1", result.stderr)

    def test_a_facts_file_of_the_wrong_shape_is_an_error(self):
        facts = {"sources": {"id": "datasheet"}, "facts": [], "open_questions": []}
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("facts.json: sources must be a list of objects", result.stderr)


@needs_pdftotext
class CheckTests(PartSkillCase):
    def test_a_part_skill_whose_facts_all_hold_passes(self):
        result = self.check(self.part_skill())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(
            "Part skill check PASSED: 3 facts found on their pages, 1 to check by hand, 1 open question.",
            result.stdout,
        )

    def test_lists_the_facts_read_from_figures_for_a_person_to_check(self):
        result = self.check(self.part_skill())
        self.assertIn(
            "Check by hand, read from a figure:\n"
            "  power-on-delay: datasheet page 3, Figure 4: Power-on timing: "
            "2 ms from VDD up to the first read, on the figure's time axis\n",
            result.stdout,
        )

    def test_lists_the_open_questions(self):
        result = self.check(self.part_skill())
        self.assertIn(
            "Open questions:\n  spi-max-clock: What is the highest SPI clock? "
            "(searched: Section 5, Table 22 and the errata)\n",
            result.stdout,
        )

    def test_a_fact_with_no_quote_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").pop("quote"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            "vdd-range: no quote: copy the source text the fact comes from",
        )

    def test_a_quote_that_is_not_on_its_page_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(quote="chip_id 0xD0 reads 0x58"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            'chip-id: quote not found on datasheet page 2: "chip_id 0xD0 reads 0x58"',
        )

    def test_a_quote_on_another_page_fails_naming_that_page(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(page=1))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            'chip-id: quote not found on datasheet page 1: "chip_id 0xD0 reads 0x60" (it is on page 2)',
        )

    def test_a_quote_at_the_very_start_of_another_page_fails_naming_that_page(self):
        # "Table 18: Memory map" is the first text of page 2, at its offset 0.
        def move(facts):
            self.fact(facts, "chip-id").update(page=1, quote="Table 18: Memory map")

        facts = self.facts_with(move)
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            'chip-id: quote not found on datasheet page 1: "Table 18: Memory map" (it is on page 2)',
        )

    def test_a_pdf_whose_checksum_does_not_match_its_pin_fails(self):
        folder = self.part_skill()
        changed = pdf_of_pages([text_ops(lines) for lines in DATASHEET_PAGES + [["Revision history"]]])
        (folder / "source" / "datasheet.pdf").write_bytes(changed)
        self.assert_fails_with(
            self.check(folder),
            f"datasheet: checksum mismatch: the pin says {sha256(self.datasheet)}, "
            f"source/datasheet.pdf is {sha256(changed)}",
        )

    def test_a_fact_with_no_page_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").pop("page"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            "vdd-range: no page: give the PDF page as a PDF viewer counts it, from 1",
        )

    def test_a_page_the_pdf_does_not_have_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(page=9))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), "vdd-range: page 9 is not in datasheet, which has 3 pages"
        )

    def test_a_fact_that_names_no_table_figure_or_section_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(where=""))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), "chip-id: no where: name the table, figure or section"
        )

    def test_a_figure_fact_with_no_reading_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "power-on-delay").pop("reading"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            "power-on-delay: no reading: say what was read from the figure, and where on it",
        )

    def test_a_fact_of_an_unknown_kind_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(kind="table"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), 'chip-id: kind "table" is not text or figure'
        )

    def test_a_fact_from_a_source_that_is_not_pinned_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(source="manual"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), 'chip-id: source "manual" is not in sources'
        )

    def test_two_entries_with_the_same_id_fail(self):
        facts = self.facts_with(
            lambda f: f["open_questions"].append(
                {"id": "chip-id", "question": "Which silicon revision?", "searched": "Section 1"}
            )
        )
        self.assert_fails_with(
            self.check(self.part_skill(facts)), "chip-id: two entries have this id; each needs its own"
        )

    def source(self, facts, source_id):
        return next(source for source in facts["sources"] if source["id"] == source_id)

    def test_a_source_without_its_pin_fails(self):
        def unpin(facts):
            for key in ("url", "revision", "sha256"):
                self.source(facts, "datasheet").pop(key)

        result = self.check(self.part_skill(self.facts_with(unpin)))
        self.assert_fails_with(result, "datasheet: no url in its pin")
        self.assertIn("datasheet: no revision in its pin", result.stdout)
        self.assertIn("datasheet: no sha256 in its pin", result.stdout)

    def test_a_source_of_an_unknown_type_fails(self):
        facts = self.facts_with(lambda f: self.source(f, "errata").update(type="appnote"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), 'errata: type "appnote" is not datasheet or errata'
        )

    def test_a_part_skill_with_no_sources_fails(self):
        facts = {"sources": [], "facts": [], "open_questions": []}
        self.assert_fails_with(
            self.check(self.part_skill(facts, skill_md="# Sensor\n")),
            "no sources: pin the datasheet in sources",
        )

    def test_a_pdf_that_is_not_there_fails_saying_where_to_get_it(self):
        self.assert_fails_with(
            self.check(self.part_skill(pdfs=False)),
            "datasheet: source/datasheet.pdf not found: download Rev. 1.2, 2026-03 from "
            "https://example.com/sensor.pdf, then pass --pdf datasheet=<file>",
        )

    def test_takes_a_pdf_from_the_command_line(self):
        # How a public repo checks: the PDFs are not committed, so they are downloaded and named.
        folder = self.part_skill(pdfs=False)
        result = self.check(
            folder,
            "--pdf",
            f"datasheet={self.write_pdf(self.datasheet)}",
            "--pdf",
            f"errata={self.write_pdf(self.errata, 'errata.pdf')}",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skill check PASSED", result.stdout)

    def test_a_pinned_file_that_is_no_pdf_fails(self):
        folder = self.part_skill()
        (folder / "source" / "errata.pdf").write_bytes(b"<html>Moved</html>")
        moved = sha256(b"<html>Moved</html>")
        facts = self.facts_with(lambda f: self.source(f, "errata").update(sha256=moved))
        (folder / "references" / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
        self.assert_fails_with(
            self.check(folder),
            "errata: source/errata.pdf: not a PDF: no %PDF- header in its first 1024 bytes",
        )

    def test_a_pinned_pdf_that_needs_a_password_is_an_error_naming_its_source(self):
        self.errata = encrypted_pdf(ERRATA_PAGES, user=b"secret")
        result = self.check(self.part_skill())
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn(
            "errata: source/errata.pdf: the PDF needs a password to open, and the script takes none",
            result.stderr,
        )
        self.assertNotIn("Traceback", result.stderr)

    def test_a_datasheet_encrypted_with_an_empty_user_password_passes(self):
        self.datasheet = encrypted_pdf(DATASHEET_PAGES)
        result = self.check(self.part_skill())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skill check PASSED: 3 facts found on their pages", result.stdout)

    def test_a_datasheet_encrypted_with_aes_and_an_empty_user_password_passes(self):
        self.datasheet = AES_DATASHEET.read_bytes()
        result = self.check(self.part_skill())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skill check PASSED: 3 facts found on their pages", result.stdout)

    def test_a_pdf_from_the_command_line_that_does_not_match_fails_naming_that_file(self):
        other = self.write_pdf(self.errata, "downloaded.pdf")
        result = self.check(
            self.part_skill(pdfs=False),
            "--pdf",
            f"datasheet={other}",
            "--pdf",
            f"errata={self.write_pdf(self.errata, 'errata.pdf')}",
        )
        self.assert_fails_with(
            result,
            f"datasheet: checksum mismatch: the pin says "
            f"{sha256(self.datasheet)}, {other} is {sha256(self.errata)}",
        )

    def test_an_errata_fact_that_names_no_datasheet_fact_fails(self):
        # Errata win over the datasheet, and both are cited: the erratum names the fact it corrects.
        facts = self.facts_with(lambda f: self.fact(f, "chip-id-rev-b").pop("overrides"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            "chip-id-rev-b: an errata fact needs overrides: the id of the datasheet fact "
            "it corrects, or false when it corrects none",
        )

    def test_an_errata_fact_that_corrects_no_datasheet_fact_says_so_and_passes(self):
        # An erratum may add a limit the datasheet never states: overrides false says so on purpose.
        facts = self.facts_with(lambda f: self.fact(f, "chip-id-rev-b").update(overrides=False))
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_errata_fact_that_overrides_an_unknown_fact_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id-rev-b").update(overrides="chip-revision"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            'chip-id-rev-b: overrides "chip-revision", which is no datasheet fact',
        )

    def test_a_datasheet_fact_that_overrides_another_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(overrides="chip-id"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), "vdd-range: only an errata fact overrides a datasheet fact"
        )

    def test_a_citation_of_a_fact_that_is_not_there_fails(self):
        skill_md = SKILL_MD + "- Soft reset: write 0xB6 to reset [fact:soft-reset].\n"
        self.assert_fails_with(
            self.check(self.part_skill(skill_md=skill_md)),
            "SKILL.md:12: [fact:soft-reset] is not in references/facts.json",
        )

    def test_a_citation_in_a_reference_file_is_checked_too(self):
        references = {
            "registers.md": "# Registers\n\n- ctrl_meas at 0xF4 [fact:ctrl-meas]\n"
            "- Its reset value: not in the datasheet [open:ctrl-reset]\n"
        }
        result = self.check(self.part_skill(references=references))
        self.assert_fails_with(
            result, "references/registers.md:3: [fact:ctrl-meas] is not in references/facts.json"
        )
        self.assertIn(
            "references/registers.md:4: [open:ctrl-reset] is not in references/facts.json", result.stdout
        )

    def test_a_value_not_in_the_datasheet_with_no_open_question_fails(self):
        skill_md = SKILL_MD + "- The I2C clock stretching limit: Not in the datasheet.\n"
        self.assert_fails_with(
            self.check(self.part_skill(skill_md=skill_md)),
            'SKILL.md:12: "not in the datasheet" with no [open:<id>] in the same item: '
            "add the question to open_questions",
        )

    def test_entries_with_no_id_are_named_by_their_place(self):
        def blank(facts):
            facts["open_questions"][0].pop("id")
            facts["open_questions"][0].pop("question")
            erratum = self.fact(facts, "chip-id-rev-b")
            erratum.pop("id")
            erratum.pop("overrides")

        result = self.check(self.part_skill(self.facts_with(blank), skill_md="# Sensor\n"))
        self.assert_fails_with(result, "open_questions entry 1: no question")
        self.assertIn("facts entry 3: an errata fact needs overrides", result.stdout)
        self.assertIn("  open_questions entry 1: None (searched:", result.stdout)
        self.assertNotIn("None:", result.stdout)

    def test_an_open_question_with_no_question_or_no_search_fails(self):
        def blank(facts):
            facts["open_questions"][0].pop("question")
            facts["open_questions"][0].pop("searched")

        result = self.check(self.part_skill(self.facts_with(blank)))
        self.assert_fails_with(result, "spi-max-clock: no question")
        self.assertIn(
            "spi-max-clock: no searched: say where the datasheet and errata were searched", result.stdout
        )

    def test_a_quote_on_a_page_with_no_readable_text_fails_saying_why(self):
        # A scanned page or a drawing: lines and images, no text.
        self.datasheet = pdf_of_pages(["0 0 m 100 100 l S"] * 3)
        self.assert_fails_with(
            self.check(self.part_skill()),
            'vdd-range: quote not found on datasheet page 1: "Supply voltage VDD 1.71 V '
            'to 3.6 V" (the page has no text pdftotext can read: for a fact read '
            "from a figure or a scanned page, make it a figure fact)",
        )

    def test_an_entry_with_no_id_or_an_id_a_citation_cannot_name_fails(self):
        def break_ids(facts):
            self.fact(facts, "chip-id").update(id="chip id")
            self.fact(facts, "vdd-range").pop("id")

        result = self.check(self.part_skill(self.facts_with(break_ids), skill_md="# Sensor\n"))
        self.assert_fails_with(result, "facts entry 1: no id")
        self.assertIn('facts entry 2: id "chip id" is not letters, digits, ".", "_" and "-"', result.stdout)

    def unreadable_minus_datasheet(self, gap=False):
        """A datasheet whose page 1 reads "Range: \ufffd40 to 85 C", or "Range: \ufffd 40 to 85 C" with gap:
        the minus sign is drawn in a font whose ToUnicode map gives U+FFFD for it, and pdftotext prints that.
        Td moves from the start of the line: "Range: " is 35 points wide at 10 points, the minus 6."""
        minus = (
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 52 0 R /FirstChar 0 "
            "/LastChar 0 /Widths [584] >>"
        )
        cmap = (
            "/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
            "1 begincodespacerange <00> <FF> endcodespacerange "
            "1 beginbfchar <00> <FFFD> endbfchar endcmap end end"
        )
        after = 10 if gap else 6
        content = (
            f"BT /F1 10 Tf 72 720 Td (Range: ) Tj /F2 10 Tf 35 0 Td <00> Tj /F1 10 Tf {after} 0 Td "
            "(40 to 85 C) Tj ET"
        )
        pdf = pdf_of_pages(
            [content] + [text_ops(lines) for lines in DATASHEET_PAGES[1:]],
            extra={52: stream(cmap), 53: minus},
        )
        return pdf.replace(b"/Font << /F1 3 0 R >>", b"/Font << /F1 3 0 R /F2 53 0 R >>")

    def test_a_quote_with_an_unreadable_character_fails(self):
        self.datasheet = self.unreadable_minus_datasheet()
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="Range: \ufffd40 to 85 C"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            "vdd-range: the quote has a character pdftotext could not read (U+FFFD): read "
            "that place on the PDF page and make the fact a figure fact",
        )

    def test_a_quote_that_starts_next_to_an_unreadable_character_fails(self):
        # "40 to 85 C" is on the page, but a lost minus sign may stand right before it.
        self.datasheet = self.unreadable_minus_datasheet()
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="40 to 85 C"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            "vdd-range: the quote on datasheet page 1 starts or ends next to a character "
            "pdftotext could not read (U+FFFD): read that place on the PDF page and make "
            "the fact a figure fact",
        )

    def test_dashes_and_quote_marks_match_their_plain_forms(self):
        # A person types "-" and '"'; the datasheet prints an en dash, a minus sign and curly quotes.
        self.datasheet = pdf_of_pages(
            [text_ops(["Range \x96 40 to 85, offset \x93typ\x94"])]
            + [text_ops(lines) for lines in DATASHEET_PAGES[1:]]
        )
        quote = 'Range - 40 to 85, offset "typ"'
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote=quote))
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_values_of_the_wrong_type_fail_without_a_traceback(self):
        def mistype(facts):
            self.fact(facts, "chip-id").update(source=["datasheet"], page="2")
            self.fact(facts, "vdd-range").update(id=["vdd-range"])
            self.source(facts, "errata").update(id={"name": "errata"})

        result = self.check(self.part_skill(self.facts_with(mistype), skill_md="# Sensor\n"))
        self.assert_fails_with(result, "chip-id: source \"['datasheet']\" is not in sources")
        self.assertIn("facts entry 1: id \"['vdd-range']\" is not letters", result.stdout)
        self.assertIn("sources entry 2: id \"{'name': 'errata'}\" is not letters", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_a_figure_fact_with_no_id_fails_without_a_traceback(self):
        facts = self.facts_with(lambda f: self.fact(f, "power-on-delay").pop("id"))
        result = self.check(self.part_skill(facts, skill_md="# Sensor\n"))
        self.assert_fails_with(result, "facts entry 4: no id")
        self.assertNotIn("Traceback", result.stderr)

    def test_a_quote_not_found_with_no_id_fails_without_a_traceback(self):
        def change(facts):
            self.fact(facts, "chip-id").update(quote="chip_id 0xD0 reads 0x58")
            self.fact(facts, "chip-id").pop("id")

        result = self.check(self.part_skill(self.facts_with(change), skill_md="# Sensor\n"))
        self.assert_fails_with(result, "facts entry 2: no id")
        self.assertIn(
            'facts entry 2: quote not found on datasheet page 2: "chip_id 0xD0 reads 0x58"', result.stdout
        )
        self.assertNotIn("Traceback", result.stderr)

    def test_a_quote_does_not_match_across_a_space_the_page_has(self):
        # "12" is not on a page that reads "Typ 1 2 ms" (min 1, typ 2).
        self.datasheet = pdf_of_pages(
            [text_ops(["Startup Typ 1 2 ms"])] + [text_ops(lines) for lines in DATASHEET_PAGES[1:]]
        )
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="Typ 12 ms"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), 'vdd-range: quote not found on datasheet page 1: "Typ 12 ms"'
        )

    def test_a_quote_does_not_match_part_of_a_longer_word_or_number(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(quote="reads 0x6"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), 'chip-id: quote not found on datasheet page 2: "reads 0x6"'
        )

    def test_a_quote_after_an_unreadable_character_and_a_space_fails(self):
        # How the minus sign of a TeX symbol font reads in a real datasheet: "\ufffd 40".
        self.datasheet = self.unreadable_minus_datasheet(gap=True)
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="40 to 85 C"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            "vdd-range: the quote on datasheet page 1 starts or ends next to a character "
            "pdftotext could not read (U+FFFD)",
        )

    def test_a_value_not_in_the_datasheet_wrapped_onto_the_next_line_needs_its_open_question(self):
        skill_md = SKILL_MD + "- The I2C clock stretching limit: not in the\n  datasheet.\n"
        self.assert_fails_with(
            self.check(self.part_skill(skill_md=skill_md)),
            'SKILL.md:12: "not in the datasheet" with no [open:<id>]',
        )

    def test_a_wrapped_value_not_in_the_datasheet_with_its_open_question_passes(self):
        skill_md = SKILL_MD + "- The highest SPI clock again: not in the datasheet\n  [open:spi-max-clock].\n"
        result = self.check(self.part_skill(skill_md=skill_md))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_datasheet_fact_the_errata_correct_cited_without_the_erratum_fails(self):
        # Errata win: where the datasheet value is stated, the erratum that corrects it is cited too.
        skill_md = SKILL_MD + "- The chip ID to compare against: 0x60 [fact:chip-id].\n"
        self.assert_fails_with(
            self.check(self.part_skill(skill_md=skill_md)),
            "SKILL.md:12: [fact:chip-id] is corrected by the errata: cite [fact:chip-id-rev-b] with it",
        )

    def datasheet_with_page_one(self, line):
        """The good datasheet, with line as the text of page 1."""
        return pdf_of_pages([text_ops([line])] + [text_ops(lines) for lines in DATASHEET_PAGES[1:]])

    def test_a_quote_that_starts_with_a_minus_does_not_match_a_dash_after_a_number(self):
        # "0 -40" is a range from 0 to 40, not -40.
        self.datasheet = self.datasheet_with_page_one("Range 0 \x9640 \xb0C")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="-40 \u00b0C"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)),
            'vdd-range: quote not found on datasheet page 1: "-40 \u00b0C"',
        )

    def test_a_quote_that_starts_with_a_minus_matches_after_a_name_that_ends_in_a_digit(self):
        # A real datasheet: "JESD22-A113 -65 °C / 150 °C". A113 is a name, not a number, so the
        # dash after it is the minus sign of -65.
        self.datasheet = self.datasheet_with_page_one("JESD22-A113 -65 °C / 150 °C")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="-65 °C / 150 °C"))
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_quote_that_starts_with_a_list_dash_matches_after_a_sentence_that_ends_in_a_number(self):
        # A real datasheet: "can be priority 2, 3, or 4. - Priority 2 (P2)": the dash starts a list item.
        self.datasheet = self.datasheet_with_page_one("can be priority 2, 3, or 4. - Priority 2 (P2)")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="- Priority 2 (P2)"))
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_quote_that_starts_with_a_number_does_not_match_after_its_minus_sign(self):
        # "40 to 85" on a page that reads "-40 to 85" would drop the sign.
        self.datasheet = self.datasheet_with_page_one("Range -40 to 85 C")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="40 to 85 C"))
        self.assert_fails_with(
            self.check(self.part_skill(facts)), 'vdd-range: quote not found on datasheet page 1: "40 to 85 C"'
        )

    def test_a_quote_that_starts_with_a_number_matches_after_a_range_dash(self):
        # In "1.71-3.6 V" the dash joins two numbers: "3.6 V" is the upper end, not a negative value.
        self.datasheet = self.datasheet_with_page_one("VDD 1.71-3.6 V")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="3.6 V"))
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_open_citation_with_no_id_does_not_count(self):
        skill_md = SKILL_MD + "- The I2C clock stretching limit: not in the datasheet [open:].\n"
        result = self.check(self.part_skill(skill_md=skill_md))
        self.assert_fails_with(
            result,
            "SKILL.md:12: [open:] is no citation the check can read: write [open:<id>], with no spaces",
        )
        self.assertIn(
            'SKILL.md:12: "not in the datasheet" with no [open:<id>] in the same item', result.stdout
        )

    def test_a_citation_with_a_space_in_it_fails(self):
        skill_md = SKILL_MD + "- chip_id reads 0x60 [fact: chip-id].\n"
        self.assert_fails_with(
            self.check(self.part_skill(skill_md=skill_md)),
            "SKILL.md:12: [fact: chip-id] is no citation the check can read: write "
            "[fact:<id>], with no spaces",
        )

    def test_markdown_that_is_not_utf8_is_an_error(self):
        folder = self.part_skill()
        (folder / "SKILL.md").write_bytes(SKILL_MD.encode("utf-8") + b"- Range \xb0C\n")
        result = self.check(folder)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("SKILL.md: not UTF-8 text", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a file with no read permission"
    )
    def test_a_pinned_pdf_it_may_not_read_is_an_error(self):
        folder = self.part_skill()
        path = folder / "source" / "datasheet.pdf"
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        result = self.check(folder)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("Permission denied", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
