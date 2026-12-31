"""Read a client's list of sites and meters from a Word document (.docx) or a CSV file.

Such lists are typed by hand, so the reader follows what the rows look like rather than one fixed layout,
and proposes; a person checks and changes the result before anything is recorded. Nothing here is specific
to a client or a supplier. How a row is read:

- A header row names the columns when there is one (site, place, meter number, model, firmware). When both a
  site and a place column are named, each row says its own site, or repeats the one above when left empty.
- Otherwise a row holding a single text is a site heading, and the rows below it are that site's meters.
- A meter number is a cell of at least six digits, possibly with letters in front. Only digits and letters
  are kept: a stray apostrophe from a spreadsheet goes. Letters in front of the digits are not part of the
  meter number (D-91): the digits are proposed, with a note.
- "Bulk" beside a number marks the site's bulk meter.
- A row that names itself and is set apart (after an empty row, marked bulk next to its own name, or ending
  in the same word as a site heading) is taken as a site of its own, with a note asking to check it.

Every doubt becomes a note on its row, by code; no row with content is dropped.
"""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field

from mdms.meter_numbers import digits_of

MAX_BYTES = 5 * 1024 * 1024
MAX_XML_BYTES = 50 * 1024 * 1024
MAX_ROWS = 2000

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NUMBER = re.compile(r"^[A-Za-z]{0,8}\d{6,20}$")
_SCIENTIFIC = re.compile(r"^\d+([.,]\d+)?E\+?\d+$", re.I)
_VERSION = re.compile(r"\bv?\d+\.\d+\.\d+\b|(?<=[A-Za-z])\d+\.\d+\.\d+\b", re.I)
_BULK = re.compile(r"^bulk(\s+(water\s+)?meter)?$", re.I)
_HEADERS = (                                    # first match wins
    ("number", re.compile(r"\b(meter|serial)\s*(no|nr|num|number|serial)\b|\bserial\b|^number$", re.I)),
    ("model", re.compile(r"\b(model|make|manufacturer|supplier)\b", re.I)),
    ("firmware", re.compile(r"\b(firmware|version)\b", re.I)),
    ("place", re.compile(r"\b(location|place|position|point|block|building)\b", re.I)),
    ("site", re.compile(r"\b(site|premises|school|facility)\b", re.I)),
)


class ListRefused(ValueError):
    """The file can't be read as a list; the message is a code for the screen."""


@dataclass
class Row:
    line: int
    site: str
    place: str
    meter_number: str
    bulk: bool = False
    model: str = ""
    firmware: str = ""
    notes: list[str] = field(default_factory=list)


def read(name: str, data: bytes) -> list[dict]:
    if not data:
        raise ListRefused("list_empty")
    if len(data) > MAX_BYTES:
        raise ListRefused("list_too_large")
    if data[:4] == b"PK\x03\x04":
        tables = _docx_tables(data)
    elif name.lower().endswith((".csv", ".txt")):
        tables = [_csv_rows(data)]
    else:
        raise ListRefused("list_type_unsupported")
    if sum(len(t) for t in tables) > MAX_ROWS:
        raise ListRefused("list_too_long")
    rows = interpret(tables)
    if not rows:
        raise ListRefused("list_has_no_meters")
    return [asdict(r) for r in rows]


# -- files to tables of cells -----------------------------------------------------------------------------

def _docx_tables(data: bytes) -> list[list[list[str]]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z, z.open("word/document.xml") as f:
            xml = f.read(MAX_XML_BYTES + 1)
    except (KeyError, zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError):
        raise ListRefused("list_type_unsupported") from None
    if len(xml) > MAX_XML_BYTES:
        raise ListRefused("list_too_large")
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:                      # Word never writes one
        raise ListRefused("list_type_unsupported")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise ListRefused("list_type_unsupported") from None
    tables = []
    for tbl in root.iter(_W + "tbl"):
        rows = []
        for tr in tbl.findall(_W + "tr"):
            cells: list[str] = []
            for tc in tr.findall(_W + "tc"):
                paragraphs = ["".join(t.text or "" for t in p.iter(_W + "t")) for p in tc.iter(_W + "p")]
                cells.append(_clean(" ".join(paragraphs)))
                span = tc.find(f"{_W}tcPr/{_W}gridSpan")
                width = span.get(_W + "val", "1") if span is not None else "1"
                cells += [""] * (min(int(width), 50) - 1 if width.isdigit() else 0)
            rows.append(cells)
        tables.append(rows)
    return tables


def _csv_rows(data: bytes) -> list[list[str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    head = text[:4000]
    delimiter = max(",;\t", key=head.count)
    try:
        return [[_clean(c) for c in row] for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]
    except csv.Error:
        raise ListRefused("list_type_unsupported") from None


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# -- tables to rows ---------------------------------------------------------------------------------------

def _number(cell: str) -> str | None:
    bare = re.sub(r"[\s'’‘`\"]", "", cell)
    return bare if _NUMBER.match(bare) else None


def _header(cells: list[str]) -> dict[str, int] | None:
    if any(_number(c) for c in cells):
        return None
    found: dict[str, int] = {}
    for i, cell in enumerate(cells):
        for kind, pattern in _HEADERS:
            if pattern.search(cell):
                found.setdefault(kind, i)
                break
    return found if "number" in found and len(found) > 1 else None


def interpret(tables: list[list[list[str]]]) -> list[Row]:
    out: list[Row] = []
    line = 0
    headings: set[str] = set()                                 # last words of the site headings seen
    for table in tables:
        cols: dict[str, int] = {}
        site, after_gap = "", False
        for cells in table:
            line += 1
            texts = [c for c in cells if c]
            if not texts:
                after_gap = True
                continue
            header = _header(cells)
            if header:
                cols = header
                continue
            named = "site" in cols and "place" in cols
            number_at = next((i for i, c in enumerate(cells) if _number(c)), None)

            if number_at is None and len(texts) == 1 and not named and not _SCIENTIFIC.match(texts[0]):
                site, after_gap = texts[0], False
                headings.add(site.split()[-1].casefold())
                continue

            written = _number(cells[number_at]) or "" if number_at is not None else ""
            row = Row(line=line, site=site, place="", meter_number=digits_of(written) or written)
            if row.meter_number != written:
                row.notes.append("number_prefix_removed")      # D-91: the letters in front are not the number
            rest: list[str] = []
            for i, cell in enumerate(cells):
                if not cell or i == number_at:
                    continue
                if _BULK.match(cell):
                    row.bulk = True
                    continue
                if named and i == cols["site"]:
                    site = row.site = cell
                    continue
                if i == cols.get("model"):
                    row.model = cell
                    continue
                if _SCIENTIFIC.match(cell):
                    row.notes.append("number_shortened")       # a spreadsheet turned the number into 2.7E+11
                    continue
                version = _VERSION.search(cell)
                if version:
                    row.firmware = version.group().lstrip("vV")
                    cell = _clean((cell[:version.start()] + " " + cell[version.end():]).strip(" -–—:,"))
                if cell:
                    rest.append(cell)
            row.place = ", ".join(rest)

            if not named and number_at is not None and row.place and (
                    after_gap or not site or (row.bulk and "site" in cols) or row.place.split()[-1].casefold() in headings):
                site = row.site = row.place
                row.place = ""
                row.notes.append("site_from_row")
            if not row.meter_number and "number_shortened" not in row.notes:
                row.notes.append("no_number")
            if not row.site:
                row.notes.append("no_site")
            after_gap = False
            out.append(row)
    _across(out)
    return out


def _across(rows: list[Row]) -> None:
    """Notes that need the whole list: repeats, numbers shaped like the bulk ones, places left unnamed."""
    seen: dict[str, int] = {}
    for r in rows:
        if r.meter_number:
            if r.meter_number.casefold() in seen:
                r.notes.append("number_repeated")
            seen.setdefault(r.meter_number.casefold(), r.line)
    bulk = {len(r.meter_number) for r in rows if r.bulk and r.meter_number}
    others = [len(r.meter_number) for r in rows if not r.bulk and r.meter_number]
    for r in rows:
        n = len(r.meter_number)
        if n and not r.bulk and n in bulk and others.count(n) * 10 <= len(others):
            r.notes.append("looks_bulk")
    used: dict[str, set[str]] = {}
    for r in rows:
        names = used.setdefault(r.site.casefold(), set())
        if not r.place:
            r.place = "Bulk meter" if r.bulk else "Main meter"
        if r.place.casefold() in names:
            r.notes.append("place_repeated")
        names.add(r.place.casefold())
