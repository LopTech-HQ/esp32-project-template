#!/usr/bin/env python3
"""A part's datasheet as text, page by page, and the check that proves a part skill's facts against it.

A part skill (.agents/skills/part-<name>/, made with the datasheet-to-part-skill skill) states what the
firmware needs from a part's datasheet. Every fact it states cites an entry of its references/facts.json, and
every entry names the PDF page, the table, figure or section, and a verbatim quote. This script checks that.

    ./scripts/datasheet.py text <pdf> > <pdf>.txt
        Prints the text of every page under a "[page N]" line, N the page as a PDF viewer counts it, from 1.
        The datasheet is converted once, and the work goes on from that text. A character the script cannot
        read shows as U+FFFD, never as nothing.

    ./scripts/datasheet.py check .agents/skills/part-<name> [--pdf <source>=<file>]...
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

The PDF reader is this script's own, standard library only, so it runs wherever the other scripts run: the
host's python3 (3.9 or later) and the dev image, with nothing to install. It reads Flate-compressed streams,
object streams, Type0 fonts through their ToUnicode maps, one-byte fonts through their encoding and
/Differences, form XObjects, and skips inline images. It finds objects by scanning the file, and the
version written last wins. It does not read encrypted PDFs (it says so), other stream filters (it names the
filter and the page), scanned pages (no text: make those facts figure facts), or the encoding built into a
symbolic font's program, the standard Symbol and ZapfDingbats fonts included (those characters show as
U+FFFD).

The text of a PDF comes from one function, extract_pages, so another PDF reader can take this one's place.

Exit code: 0 when the text is printed or the check passes, 1 when the check fails, 2 when a file cannot be
read (the PDF, facts.json, a Markdown file that is not UTF-8), or --pdf names no source.
"""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
import zlib
from pathlib import Path

# --- Reading PDF objects ---

WHITESPACE = b"\x00\t\n\x0c\r "
DELIMITERS = b"()<>[]{}/%"


class Name(str):
    """A PDF name, /Name, kept apart from a string."""


class Ref:
    """A reference to an indirect object, N G R."""

    def __init__(self, number):
        self.number = number


class Operator(str):
    """A bare keyword: an operator in a content stream, or obj, stream and the like in a file."""


class Stream:
    """A stream object: its dictionary and its raw (still encoded) bytes."""

    def __init__(self, entries, raw):
        self.entries = entries
        self.raw = raw


class PdfError(Exception):
    """The file cannot be read as a PDF."""


class Lexer:
    """Reads PDF objects and keywords from bytes, from a position on."""

    def __init__(self, data, pos=0):
        self.data = data
        self.pos = pos

    def skip_space(self):
        data = self.data
        while self.pos < len(data):
            byte = data[self.pos]
            if byte in WHITESPACE:
                self.pos += 1
            elif byte == 0x25:  # % starts a comment, to the end of the line
                while self.pos < len(data) and data[self.pos] not in b"\r\n":
                    self.pos += 1
            else:
                return

    def token(self):
        """The next object or keyword, or None at the end. Arrays and dictionaries come whole."""
        self.skip_space()
        data = self.data
        if self.pos >= len(data):
            return None
        byte = data[self.pos]
        if byte == 0x2F:  # /
            return self.name()
        if byte == 0x28:  # (
            return self.literal_string()
        if data.startswith(b"<<", self.pos):
            self.pos += 2
            return self.dictionary()
        if byte == 0x3C:  # <
            return self.hex_string()
        if byte == 0x5B:  # [
            self.pos += 1
            return self.array()
        if byte in b"]>)":
            self.pos += 2 if data.startswith(b">>", self.pos) else 1
            return Operator(chr(byte))
        start = self.pos
        while self.pos < len(data) and data[self.pos] not in WHITESPACE and data[self.pos] not in DELIMITERS:
            self.pos += 1
        if self.pos == start:  # a delimiter no object starts with, such as { or }
            self.pos += 1
        word = data[start:self.pos].decode("latin-1")
        return number_or_keyword(word)

    def name(self):
        self.pos += 1
        start = self.pos
        data = self.data
        while self.pos < len(data) and data[self.pos] not in WHITESPACE and data[self.pos] not in DELIMITERS:
            self.pos += 1
        raw = data[start:self.pos].decode("latin-1")
        return Name(re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), raw))

    def literal_string(self):
        data = self.data
        self.pos += 1
        out = bytearray()
        depth = 1
        escapes = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
        while self.pos < len(data):
            byte = data[self.pos]
            self.pos += 1
            if byte == 0x5C:  # backslash
                if self.pos >= len(data):
                    break
                nxt = data[self.pos]
                self.pos += 1
                if nxt in escapes:
                    out.append(escapes[nxt])
                elif 0x30 <= nxt <= 0x37:
                    digits = bytes([nxt])
                    while len(digits) < 3 and self.pos < len(data) and 0x30 <= data[self.pos] <= 0x37:
                        digits += data[self.pos:self.pos + 1]
                        self.pos += 1
                    out.append(int(digits, 8) & 0xFF)
                elif nxt == 0x0D:  # a backslash at a line end continues the string
                    if self.pos < len(data) and data[self.pos] == 0x0A:
                        self.pos += 1
                elif nxt != 0x0A:
                    out.append(nxt)
            elif byte == 0x28:
                depth += 1
                out.append(byte)
            elif byte == 0x29:
                depth -= 1
                if depth == 0:
                    break
                out.append(byte)
            else:
                out.append(byte)
        return bytes(out)

    def hex_string(self):
        end = self.data.find(b">", self.pos)
        if end < 0:
            end = len(self.data)
        digits = re.sub(rb"[^0-9A-Fa-f]", b"", self.data[self.pos + 1:end])
        self.pos = end + 1
        if len(digits) % 2:
            digits += b"0"
        return bytes.fromhex(digits.decode("ascii"))

    def array(self):
        items = []
        while True:
            item = self.token()
            if item is None or item == "]":
                return resolve_refs(items)
            items.append(item)

    def dictionary(self):
        items = []
        while True:
            item = self.token()
            if item is None or item == ">":
                break
            items.append(item)
        items = resolve_refs(items)
        return {items[i]: items[i + 1] for i in range(0, len(items) - 1, 2) if isinstance(items[i], Name)}


def number_or_keyword(word):
    try:
        return int(word)
    except ValueError:
        pass
    try:
        return float(word)
    except ValueError:
        pass
    return {"true": True, "false": False, "null": None}.get(word, Operator(word))


def resolve_refs(items):
    """Fold each "N G R" run in a list of tokens into a Ref."""
    out = []
    for item in items:
        if (item == "R" and isinstance(item, Operator) and len(out) >= 2
                and type(out[-1]) is int and type(out[-2]) is int):
            out[-2:] = [Ref(out[-2])]
        else:
            out.append(item)
    return out


OBJECT_HEADER = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")


class Document:
    """The objects of a PDF file and its pages, in the order a PDF viewer counts them."""

    def __init__(self, data):
        if not data.startswith(b"%PDF-"):
            raise PdfError("not a PDF: the file does not start with %PDF-")
        self.objects = {}
        self.read_objects(data)
        if self.encrypted(data):
            raise PdfError("the PDF is encrypted, which this script cannot read")
        self.pages = self.read_pages()
        if not self.pages:
            raise PdfError("no pages: the page tree is empty")

    def encrypted(self, data):
        """True when a trailer, or a cross-reference stream that stands in for one, names an /Encrypt."""
        for match in re.finditer(rb"trailer\s*<<", data):
            trailer = Lexer(data, match.end() - 2).token()
            if isinstance(trailer, dict) and "Encrypt" in trailer:
                return True
        return any(isinstance(obj, Stream) and obj.entries.get("Type") == "XRef" and "Encrypt" in obj.entries
                   for obj in self.objects.values())

    def read_objects(self, data):
        """Find every object by scanning the file, so no xref table needs to be right.

        Each object is read whole, its stream included, before the scan goes on, so the bytes inside a
        stream are never taken for an object. A later object of the same number wins, as in an update."""
        positions = {}  # {number: where the object's current version sits in the file}
        object_streams = []
        pos = 0
        while True:
            match = OBJECT_HEADER.search(data, pos)
            if not match:
                break
            lexer = Lexer(data, match.end())
            value = lexer.token()
            after = lexer.token()
            if isinstance(value, dict) and after == "stream":
                value = Stream(value, self.stream_bytes(data, lexer.pos, value))
                end = data.find(b"endstream", lexer.pos + len(value.raw))
                pos = end + len(b"endstream") if end >= 0 else len(data)
            else:
                pos = lexer.pos
            self.objects[int(match.group(1))] = value
            positions[int(match.group(1))] = match.start()
            if isinstance(value, Stream) and value.entries.get("Type") == "ObjStm":
                object_streams.append((match.start(), value))
        for position, stream in object_streams:
            for number, value in self.read_object_stream(stream):
                if positions.get(number, -1) < position:
                    self.objects[number] = value
                    positions[number] = position

    def read_object_stream(self, stream):
        """The (number, object) pairs packed in an object stream (PDF 1.5 and later).

        Each counts as written where its object stream is, so the version written last wins, whether it sits
        in an object stream or not."""
        try:
            data = self.decoded(stream)
        except PdfError:
            return []
        count, first = self.get(stream.entries.get("N")), self.get(stream.entries.get("First"))
        if not isinstance(count, int) or not isinstance(first, int):
            return []
        header = Lexer(data[:first])
        pairs = [header.token() for _ in range(2 * count)]
        return [(number, Lexer(data, first + offset).token())
                for number, offset in zip(pairs[0::2], pairs[1::2])
                if isinstance(number, int) and isinstance(offset, int)]

    def stream_bytes(self, data, pos, entries):
        """The raw bytes of a stream that starts after the stream keyword at pos."""
        if data.startswith(b"\r\n", pos):
            pos += 2
        elif data.startswith(b"\n", pos) or data.startswith(b"\r", pos):
            pos += 1
        length = self.get(entries.get("Length"))
        if isinstance(length, int):
            if data.startswith(b"endstream", self.skip_whitespace(data, pos + length)):
                return data[pos:pos + length]
        end = data.find(b"endstream", pos)
        end = len(data) if end < 0 else end
        while end > pos and data[end - 1] in b"\r\n":
            end -= 1
        return data[pos:end]

    @staticmethod
    def skip_whitespace(data, pos):
        while pos < len(data) and data[pos] in WHITESPACE:
            pos += 1
        return pos

    def get(self, value):
        """The object a reference names, or value itself when it is no reference."""
        seen = 0
        while isinstance(value, Ref) and seen < 32:
            value = self.objects.get(value.number)
            seen += 1
        return value

    def catalog(self):
        catalogs = [obj for obj in self.objects.values()
                    if isinstance(obj, dict) and obj.get("Type") == "Catalog"]
        if not catalogs:
            raise PdfError("no catalog: the file has no /Type /Catalog object")
        return catalogs[-1]

    def read_pages(self):
        """The page dictionaries in page tree order, each with the resources it inherits."""
        pages = []
        root = self.get(self.catalog().get("Pages"))

        def walk(node, inherited, depth):
            if not isinstance(node, dict) or depth > 64:
                return
            resources = node.get("Resources", inherited)
            kids = self.get(node.get("Kids"))
            if node.get("Type") == "Pages" or isinstance(kids, list):
                for kid in kids or []:
                    walk(self.get(kid), resources, depth + 1)
            else:
                pages.append((node, self.get(resources)))

        walk(root, None, 0)
        return pages

    def decoded(self, stream):
        """The decoded bytes of a stream."""
        filters = self.get(stream.entries.get("Filter"))
        filters = filters if isinstance(filters, list) else [filters] if filters else []
        data = stream.raw
        for name in filters:
            name = self.get(name)
            if name == "FlateDecode":
                try:
                    data = zlib.decompressobj().decompress(data)
                except zlib.error as error:
                    raise PdfError(f"a FlateDecode stream does not decompress: {error}") from None
            else:
                raise PdfError(f"stream filter {name} is not supported")
        return data


# --- Text of a page ---


# The base encodings of one-byte fonts, as Python codecs. StandardEncoding is close enough to WinAnsi for
# the letters, digits and signs a datasheet uses.
BASE_ENCODINGS = {"WinAnsiEncoding": "cp1252", "MacRomanEncoding": "mac_roman",
                  "StandardEncoding": "cp1252", "PDFDocEncoding": "cp1252"}

# Glyph names a /Differences array may use, beyond single letters and uniXXXX or uXXXX names: those of the
# Adobe Glyph List that datasheets use for signs, units and Greek letters.
GLYPH_NAMES = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$", "percent": "%",
    "ampersand": "&", "quotesingle": "'", "parenleft": "(", "parenright": ")", "asterisk": "*", "plus": "+",
    "comma": ",", "hyphen": "-", "minus": "\u2212", "period": ".", "slash": "/", "colon": ":",
    "semicolon": ";", "less": "<", "equal": "=", "greater": ">", "question": "?", "at": "@",
    "bracketleft": "[", "backslash": "\\", "bracketright": "]", "asciicircum": "^", "underscore": "_",
    "grave": "`", "braceleft": "{", "bar": "|", "braceright": "}", "asciitilde": "~",
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "quoteleft": "\u2018", "quoteright": "\u2019", "quotedblleft": "\u201c",
    "quotedblright": "\u201d", "endash": "\u2013", "emdash": "\u2014", "bullet": "\u2022",
    "ellipsis": "\u2026", "periodcentered": "\u00b7", "degree": "\u00b0", "plusminus": "\u00b1",
    "multiply": "\u00d7", "divide": "\u00f7", "mu": "\u00b5", "micro": "\u00b5", "Omega": "\u03a9",
    "ohm": "\u2126", "Delta": "\u0394", "alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3",
    "delta": "\u03b4", "epsilon": "\u03b5", "theta": "\u03b8", "lambda": "\u03bb", "pi": "\u03c0",
    "rho": "\u03c1", "sigma": "\u03c3", "tau": "\u03c4", "phi": "\u03c6", "omega": "\u03c9",
    "lessequal": "\u2264", "greaterequal": "\u2265", "notequal": "\u2260", "approxequal": "\u2248",
    "infinity": "\u221e", "arrowleft": "\u2190", "arrowup": "\u2191", "arrowright": "\u2192",
    "arrowdown": "\u2193", "copyright": "\u00a9", "registered": "\u00ae", "trademark": "\u2122",
    "section": "\u00a7", "paragraph": "\u00b6", "dagger": "\u2020", "daggerdbl": "\u2021",
    "fi": "fi", "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl", "germandbls": "\u00df",
    "twosuperior": "\u00b2", "threesuperior": "\u00b3", "onehalf": "\u00bd", "onequarter": "\u00bc",
}


def glyph_character(name):
    """The character a glyph name stands for, or U+FFFD for a name this table does not know."""
    if name in GLYPH_NAMES:
        return GLYPH_NAMES[name]
    if len(name) == 1 and name.isascii() and name.isalpha():
        return name
    units = re.fullmatch(r"uni([0-9A-Fa-f]{4})+", name) and re.findall(r"[0-9A-Fa-f]{4}", name[3:])
    if units:
        return "".join(chr(int(unit, 16)) for unit in units)
    match = re.fullmatch(r"u([0-9A-Fa-f]{4,6})", name)
    if match and int(match.group(1), 16) <= 0x10FFFF:
        return chr(int(match.group(1), 16))
    return "\ufffd"


UNREADABLE = "\ufffd"

# FontDescriptor /Flags bit 3: the font's glyphs are symbols, outside the standard Latin character set.
SYMBOLIC = 4


def is_symbol_font(base_font):
    """True for the standard symbol fonts, Symbol and ZapfDingbats (a subset prefix such as ABCDEF+ aside),
    which a PDF may use with no font descriptor to say they are symbolic."""
    name = base_font.split("+", 1)[-1] if isinstance(base_font, str) else ""
    return name.startswith("Symbol") or name == "ZapfDingbats"


class Font:
    """Turns the bytes a text operator shows into characters.

    The font's ToUnicode map wins where it has the code. Without it, a one-byte font's encoding and
    /Differences give the character. A code none of these answers for shows as U+FFFD, never as nothing and
    never as a guess: a Type0 font's code (two bytes, how most datasheets embed their fonts), a control code,
    and any code of a symbolic font with no /Encoding, whose encoding is built into the font program."""

    def __init__(self, doc, entries):
        self.type0 = entries.get("Subtype") == "Type0"
        descriptor = doc.get(entries.get("FontDescriptor"))
        flags = doc.get(descriptor.get("Flags")) if isinstance(descriptor, dict) else 0
        symbolic = isinstance(flags, int) and bool(flags & SYMBOLIC)
        symbolic = symbolic or is_symbol_font(entries.get("BaseFont"))
        self.builtin = "Encoding" not in entries and symbolic
        self.codespace = []  # (low, high) byte strings from the map's codespace ranges
        self.to_unicode = {}
        self.encoding = "cp1252"
        self.differences = {}
        self.read_encoding(doc, doc.get(entries.get("Encoding")))
        cmap = doc.get(entries.get("ToUnicode"))
        if isinstance(cmap, Stream):
            try:
                self.read_cmap(doc.decoded(cmap))
            except PdfError:
                self.to_unicode = {}
        if not self.codespace:
            self.codespace = [(b"\x00\x00", b"\xff\xff")] if self.type0 else [(b"\x00", b"\xff")]

    def read_encoding(self, doc, encoding):
        """A one-byte font's encoding: a base encoding by name, or a dictionary with /Differences."""
        if isinstance(encoding, dict):
            self.encoding = BASE_ENCODINGS.get(doc.get(encoding.get("BaseEncoding")), self.encoding)
            code = 0
            for item in doc.get(encoding.get("Differences")) or []:
                if isinstance(item, int):
                    code = item
                elif isinstance(item, Name):
                    self.differences[code] = glyph_character(item)
                    code += 1
        elif isinstance(encoding, Name):
            self.encoding = BASE_ENCODINGS.get(encoding, self.encoding)

    def read_cmap(self, data):
        lexer = Lexer(data)
        while True:
            item = lexer.token()
            if item is None:
                return
            if item == "begincodespacerange":
                for low, high in self.groups(lexer, "endcodespacerange", 2):
                    if isinstance(low, bytes) and isinstance(high, bytes) and len(low) == len(high) and low:
                        self.codespace.append((low, high))
            elif item == "beginbfchar":
                for code, text in self.groups(lexer, "endbfchar", 2):
                    if isinstance(code, bytes) and isinstance(text, bytes):
                        self.to_unicode[code] = utf16(text)
            elif item == "beginbfrange":
                for low, high, target in self.groups(lexer, "endbfrange", 3):
                    self.read_range(low, high, target)

    @staticmethod
    def groups(lexer, end, size):
        """The operands up to the end keyword, in groups of size."""
        items = []
        while True:
            item = lexer.token()
            if item is None or item == end:
                break
            items.append(item)
        return [items[i:i + size] for i in range(0, len(items) - size + 1, size)]

    def read_range(self, low, high, target):
        if not (isinstance(low, bytes) and isinstance(high, bytes)) or len(low) != len(high) or not low:
            return
        first, last = int.from_bytes(low, "big"), int.from_bytes(high, "big")
        for offset in range(min(last - first, 0xFFFF) + 1):
            code = (first + offset).to_bytes(len(low), "big")
            if isinstance(target, list):
                if offset < len(target) and isinstance(target[offset], bytes):
                    self.to_unicode[code] = utf16(target[offset])
            elif isinstance(target, bytes) and target:
                value = int.from_bytes(target, "big") + offset
                if value.bit_length() > 8 * len(target):
                    return  # the range runs past the largest value its target can hold
                self.to_unicode[code] = utf16(value.to_bytes(len(target), "big"))

    def codes(self, data):
        """Split shown bytes into the font's codes, by its codespace ranges."""
        pos = 0
        while pos < len(data):
            length = len(self.codespace[0][0])
            for low, high in self.codespace:
                code = data[pos:pos + len(low)]
                if len(code) == len(low) and all(lo <= c <= hi for lo, c, hi in zip(low, code, high)):
                    length = len(low)
                    break
            yield data[pos:pos + length]
            pos += length

    def decode(self, data):
        out = []
        for code in self.codes(data):
            if code in self.to_unicode:
                out.append(self.to_unicode[code])
            elif self.type0 or self.builtin:
                out.append(UNREADABLE)
            elif code[0] in self.differences:
                out.append(self.differences[code[0]])
            else:
                character = code.decode(self.encoding, errors="replace")
                out.append(UNREADABLE if character < " " else character)
        return "".join(out)


def utf16(data):
    """A ToUnicode target: UTF-16BE bytes."""
    if len(data) % 2:
        data = b"\x00" + data
    return data.decode("utf-16-be", errors="replace")


class PageText:
    """Runs a page's content stream and collects the text it shows, line by line.

    It follows the text's baseline, not its exact place: text on a new baseline starts a line, text moved
    along the same baseline (the next word or table cell) starts a word. Quotes are matched with whitespace
    left out, so this only has to read well."""

    # A gap wider than this in a TJ array, in thousandths of the font size, is a space between words.
    WORD_GAP = 200
    # Baselines closer than this, in text space units, are the same line.
    SAME_LINE = 1.0

    def __init__(self, doc, resources):
        self.doc = doc
        self.resources = resources if isinstance(resources, dict) else {}
        self.fonts = {}
        self.font = None
        self.lines = [""]
        self.line_y = 0.0  # the baseline the text line matrix is on
        self.leading = 0.0
        self.shown_y = None  # the baseline of the text shown last
        self.moved = False  # the text moved since the text shown last
        self.next_line = False  # an operator started a new line: T*, ' or "

    def font_named(self, name):
        fonts = self.doc.get(self.resources.get("Font")) or {}
        entries = self.doc.get(fonts.get(name)) if isinstance(fonts, dict) else None
        if name not in self.fonts:
            self.fonts[name] = Font(self.doc, entries if isinstance(entries, dict) else {})
        return self.fonts[name]

    def move_to(self, y):
        self.line_y = y
        self.moved = True

    def start_next_line(self):
        self.move_to(self.line_y - self.leading)
        self.next_line = True

    def space(self):
        if self.lines[-1] and not self.lines[-1].endswith(" "):
            self.lines[-1] += " "

    def show(self, data):
        if self.font is None:
            self.font = Font(self.doc, {})
        if self.lines[-1]:
            if self.next_line or abs(self.line_y - self.shown_y) > self.SAME_LINE:
                self.lines.append("")
            elif self.moved:
                self.space()
        self.lines[-1] += self.font.decode(data)
        self.shown_y = self.line_y
        self.moved = self.next_line = False

    def show_array(self, items):
        for item in items:
            if isinstance(item, bytes):
                self.show(item)
            elif isinstance(item, (int, float)) and item < -self.WORD_GAP:
                self.space()

    # Forms drawn inside forms deeper than this are left out: a loop of forms would never end.
    MAX_FORM_DEPTH = 8

    def run(self, content):
        self.execute(content, 0)
        return "\n".join(line.rstrip() for line in self.lines if line.strip())

    def execute(self, content, depth):
        lexer = Lexer(content)
        operands = []
        while True:
            item = lexer.token()
            if item is None:
                break
            if not isinstance(item, Operator):
                operands.append(item)
                continue
            if item == "ID":
                lexer.pos = inline_image_end(content, lexer.pos)
            elif item == "Do" and operands and isinstance(operands[-1], Name):
                self.draw_form(operands[-1], depth)
            else:
                self.operator(item, operands)
            operands = []

    def draw_form(self, name, depth):
        """Run the content of the form XObject the resources call name, with the form's own resources."""
        forms = self.doc.get(self.resources.get("XObject"))
        form = self.doc.get(forms.get(name)) if isinstance(forms, dict) else None
        if not isinstance(form, Stream) or form.entries.get("Subtype") != "Form":
            return
        if depth >= self.MAX_FORM_DEPTH:
            return
        try:
            content = self.doc.decoded(form)
        except PdfError:
            return
        saved = self.resources, self.fonts, self.font
        resources = self.doc.get(form.entries.get("Resources"))
        if isinstance(resources, dict):
            self.resources, self.fonts = resources, {}
        self.execute(content, depth + 1)
        self.resources, self.fonts, self.font = saved

    def operator(self, op, operands):
        numbers = [x for x in operands if isinstance(x, (int, float)) and not isinstance(x, bool)]
        last = operands[-1] if operands else None
        if op == "BT":
            self.line_y = 0.0
        elif op == "Tf" and len(operands) >= 2:
            self.font = self.font_named(operands[-2])
        elif op == "TL" and numbers:
            self.leading = numbers[-1]
        elif op in ("Td", "TD") and len(numbers) >= 2:
            if op == "TD":
                self.leading = -numbers[-1]
            self.move_to(self.line_y + numbers[-1])
        elif op == "Tm" and len(numbers) >= 6:
            self.move_to(numbers[-1])
        elif op == "T*":
            self.start_next_line()
        elif op == "Tj" and isinstance(last, bytes):
            self.show(last)
        elif op in ("'", '"') and isinstance(last, bytes):
            self.start_next_line()
            self.show(last)
        elif op == "TJ" and isinstance(last, list):
            self.show_array(last)


INLINE_IMAGE_END = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ]|$)")


def inline_image_end(content, pos):
    """The position after the EI that ends the inline image whose data starts after the ID at pos."""
    match = INLINE_IMAGE_END.search(content, pos + 1)
    return match.end() if match else len(content)


def extract_pages(data):
    """The text of each page of the PDF file whose bytes are data, in page order, or PdfError.

    The one place the commands call the PDF reader, so another reader can take its place."""
    return page_texts(Document(data))


def page_texts(doc):
    """The text of each page, in page order."""
    texts = []
    for number, (page, resources) in enumerate(doc.pages, start=1):
        contents = doc.get(page.get("Contents"))
        parts = contents if isinstance(contents, list) else [contents]
        try:
            streams = [part for part in map(doc.get, parts) if isinstance(part, Stream)]
            content = b"\n".join(doc.decoded(part) for part in streams)
        except PdfError as error:
            raise PdfError(f"page {number}: {error}") from None
        texts.append(PageText(doc, resources).run(content))
    return texts


def read_pdf(path):
    """The text of each page of the PDF at path."""
    return extract_pages(Path(path).read_bytes())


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
PLAIN_FORMS = str.maketrans({**dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"),
                             **dict.fromkeys("\u2018\u2019\u201a\u201b", "'"),
                             **dict.fromkeys("\u201c\u201d\u201e\u201f", '"')})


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
    "0 -40" of a range from 0 to 40)."""
    start = text.find(part)
    while start >= 0:
        if whole(text, start, part):
            yield start
        start = text.find(part, start + 1)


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
    if part[0] == "-" and before.rstrip(" ")[-1:].isdigit():
        return False  # a dash after a number, not a minus sign
    return True


def touches_unreadable(text, start, length):
    """True when the part of text from start, length long, has an unreadable character right before or after
    it, a space between them or not."""
    before = text[max(start - 2, 0):start].rstrip(" ")[-1:]
    after = text[start + length:start + length + 2].lstrip(" ")[:1]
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
        for fact in facts:
            self.check_overrides(fact, datasheet_facts)
        for question in self.open_questions:
            self.check_open_question(question)
        self.check_citations(facts)

    def source_of(self, fact):
        """The source a fact names, or an empty dict when it names none of the sources."""
        source = fact.get("source")
        return self.sources.get(source, {}) if isinstance(source, str) else {}

    def check_open_question(self, question):
        if not is_text(question.get("question")):
            self.problems.append(f"{question.get('id')}: no question")
        if not is_text(question.get("searched")):
            self.problems.append(f"{question.get('id')}: no searched: say where the datasheet and errata "
                                 f"were searched")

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
                cited = {(kind, entry_id) for kind, entry_id in CITATION.findall(text)
                         if ID.fullmatch(entry_id)}
                for number, line in item:
                    for kind, entry_id in CITATION.findall(line):
                        if not ID.fullmatch(entry_id):
                            self.problems.append(f"{rel}:{number}: [{kind}:{entry_id}] is no citation the "
                                                 f"check can read: write [{kind}:<id>], with no spaces")
                        elif entry_id not in (fact_ids if kind == "fact" else question_ids):
                            self.problems.append(f"{rel}:{number}: [{kind}:{entry_id}] is not in "
                                                 f"{FACTS_FILE}")
                        elif kind == "fact" and entry_id in corrections and not any(
                                ("fact", erratum) in cited for erratum in corrections[entry_id]):
                            errata = " or ".join(f"[fact:{e}]" for e in sorted(corrections[entry_id]))
                            self.problems.append(f"{rel}:{number}: [fact:{entry_id}] is corrected by the "
                                                 f"errata: cite {errata} with it")
                match = NOT_IN_DATASHEET.search(text)
                if match and not any(kind == "open" for kind, _ in cited):
                    number = line_of(item, match.start())
                    self.problems.append(f'{rel}:{number}: "not in the datasheet" with no [open:<id>] in the '
                                         f"same item: add the question to open_questions")

    def check_ids(self, groups):
        """Every entry has an id a citation can name, and no two entries of the groups share one."""
        seen = set()
        for key, entries in groups:
            for number, entry in enumerate(entries, start=1):
                entry_id = entry.get("id")
                if entry_id is None:
                    self.problems.append(f"{key} entry {number}: no id")
                elif not isinstance(entry_id, str) or not ID.fullmatch(entry_id):
                    self.problems.append(f'{key} entry {number}: id "{entry_id}" is not letters, digits, '
                                         f'".", "_" and "-"')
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
            self.problems.append(f"{source_id}: {name} not found: download {source['revision']} from "
                                 f"{source['url']}, then pass --pdf {source_id}=<file>")
            return
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != source["sha256"].lower():
            self.problems.append(f"{source_id}: checksum mismatch: the pin says {source['sha256']}, "
                                 f"{name} is {digest}")
            return
        try:
            self.pages[source_id] = [normalized(text) for text in extract_pages(data)]
        except PdfError as error:
            self.problems.append(f"{source_id}: {name}: {error}")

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
            self.problems.append(f"{fact_id}: page {page} is not in {fact['source']}, which has "
                                 f"{plural(len(pages), 'page')}")
            return
        if kind == "figure":
            self.check_figure_fact(fact, fact_id)
        else:
            self.check_text_fact(fact, fact_id, pages)

    def check_overrides(self, fact, datasheet_facts):
        """Errata win over the datasheet: an errata fact names the datasheet fact it corrects."""
        source = self.source_of(fact)
        if not source:
            return
        overrides = fact.get("overrides")
        if source.get("type") != "errata":
            if overrides is not None:
                self.problems.append(f"{fact.get('id')}: only an errata fact overrides a datasheet fact")
        elif overrides is False:
            return  # the erratum adds what the datasheet does not say
        elif not is_text(overrides):
            self.problems.append(f"{fact.get('id')}: an errata fact needs overrides: the id of the datasheet "
                                 f"fact it corrects, or false when it corrects none")
        elif overrides not in datasheet_facts:
            self.problems.append(f'{fact.get("id")}: overrides "{overrides}", which is no datasheet fact')

    def check_figure_fact(self, fact, fact_id):
        if not is_text(fact.get("reading")):
            self.problems.append(f"{fact_id}: no reading: say what was read from the figure, and where on it")
            return
        self.by_hand.append(f"{fact_id}: {fact['source']} page {fact['page']}, {fact['where']}: "
                            f"{fact['reading']}")

    def check_text_fact(self, fact, fact_id, pages):
        quote = fact.get("quote")
        if not is_text(quote):
            self.problems.append(f"{fact_id}: no quote: copy the source text the fact comes from")
            return
        if UNREADABLE in quote:
            self.problems.append(f"{fact_id}: the quote has a character this script cannot read (U+FFFD): "
                                 f"{READ_IT_OFF_THE_PAGE}")
            return
        page, wanted = fact["page"], normalized(quote)
        found = list(occurrences(pages[page - 1], wanted))
        if any(not touches_unreadable(pages[page - 1], start, len(wanted)) for start in found):
            self.matched += 1
            return
        if found:
            self.problems.append(f"{fact_id}: the quote on {fact['source']} page {page} starts or ends next "
                                 f"to a character this script cannot read (U+FFFD): {READ_IT_OFF_THE_PAGE}")
            return
        problem = f"{fact_id}: quote not found on {fact['source']} page {page}: \"{quote}\""
        elsewhere = [str(number) for number, text in enumerate(pages, start=1)
                     if any(occurrences(text, wanted))]
        if elsewhere:
            problem += f" (it is on page {', '.join(elsewhere)})"
        elif not pages[page - 1].replace(UNREADABLE, ""):
            problem += (" (the page has no text this script can read: for a fact read from a figure or a "
                        "scanned page, make it a figure fact)")
        self.problems.append(problem)

    def report(self):
        if self.by_hand:
            print("Check by hand, read from a figure:")
            for line in self.by_hand:
                print(f"  {line}")
        if self.open_questions:
            print("Open questions:")
            for question in self.open_questions:
                print(f"  {question.get('id')}: {question.get('question')} "
                      f"(searched: {question.get('searched')})")
        for problem in self.problems:
            print(problem)
        if self.problems:
            print(f"Part skill check FAILED: {plural(len(self.problems), 'problem')}.")
            return 1
        print(f"Part skill check PASSED: {plural(self.matched, 'fact')} found on their pages, "
              f"{len(self.by_hand)} to check by hand, {plural(len(self.open_questions), 'open question')}.")
        return 0


def read_facts(facts_file):
    """The facts file's contents, after a check of its shape. Raises ValueError with what is wrong."""
    if not facts_file.is_file():
        raise ValueError(f"{facts_file} not found: a part skill pins its sources and lists its facts and "
                         f"open questions there")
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


def command_check(args):
    facts_file = args.folder / FACTS_FILE
    try:
        data = read_facts(facts_file)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    pdf_paths = {}
    for value in args.pdf:
        source_id, _, path = value.partition("=")
        pdf_paths[source_id] = Path(path)
    unknown = sorted(set(pdf_paths) - ids(data["sources"]))
    if unknown:
        print(f"Error: --pdf {unknown[0]}=: no source has this id in {facts_file}", file=sys.stderr)
        return 2
    check = PartSkillCheck(args.folder, pdf_paths)
    try:
        check.run(data)
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return check.report()


# --- Command line ---


def command_text(args):
    try:
        texts = read_pdf(args.pdf)
    except (OSError, PdfError) as error:
        print(f"Error: {args.pdf}: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(format_pages(texts))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    text = commands.add_parser("text", help="print the text of a PDF, page by page")
    text.add_argument("pdf", type=Path)
    check = commands.add_parser("check", help="check a part skill's facts against its PDFs")
    check.add_argument("folder", type=Path, help="the part skill's folder, .agents/skills/part-<name>")
    check.add_argument("--pdf", action="append", default=[], metavar="SOURCE=FILE",
                       help="the PDF of a source, where the part skill does not commit it")
    args = parser.parse_args(argv)
    return command_text(args) if args.command == "text" else command_check(args)


if __name__ == "__main__":
    sys.exit(main())
