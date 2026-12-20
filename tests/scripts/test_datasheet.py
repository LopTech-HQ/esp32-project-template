"""Tests for scripts/datasheet.py: the datasheet's text, page by page, and the part skill check.

Every test runs the script at its command line, the way a person or an agent does, on fixtures the test
builds: short PDFs written byte by byte here (no PDF library needed), and part skills that cite them.

Run from the repository root:
    python3 -m unittest discover -s tests/scripts -v
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "datasheet.py"


# --- Building PDFs ---


def pdf_string(text):
    """A PDF literal string for text: parentheses and backslashes escaped."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"({escaped})"


def text_ops(lines, font="F1"):
    """A content stream that shows each line under the one before it, in font at 10 points."""
    ops = [f"BT /{font} 10 Tf 72 720 Td"]
    for number, line in enumerate(lines):
        if number:
            ops.append("0 -14 Td")
        ops.append(f"{pdf_string(line)} Tj")
    ops.append("ET")
    return "\n".join(ops)


def stream(data, entries="", compress=True):
    """An object body: a stream of data (bytes or str), Flate-compressed unless compress is False."""
    raw = data.encode("latin-1") if isinstance(data, str) else data
    if compress:
        raw = zlib.compress(raw)
        entries += " /Filter /FlateDecode"
    return f"<< /Length {len(raw)}{entries} >>\nstream\n".encode("latin-1") + raw + b"\nendstream"


def build_pdf(objects, compressed=()):
    """A PDF file of objects ({number: body}), object 1 the catalog.

    The objects named in compressed go into one object stream, as PDF 1.5 and later allows; the xref table
    then lists only the others, which is enough for a reader that finds objects by scanning the file."""
    body = {number: (text.encode("latin-1") if isinstance(text, str) else text)
            for number, text in objects.items()}
    if compressed:
        header, data = [], b""
        for number in compressed:
            header.append(f"{number} {len(data)}")
            data += body.pop(number) + b"\n"
        first = " ".join(header).encode("latin-1") + b"\n"
        number = max(objects) + 1
        body[number] = stream(first + data, f" /Type /ObjStm /N {len(compressed)} /First {len(first)}")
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


HELVETICA = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
# The ToUnicode map of a TeX symbol font: it maps the bullet and nothing else, as such maps often do.
SYMBOL_CMAP = ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <00> <FF> "
               "endcodespacerange 1 beginbfchar <0F> <2022> endbfchar endcmap end end")


def pdf_of_pages(contents, font=HELVETICA, extra=None, compressed=()):
    """A PDF with one page per content stream in contents, every page with font as /F1.

    Objects: 1 catalog, 2 page tree, 3 the font, then a page and its content per page; extra adds objects
    from number 50 on, for a test that needs more."""
    objects = {1: "<< /Type /Catalog /Pages 2 0 R >>", 3: font}
    kids = []
    for index, content in enumerate(contents):
        page, body = 10 + 2 * index, 11 + 2 * index
        kids.append(f"{page} 0 R")
        objects[page] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                         f"/Resources << /Font << /F1 3 0 R >> >> /Contents {body} 0 R >>")
        objects[body] = stream(content)
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    objects.update(extra or {})
    return build_pdf(objects, compressed)


class ScriptTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)

    def write_pdf(self, data, name="datasheet.pdf"):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def text_of(self, data):
        """Run the text command on a PDF of data and return its result."""
        return self.run_script("text", self.write_pdf(data))


# --- The text command ---


class TextTests(ScriptTestCase):
    def test_prints_each_page_under_its_number(self):
        result = self.text_of(pdf_of_pages([text_ops(["Supply voltage 1.8 V"]),
                                            text_ops(["Register map", "WHO_AM_I (0x0F)"])]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nSupply voltage 1.8 V\n\n"
                                        "[page 2]\nRegister map\nWHO_AM_I (0x0F)\n\n")

    def test_breaks_lines_and_words_where_the_text_moves(self):
        # Kerning inside a word stays joined, a wide gap in a TJ array is a space; T*, ' and a text matrix on
        # a new baseline start a line, a text matrix on the same baseline (the next table cell) a word.
        content = "\n".join([
            "BT /F1 10 Tf 14 TL 72 720 Td",
            "[(Out) -30 (put) -300 (data)] TJ",
            "T* (rate) Tj",
            "(ODR) '",
            "1 0 0 1 72 600 Tm (Cell A) Tj",
            "1 0 0 1 200 600 Tm (Cell B) Tj",
            "ET",
            "BT /F1 10 Tf 1 0 0 1 72 500 Tm (Next block) Tj ET",
        ])
        result = self.text_of(pdf_of_pages([content]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nOutput data\nrate\nODR\nCell A Cell B\nNext block\n\n")

    def test_reads_two_byte_codes_through_the_fonts_unicode_map(self):
        # How most datasheets embed fonts: a Type0 font whose codes are glyph numbers, with a ToUnicode map.
        # The map below has single codes (bfchar), a run of codes (bfrange) and a run given as a list.
        cmap = "\n".join([
            "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
            "1 begincodespacerange <0000> <FFFF> endcodespacerange",
            "2 beginbfchar <0003> <0020> <0010> <00B5> endbfchar",
            "2 beginbfrange <0020> <0029> <0030> <0040> <0042> [<0056> <0044> <0044>] endbfrange",
            "endcmap CMapName currentdict /CMap defineresource pop end end",
        ])
        font = ("<< /Type /Font /Subtype /Type0 /BaseFont /ABCDEF+Arial /Encoding /Identity-H "
                "/DescendantFonts [51 0 R] /ToUnicode 52 0 R >>")
        extra = {51: "<< /Type /Font /Subtype /CIDFontType2 /BaseFont /ABCDEF+Arial >>", 52: stream(cmap)}
        # "VDD 33 µ" as glyph codes: V D D, space, 3 3, space, µ.
        content = "BT /F1 10 Tf 72 720 Td <0040004100410003002300230003 0010> Tj ET"
        result = self.text_of(pdf_of_pages([content], font=font, extra=extra))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nVDD 33 \u00b5\n\n")

    def test_reads_a_simple_fonts_differences_by_glyph_name(self):
        # A one-byte font that renames some codes: named glyphs, a uniXXXX name, a ligature. The codes it
        # leaves alone keep the base encoding's characters (WinAnsi: \\260 is the degree sign).
        font = ("<< /Type /Font /Subtype /Type1 /BaseFont /Symbolish /Encoding << /Type /Encoding "
                "/BaseEncoding /WinAnsiEncoding /Differences [65 /Omega /mu 128 /uni2264 /fi] >> >>")
        content = "BT /F1 10 Tf 72 720 Td (5 A, 2 B, \\200 85 \\260C, \\201eld) Tj ET"
        result = self.text_of(pdf_of_pages([content], font=font))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\n5 \u03a9, 2 \u00b5, \u2264 85 \u00b0C, field\n\n")

    def test_reads_a_mac_roman_font(self):
        font = "<< /Type /Font /Subtype /TrueType /BaseFont /Arial /Encoding /MacRomanEncoding >>"
        content = "BT /F1 10 Tf 72 720 Td (25 \\241C \\263 5) Tj ET"
        result = self.text_of(pdf_of_pages([content], font=font))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\n25 \u00b0C \u2265 5\n\n")

    def test_skips_the_bytes_of_an_inline_image(self):
        # Image bytes may hold anything, such as a ( that no ) closes; read as content, they would hide the
        # rest of the page.
        content = (b"BT /F1 10 Tf 72 720 Td (Before) Tj ET\n"
                   b"q BI /W 4 /H 1 /BPC 8 /CS /G ID \x28\xff\x00\x5c EI Q\n"
                   b"BT /F1 10 Tf 72 700 Td (After) Tj ET")
        result = self.text_of(pdf_of_pages([content]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nBefore\nAfter\n\n")

    def test_reads_the_text_of_a_form_the_page_draws(self):
        # A form XObject: content of its own, with its own resources, drawn by the page with Do.
        form = stream(text_ops(["Pin 3: SDA"], font="FX"),
                      " /Type /XObject /Subtype /Form /BBox [0 0 612 792]"
                      " /Resources << /Font << /FX 3 0 R >> >>")
        content = "q /X1 Do Q\nBT /F1 10 Tf 72 600 Td (Pin 4: SCL) Tj ET"
        pdf = pdf_of_pages([content], extra={50: form})
        pdf = pdf.replace(b"/Resources << /Font << /F1 3 0 R >> >>",
                          b"/Resources << /Font << /F1 3 0 R >> /XObject << /X1 50 0 R >> >>")
        result = self.text_of(pdf)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nPin 3: SDA\nPin 4: SCL\n\n")

    def test_reads_objects_kept_in_an_object_stream(self):
        # PDF 1.5 and later may pack the page tree, the pages and the fonts into a compressed object stream.
        result = self.text_of(pdf_of_pages([text_ops(["Packed page"])], compressed=(2, 3, 10)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nPacked page\n\n")

    def test_marks_a_code_with_no_character_as_unreadable(self):
        # Never drop a character silently: a minus sign lost from "-40" would make a wrong fact look right.
        font = "<< /Type /Font /Subtype /Type0 /BaseFont /XYZ+Arial /Encoding /Identity-H >>"
        result = self.text_of(pdf_of_pages(["BT /F1 10 Tf 72 720 Td <00410042> Tj ET"], font=font))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\n\ufffd\ufffd\n\n")

    def test_marks_codes_of_a_symbol_fonts_own_encoding_as_unreadable(self):
        # A symbolic font with no /Encoding uses the encoding built into its font program, which this script
        # does not read: code 0x21 there may be an arrow, not "!". Codes its ToUnicode map has still read.
        font = "<< /Type /Font /Subtype /Type1 /BaseFont /CMSY10 /FontDescriptor 51 0 R /ToUnicode 52 0 R >>"
        extra = {51: "<< /Type /FontDescriptor /FontName /CMSY10 /Flags 4 >>", 52: stream(SYMBOL_CMAP)}
        content = "BT /F1 10 Tf 72 720 Td <0F2100> Tj ET"
        result = self.text_of(pdf_of_pages([content], font=font, extra=extra))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\n\u2022\ufffd\ufffd\n\n")

    def test_marks_a_control_code_as_unreadable(self):
        content = "BT /F1 10 Tf 72 720 Td (\\00140 C) Tj ET"
        result = self.text_of(pdf_of_pages([content]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\n\ufffd40 C\n\n")

    def test_marks_the_symbol_fonts_codes_as_unreadable(self):
        # The standard Symbol font encodes Greek and signs on Latin codes: its "m" is a mu, so "10 mA" would
        # be a wrong reading of "10 uA".
        font = "<< /Type /Font /Subtype /Type1 /BaseFont /Symbol >>"
        result = self.text_of(pdf_of_pages(["BT /F1 10 Tf 72 720 Td (m\\243) Tj ET"], font=font))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\n\ufffd\ufffd\n\n")

    def test_a_unicode_map_with_an_empty_code_range_does_not_hang(self):
        cmap = ("begincmap 1 begincodespacerange <> <> endcodespacerange "
                "1 beginbfchar <0041> <0041> endbfchar endcmap")
        font = "<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /ToUnicode 51 0 R >>"
        pdf = pdf_of_pages(["BT /F1 10 Tf 72 720 Td <0041> Tj ET"], font=font, extra={51: stream(cmap)})
        result = subprocess.run([sys.executable, str(SCRIPT), "text", self.write_pdf(pdf)],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nA\n\n")

    def test_an_object_updated_in_a_later_object_stream_wins(self):
        # An incremental update appends new versions of objects; here the page's new version is packed in an
        # object stream after the first version, and its new content is the text the page shows.
        pdf = pdf_of_pages([text_ops(["First version"])], extra={50: stream(text_ops(["Second version"]))})
        page = (b"10 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 3 0 R >> >> /Contents 50 0 R >>\n")
        header = b"10 0\n"
        update = (b"60 0 obj\n" + stream(header + page[len(b"10 0 obj\n"):],
                                       f" /Type /ObjStm /N 1 /First {len(header)}")
                  + b"\nendobj\n%%EOF\n")
        result = self.text_of(pdf + update)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "[page 1]\nSecond version\n\n")

    def test_a_unicode_map_range_that_runs_past_its_last_code_does_not_crash(self):
        # <FFFF> plus one does not fit in two bytes: the codes past it get no character from the map.
        cmap = ("begincmap 1 begincodespacerange <00> <FF> endcodespacerange "
                "1 beginbfrange <00> <02> <FFFF> endbfrange endcmap")
        font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 51 0 R >>"
        pdf = pdf_of_pages(["BT /F1 10 Tf 72 720 Td <0001> Tj ET"], font=font, extra={51: stream(cmap)})
        result = self.text_of(pdf)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stdout, "[page 1]\n\uffff\ufffd\n\n")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0,
                     "root reads a file with no read permission")
    def test_a_pdf_it_may_not_read_fails_with_a_message(self):
        path = self.write_pdf(pdf_of_pages([text_ops(["Locked"])]))
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        result = self.run_script("text", path)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("Permission denied", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_a_file_that_is_no_pdf_fails(self):
        result = self.run_script("text", self.write_pdf(b"<html>Download failed</html>"))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("not a PDF: the file does not start with %PDF-", result.stderr)

    def test_a_pdf_with_no_pages_fails(self):
        result = self.text_of(build_pdf({1: "<< /Type /Catalog /Pages 2 0 R >>",
                                         2: "<< /Type /Pages /Kids [] /Count 0 >>"}))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("no pages: the page tree is empty", result.stderr)

    def test_an_encrypted_pdf_fails_saying_so(self):
        # Many vendors encrypt their datasheets (no password to open, but encrypted streams). Their text needs
        # a decryption this script does not have, so it says so instead of failing on garbled streams.
        encrypt = "<< /Filter /Standard /V 4 /R 4 /Length 128 >>"
        pdf = pdf_of_pages([text_ops(["Secret"])], extra={50: encrypt})
        pdf = pdf.replace(b"/Root 1 0 R >>", b"/Root 1 0 R /Encrypt 50 0 R >>")
        result = self.text_of(pdf)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("the PDF is encrypted, which this script cannot read", result.stderr)

    def test_an_encrypted_pdf_with_a_cross_reference_stream_fails_saying_so(self):
        # From PDF 1.5 on, a cross-reference stream may stand in for the trailer and carry the /Encrypt.
        xref = stream(b"", " /Type /XRef /Root 1 0 R /Encrypt 50 0 R", compress=False)
        pdf = pdf_of_pages([text_ops(["Secret"])],
                           extra={50: "<< /Filter /Standard /V 4 /R 4 /Length 128 >>", 51: xref})
        result = self.text_of(pdf)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("the PDF is encrypted, which this script cannot read", result.stderr)

    def test_a_page_it_cannot_decode_fails_naming_the_page(self):
        pdf = pdf_of_pages([text_ops(["Fine"]), text_ops(["Old"])])
        old = stream(text_ops(["Old"]))
        lzw = old.replace(b"/Filter /FlateDecode", b"/Filter /LZWDecode")
        result = self.text_of(pdf.replace(old, lzw))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("page 2: stream filter LZWDecode is not supported", result.stderr)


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
            {"id": "datasheet", "type": "datasheet", "title": "Pressure sensor datasheet",
             "url": "https://example.com/sensor.pdf", "revision": "Rev. 1.2, 2026-03",
             "sha256": sha256(datasheet), "pdf": "source/datasheet.pdf"},
            {"id": "errata", "type": "errata", "title": "Pressure sensor errata",
             "url": "https://example.com/sensor-errata.pdf", "revision": "Rev. A", "sha256": sha256(errata),
             "pdf": "source/errata.pdf"},
        ],
        "facts": [
            {"id": "vdd-range", "source": "datasheet", "page": 1, "where": "Section 1, Specification",
             "quote": "Supply voltage VDD 1.71 V to 3.6 V"},
            {"id": "chip-id", "source": "datasheet", "page": 2, "where": "Table 18: Memory map",
             "quote": "chip_id 0xD0 reads 0x60"},
            {"id": "chip-id-rev-b", "source": "errata", "page": 1, "where": "Erratum 1",
             "quote": "the chip_id register reads 0x61 on revision B silicon", "overrides": "chip-id"},
            {"id": "power-on-delay", "source": "datasheet", "page": 3, "where": "Figure 4: Power-on timing",
             "kind": "figure", "reading": "2 ms from VDD up to the first read, on the figure's time axis"},
        ],
        "open_questions": [
            {"id": "spi-max-clock", "question": "What is the highest SPI clock?",
             "searched": "Section 5, Table 22 and the errata"},
        ],
    }


class CheckTests(ScriptTestCase):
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

    def test_a_part_skill_whose_facts_all_hold_passes(self):
        result = self.check(self.part_skill())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skill check PASSED: 3 facts found on their pages, 1 to check by hand, "
                      "1 open question.", result.stdout)

    def test_lists_the_facts_read_from_figures_for_a_person_to_check(self):
        result = self.check(self.part_skill())
        self.assertIn("Check by hand, read from a figure:\n"
                      "  power-on-delay: datasheet page 3, Figure 4: Power-on timing: "
                      "2 ms from VDD up to the first read, on the figure's time axis\n", result.stdout)

    def test_lists_the_open_questions(self):
        result = self.check(self.part_skill())
        self.assertIn("Open questions:\n  spi-max-clock: What is the highest SPI clock? "
                      "(searched: Section 5, Table 22 and the errata)\n", result.stdout)


    def test_a_fact_with_no_quote_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").pop("quote"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "vdd-range: no quote: copy the source text the fact comes from")

    def test_a_quote_that_is_not_on_its_page_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(quote="chip_id 0xD0 reads 0x58"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "chip-id: quote not found on datasheet page 2: \"chip_id 0xD0 reads 0x58\"")

    def test_a_quote_on_another_page_fails_naming_that_page(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(page=1))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "chip-id: quote not found on datasheet page 1: \"chip_id 0xD0 reads 0x60\" "
                               "(it is on page 2)")

    def test_a_pdf_whose_checksum_does_not_match_its_pin_fails(self):
        folder = self.part_skill()
        changed = pdf_of_pages([text_ops(lines) for lines in DATASHEET_PAGES + [["Revision history"]]])
        (folder / "source" / "datasheet.pdf").write_bytes(changed)
        self.assert_fails_with(self.check(folder),
                               f"datasheet: checksum mismatch: the pin says {sha256(self.datasheet)}, "
                               f"source/datasheet.pdf is {sha256(changed)}")


    def test_a_fact_with_no_page_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").pop("page"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "vdd-range: no page: give the PDF page as a PDF viewer counts it, from 1")

    def test_a_page_the_pdf_does_not_have_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(page=9))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "vdd-range: page 9 is not in datasheet, which has 3 pages")

    def test_a_fact_that_names_no_table_figure_or_section_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(where=""))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "chip-id: no where: name the table, figure or section")

    def test_a_figure_fact_with_no_reading_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "power-on-delay").pop("reading"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "power-on-delay: no reading: say what was read from the figure, and where "
                               "on it")

    def test_a_fact_of_an_unknown_kind_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(kind="table"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'chip-id: kind "table" is not text or figure')

    def test_a_fact_from_a_source_that_is_not_pinned_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(source="manual"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'chip-id: source "manual" is not in sources')

    def test_two_entries_with_the_same_id_fail(self):
        facts = self.facts_with(lambda f: f["open_questions"].append(
            {"id": "chip-id", "question": "Which silicon revision?", "searched": "Section 1"}))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "chip-id: two entries have this id; each needs its own")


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
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'errata: type "appnote" is not datasheet or errata')

    def test_a_part_skill_with_no_sources_fails(self):
        facts = {"sources": [], "facts": [], "open_questions": []}
        self.assert_fails_with(self.check(self.part_skill(facts, skill_md="# Sensor\n")),
                               "no sources: pin the datasheet in sources")

    def test_a_pdf_that_is_not_there_fails_saying_where_to_get_it(self):
        self.assert_fails_with(self.check(self.part_skill(pdfs=False)),
                               "datasheet: source/datasheet.pdf not found: download Rev. 1.2, 2026-03 from "
                               "https://example.com/sensor.pdf, then pass --pdf datasheet=<file>")

    def test_takes_a_pdf_from_the_command_line(self):
        # How a public repo checks: the PDFs are not committed, so they are downloaded and named.
        folder = self.part_skill(pdfs=False)
        result = self.check(folder, "--pdf", f"datasheet={self.write_pdf(self.datasheet)}",
                            "--pdf", f"errata={self.write_pdf(self.errata, 'errata.pdf')}")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Part skill check PASSED", result.stdout)

    def test_a_pdf_from_the_command_line_for_no_source_is_an_error(self):
        result = self.check(self.part_skill(), "--pdf", f"manual={self.write_pdf(self.datasheet)}")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("--pdf manual=: no source has this id", result.stderr)

    def test_a_pinned_file_that_is_no_pdf_fails(self):
        folder = self.part_skill()
        (folder / "source" / "errata.pdf").write_bytes(b"<html>Moved</html>")
        moved = sha256(b"<html>Moved</html>")
        facts = self.facts_with(lambda f: self.source(f, "errata").update(sha256=moved))
        (folder / "references" / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
        self.assert_fails_with(self.check(folder),
                               "errata: source/errata.pdf: not a PDF: the file does not start with %PDF-")


    def test_a_pdf_from_the_command_line_that_does_not_match_fails_naming_that_file(self):
        other = self.write_pdf(self.errata, "downloaded.pdf")
        result = self.check(self.part_skill(pdfs=False), "--pdf", f"datasheet={other}",
                            "--pdf", f"errata={self.write_pdf(self.errata, 'errata.pdf')}")
        self.assert_fails_with(result, f"datasheet: checksum mismatch: the pin says "
                                       f"{sha256(self.datasheet)}, {other} is {sha256(self.errata)}")

    def test_an_errata_fact_that_names_no_datasheet_fact_fails(self):
        # Errata win over the datasheet, and both are cited: the erratum names the fact it corrects.
        facts = self.facts_with(lambda f: self.fact(f, "chip-id-rev-b").pop("overrides"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "chip-id-rev-b: an errata fact needs overrides: the id of the datasheet fact "
                               "it corrects, or false when it corrects none")

    def test_an_errata_fact_that_corrects_no_datasheet_fact_says_so_and_passes(self):
        # An erratum may add a limit the datasheet never states: overrides false says so on purpose.
        facts = self.facts_with(lambda f: self.fact(f, "chip-id-rev-b").update(overrides=False))
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_errata_fact_that_overrides_an_unknown_fact_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id-rev-b").update(overrides="chip-revision"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'chip-id-rev-b: overrides "chip-revision", which is no datasheet fact')

    def test_a_datasheet_fact_that_overrides_another_fails(self):
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(overrides="chip-id"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "vdd-range: only an errata fact overrides a datasheet fact")


    def test_a_citation_of_a_fact_that_is_not_there_fails(self):
        skill_md = SKILL_MD + "- Soft reset: write 0xB6 to reset [fact:soft-reset].\n"
        self.assert_fails_with(self.check(self.part_skill(skill_md=skill_md)),
                               "SKILL.md:12: [fact:soft-reset] is not in references/facts.json")

    def test_a_citation_in_a_reference_file_is_checked_too(self):
        references = {"registers.md": "# Registers\n\n- ctrl_meas at 0xF4 [fact:ctrl-meas]\n"
                                      "- Its reset value: not in the datasheet [open:ctrl-reset]\n"}
        result = self.check(self.part_skill(references=references))
        self.assert_fails_with(result, "references/registers.md:3: [fact:ctrl-meas] is not in "
                                       "references/facts.json")
        self.assertIn("references/registers.md:4: [open:ctrl-reset] is not in references/facts.json",
                      result.stdout)

    def test_a_value_not_in_the_datasheet_with_no_open_question_fails(self):
        skill_md = SKILL_MD + "- The I2C clock stretching limit: Not in the datasheet.\n"
        self.assert_fails_with(self.check(self.part_skill(skill_md=skill_md)),
                               'SKILL.md:12: "not in the datasheet" with no [open:<id>] in the same item: '
                               "add the question to open_questions")

    def test_an_open_question_with_no_question_or_no_search_fails(self):
        def blank(facts):
            facts["open_questions"][0].pop("question")
            facts["open_questions"][0].pop("searched")
        result = self.check(self.part_skill(self.facts_with(blank)))
        self.assert_fails_with(result, "spi-max-clock: no question")
        self.assertIn("spi-max-clock: no searched: say where the datasheet and errata were searched",
                      result.stdout)


    def test_a_quote_on_a_page_with_no_readable_text_fails_saying_why(self):
        # A Type0 font with no ToUnicode map: the page draws glyphs that have no characters behind them.
        font = "<< /Type /Font /Subtype /Type0 /BaseFont /XYZ+Arial /Encoding /Identity-H >>"
        self.datasheet = pdf_of_pages(["BT /F1 10 Tf 72 720 Td <00410042> Tj ET"] * 3, font=font)
        self.assert_fails_with(self.check(self.part_skill()),
                               "vdd-range: quote not found on datasheet page 1: \"Supply voltage VDD 1.71 V "
                               "to 3.6 V\" (the page has no text this script can read: for a fact read "
                               "from a figure or a scanned page, make it a figure fact)")

    def test_a_part_skill_with_no_facts_file_is_an_error(self):
        folder = self.part_skill()
        (folder / "references" / "facts.json").unlink()
        result = self.check(folder)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("references/facts.json not found: a part skill pins its sources and lists its facts "
                      "and open questions there", result.stderr)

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


    def test_an_entry_with_no_id_or_an_id_a_citation_cannot_name_fails(self):
        def break_ids(facts):
            self.fact(facts, "chip-id").update(id="chip id")
            self.fact(facts, "vdd-range").pop("id")
        result = self.check(self.part_skill(self.facts_with(break_ids), skill_md="# Sensor\n"))
        self.assert_fails_with(result, "facts entry 1: no id")
        self.assertIn('facts entry 2: id "chip id" is not letters, digits, ".", "_" and "-"', result.stdout)


    def unreadable_minus_datasheet(self, gap=False):
        """A datasheet whose page 1 reads "Range: \ufffd40 to 85 C", or "Range: \ufffd 40 to 85 C" with gap:
        the minus sign is in a font the script cannot read, as in a TeX symbol font."""
        symbol = ("<< /Type /Font /Subtype /Type1 /BaseFont /CMSY10 /FontDescriptor 51 0 R "
                  "/ToUnicode 52 0 R >>")
        extra = {51: "<< /Type /FontDescriptor /FontName /CMSY10 /Flags 4 >>", 52: stream(SYMBOL_CMAP),
                 53: symbol}
        move = " 6 0 Td" if gap else ""
        content = (f"BT /F1 10 Tf 72 720 Td (Range: ) Tj /F2 10 Tf <00> Tj /F1 10 Tf{move} (40 to 85 C) Tj "
                   f"ET")
        pdf = pdf_of_pages([content] + [text_ops(lines) for lines in DATASHEET_PAGES[1:]], extra=extra)
        return pdf.replace(b"/Font << /F1 3 0 R >>", b"/Font << /F1 3 0 R /F2 53 0 R >>")

    def test_a_quote_with_an_unreadable_character_fails(self):
        self.datasheet = self.unreadable_minus_datasheet()
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="Range: \ufffd40 to 85 C"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "vdd-range: the quote has a character this script cannot read (U+FFFD): read "
                               "that place on the PDF page and make the fact a figure fact")

    def test_a_quote_that_starts_next_to_an_unreadable_character_fails(self):
        # "40 to 85 C" is on the page, but a lost minus sign may stand right before it.
        self.datasheet = self.unreadable_minus_datasheet()
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="40 to 85 C"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "vdd-range: the quote on datasheet page 1 starts or ends next to a character "
                               "this script cannot read (U+FFFD): read that place on the PDF page and make "
                               "the fact a figure fact")

    def test_dashes_and_quote_marks_match_their_plain_forms(self):
        # A person types "-" and '"'; the datasheet prints an en dash, a minus sign and curly quotes.
        self.datasheet = pdf_of_pages([text_ops(["Range \x96 40 to 85, offset \x93typ\x94"])]
                                      + [text_ops(lines) for lines in DATASHEET_PAGES[1:]])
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
        self.assertIn('facts entry 2: quote not found on datasheet page 2: "chip_id 0xD0 reads 0x58"',
                      result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_a_quote_does_not_match_across_a_space_the_page_has(self):
        # "12" is not on a page that reads "Typ 1 2 ms" (min 1, typ 2).
        self.datasheet = pdf_of_pages([text_ops(["Startup Typ 1 2 ms"])]
                                      + [text_ops(lines) for lines in DATASHEET_PAGES[1:]])
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="Typ 12 ms"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'vdd-range: quote not found on datasheet page 1: "Typ 12 ms"')

    def test_a_quote_does_not_match_part_of_a_longer_word_or_number(self):
        facts = self.facts_with(lambda f: self.fact(f, "chip-id").update(quote="reads 0x6"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'chip-id: quote not found on datasheet page 2: "reads 0x6"')

    def test_a_quote_after_an_unreadable_character_and_a_space_fails(self):
        # How the minus sign of a TeX symbol font reads in a real datasheet: "\ufffd 40".
        self.datasheet = self.unreadable_minus_datasheet(gap=True)
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="40 to 85 C"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               "vdd-range: the quote on datasheet page 1 starts or ends next to a character "
                               "this script cannot read (U+FFFD)")

    def test_a_value_not_in_the_datasheet_wrapped_onto_the_next_line_needs_its_open_question(self):
        skill_md = SKILL_MD + "- The I2C clock stretching limit: not in the\n  datasheet.\n"
        self.assert_fails_with(self.check(self.part_skill(skill_md=skill_md)),
                               'SKILL.md:12: "not in the datasheet" with no [open:<id>]')

    def test_a_wrapped_value_not_in_the_datasheet_with_its_open_question_passes(self):
        skill_md = SKILL_MD + "- The highest SPI clock again: not in the datasheet\n  [open:spi-max-clock].\n"
        result = self.check(self.part_skill(skill_md=skill_md))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_datasheet_fact_the_errata_correct_cited_without_the_erratum_fails(self):
        # Errata win: where the datasheet value is stated, the erratum that corrects it is cited too.
        skill_md = SKILL_MD + "- The chip ID to compare against: 0x60 [fact:chip-id].\n"
        self.assert_fails_with(self.check(self.part_skill(skill_md=skill_md)),
                               "SKILL.md:12: [fact:chip-id] is corrected by the errata: cite "
                               "[fact:chip-id-rev-b] with it")


    def datasheet_with_page_one(self, line):
        """The good datasheet, with line as the text of page 1."""
        return pdf_of_pages([text_ops([line])] + [text_ops(lines) for lines in DATASHEET_PAGES[1:]])

    def test_a_quote_that_starts_with_a_minus_does_not_match_a_dash_after_a_number(self):
        # "0 -40" is a range from 0 to 40, not -40.
        self.datasheet = self.datasheet_with_page_one("Range 0 \x9640 \xb0C")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="-40 \u00b0C"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'vdd-range: quote not found on datasheet page 1: "-40 \u00b0C"')

    def test_a_quote_that_starts_with_a_number_does_not_match_after_its_minus_sign(self):
        # "40 to 85" on a page that reads "-40 to 85" would drop the sign.
        self.datasheet = self.datasheet_with_page_one("Range -40 to 85 C")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="40 to 85 C"))
        self.assert_fails_with(self.check(self.part_skill(facts)),
                               'vdd-range: quote not found on datasheet page 1: "40 to 85 C"')

    def test_a_quote_that_starts_with_a_number_matches_after_a_range_dash(self):
        # In "1.71-3.6 V" the dash joins two numbers: "3.6 V" is the upper end, not a negative value.
        self.datasheet = self.datasheet_with_page_one("VDD 1.71-3.6 V")
        facts = self.facts_with(lambda f: self.fact(f, "vdd-range").update(quote="3.6 V"))
        result = self.check(self.part_skill(facts))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_open_citation_with_no_id_does_not_count(self):
        skill_md = SKILL_MD + "- The I2C clock stretching limit: not in the datasheet [open:].\n"
        result = self.check(self.part_skill(skill_md=skill_md))
        self.assert_fails_with(result, "SKILL.md:12: [open:] is no citation the check can read: write "
                                       "[open:<id>], with no spaces")
        self.assertIn('SKILL.md:12: "not in the datasheet" with no [open:<id>] in the same item',
                      result.stdout)

    def test_a_citation_with_a_space_in_it_fails(self):
        skill_md = SKILL_MD + "- chip_id reads 0x60 [fact: chip-id].\n"
        self.assert_fails_with(self.check(self.part_skill(skill_md=skill_md)),
                               "SKILL.md:12: [fact: chip-id] is no citation the check can read: write "
                               "[fact:<id>], with no spaces")

    def test_markdown_that_is_not_utf8_is_an_error(self):
        folder = self.part_skill()
        (folder / "SKILL.md").write_bytes(SKILL_MD.encode("utf-8") + b"- Range \xb0C\n")
        result = self.check(folder)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("SKILL.md: not UTF-8 text", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0,
                     "root reads a file with no read permission")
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
