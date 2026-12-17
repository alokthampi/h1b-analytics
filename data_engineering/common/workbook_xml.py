"""Read structural metadata from OOXML ZIP parts with bounded memory."""

import posixpath
import re
from dataclasses import dataclass, field
from typing import BinaryIO, Iterator
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from xml.parsers import expat
from zipfile import ZipFile

BLOCK_SIZE = 1024 * 1024
HEADER_WINDOW = 24
MAX_ROW = 1_048_576
MAX_COLUMN = 16_384
ROW_DIGITS = "0123456789"


def local_name(tag: str) -> str:
    """Return the local part of an ElementTree or Expat name."""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag.rsplit(":", 1)[-1]


def column_number(letters: str) -> int:
    """Decode Excel's one-based column letters."""
    value = 0
    for letter in letters:
        if not "A" <= letter <= "Z":
            raise ValueError(f"Invalid column letters: {letters!r}")
        value = value * 26 + ord(letter) - 64
    if not 1 <= value <= MAX_COLUMN:
        raise ValueError(f"Column outside Excel worksheet limits: {letters!r}")
    return value


def column_letter(number: int) -> str:
    """Encode a one-based column ordinal as Excel letters."""
    if not 1 <= number <= MAX_COLUMN:
        raise ValueError(f"Column outside Excel worksheet limits: {number}")
    letters = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def normalized_dimension(value: str) -> tuple[int, int, int, int] | None:
    """Convert an optional Excel range to inclusive row and column bounds."""
    match = re.fullmatch(r"\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?", value)
    if not match:
        return None
    first_column, first_row, last_column, last_row = match.groups()
    try:
        left, right = column_number(first_column), column_number(last_column or first_column)
        top, bottom = int(first_row), int(last_row or first_row)
        if 1 <= top <= bottom <= MAX_ROW and left <= right:
            return top, left, bottom, right
    except ValueError:
        pass
    return None


@dataclass(frozen=True)
class SheetPart:
    """Link one workbook sheet declaration to its package part."""

    name: str
    ordinal: int
    visibility: str
    kind: str
    part: str | None


@dataclass(frozen=True)
class WorkbookParts:
    """Resolved sheet and shared string locations."""

    sheets: list[SheetPart]
    shared_strings: str | None
    styles: str | None = None
    date1904: bool = False


def relationship_target(source: str, target: str) -> str:
    """Resolve an internal OPC relationship relative to its source part."""
    url = urlsplit(target)
    path = unquote(url.path)
    if url.scheme or url.netloc or url.query or url.fragment or "\\" in path or not path:
        raise ValueError(f"Unsupported package relationship target: {target!r}")
    resolved = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(posixpath.dirname(source), path))
    if resolved == ".." or resolved.startswith("../"):
        raise ValueError(f"Relationship target leaves package: {target!r}")
    return resolved


def read_xml(archive: ZipFile, path: str) -> ET.Element:
    """Read a small workbook or relationships XML part."""
    with archive.open(path) as stream:
        return ET.parse(stream).getroot()


def workbook_parts(archive: ZipFile) -> WorkbookParts:
    """Resolve the workbook from OPC root relationships and sheets from workbook relationships."""
    roots = [rel for rel in read_xml(archive, "_rels/.rels")
             if rel.get("Type", "").endswith("/officeDocument") and rel.get("TargetMode") != "External"]
    if len(roots) != 1:
        raise ValueError("Expected exactly one internal officeDocument relationship")
    workbook_path = relationship_target("", roots[0].attrib["Target"])
    directory, name = posixpath.split(workbook_path)
    relationships = read_xml(archive, posixpath.join(directory, "_rels", name + ".rels"))
    by_id = {rel.attrib["Id"]: rel for rel in relationships}
    strings = [rel for rel in relationships if rel.get("Type", "").endswith("/sharedStrings")]
    if len(strings) > 1 or any(rel.get("TargetMode") == "External" for rel in strings):
        raise ValueError("Invalid shared strings relationship")
    sheets = []
    workbook = read_xml(archive, workbook_path)
    for node in workbook.findall("./{*}sheets/{*}sheet"):
        rel_id = next((value for key, value in node.items() if key.endswith("}id")), "")
        rel = by_id.get(rel_id)
        part = None
        kind = "unresolved"
        if rel is not None:
            kind = rel.get("Type", "").rsplit("/", 1)[-1]
            if rel.get("TargetMode") != "External":
                part = relationship_target(workbook_path, rel.attrib["Target"])
        sheets.append(SheetPart(node.attrib["name"], len(sheets) + 1, node.get("state", "visible"), kind, part))
    if not sheets:
        raise ValueError("Workbook declares no sheets")
    styles = next((rel for rel in relationships if rel.get("Type", "").endswith("/styles")
                   and rel.get("TargetMode") != "External"), None)
    properties = workbook.find("./{*}workbookPr")
    return WorkbookParts(
        sheets,
        relationship_target(workbook_path, strings[0].attrib["Target"]) if strings else None,
        relationship_target(workbook_path, styles.attrib["Target"]) if styles is not None else None,
        properties is not None and properties.get("date1904") in {"1", "true"},
    )


def shared_strings(archive: ZipFile, part: str) -> Iterator[str]:
    """Yield shared strings, preserving rich text and excluding phonetic guides."""
    with archive.open(part) as stream:
        events = ET.iterparse(stream, events=("start", "end"))
        _, root = next(events)
        for event, element in events:
            if event == "end" and local_name(element.tag) == "si":
                yield "".join(node.text or "" for node in element.findall("./{*}t") + element.findall("./{*}r/{*}t"))
                root.remove(element)


def resolve_shared_labels(archive: ZipFile, part: str | None, wanted: set[int]) -> dict[int, str]:
    """Resolve only the shared string indices used in the header window."""
    if not wanted or part is None:
        return {}
    labels = {}
    strings = shared_strings(archive, part)
    try:
        for index, value in enumerate(strings):
            if index in wanted:
                labels[index] = value
                if len(labels) == len(wanted):
                    break
    finally:
        strings.close()
    return labels


@dataclass
class PreviewRow:
    """The nonblank raw labels for an early worksheet row."""

    number: int
    cells: dict[str, tuple[str, str, bool]]


@dataclass
class WorksheetScan:
    """Streaming worksheet profile with bounded header samples."""

    declared_dimension: str = ""
    physical_rows: int = 0
    last_physical_row: int = 0
    nonempty_rows: int = 0
    first_nonempty_row: int = 0
    last_nonempty_row: int = 0
    columns: set[str] = field(default_factory=set)
    columns_after_preview: set[str] = field(default_factory=set)
    preview: list[PreviewRow] = field(default_factory=list)


class WorksheetParser:
    """Consume numeric and string cell structure without materializing worksheet rows."""

    def __init__(self, shared_nonblank: bytearray) -> None:
        self.result = WorksheetScan()
        self.shared_nonblank = shared_nonblank
        self.in_data = False
        self.row_number = 0
        self.row_text = ""
        self.previous_column = ""
        self.cell_column = ""
        self.cell_type = ""
        self.row_nonempty = False
        self.preview_cells: dict[str, tuple[str, str, bool]] | None = None
        self.capture = False
        self.text = ""
        self.cell_content = ""
        self.cell_nonblank = False
        self.formula = False
        self.phonetic = False

    def start(self, name: str, attrs: dict[str, str]) -> None:
        """Track the structural cell, row and value elements."""
        if ":" in name:
            name = local_name(name)
        if not self.in_data:
            if name == "sheetData":
                self.in_data = True
            elif name == "dimension":
                self.result.declared_dimension = attrs.get("ref", "")
            return
        if name == "c":
            reference = attrs.get("r")
            if reference is None:
                previous = column_number(self.previous_column) if self.previous_column else 0
                self.cell_column = column_letter(previous + 1)
            else:
                self.cell_column = reference.rstrip(ROW_DIGITS)
                if not self.cell_column or reference[len(self.cell_column):] != self.row_text:
                    raise ValueError(f"Cell reference {reference!r} disagrees with row {self.row_number}")
            self.previous_column = self.cell_column
            self.cell_type = attrs.get("t", "n")
            self.cell_content = ""
            self.cell_nonblank = False
            self.formula = False
        elif name == "v" or (name == "t" and self.cell_type == "inlineStr" and not self.phonetic):
            self.text = ""
            self.capture = True
        elif name == "row":
            self.row_number = int(attrs.get("r") or self.result.last_physical_row + 1)
            if not self.result.last_physical_row < self.row_number <= MAX_ROW:
                raise ValueError(f"Invalid or unordered worksheet row {self.row_number}")
            self.row_text = str(self.row_number)
            self.result.last_physical_row = self.row_number
            self.result.physical_rows += 1
            self.previous_column = ""
            self.row_nonempty = False
            self.preview_cells = {} if len(self.result.preview) < HEADER_WINDOW else None
        elif name == "f":
            self.formula = True
        elif name == "rPh":
            self.phonetic = True

    def end(self, name: str) -> None:
        """Accumulate populated cells and finish each serialized row."""
        if not self.in_data:
            return
        if ":" in name:
            name = local_name(name)
        if name == "v" or (name == "t" and self.capture):
            self.capture = False
            if self.cell_type == "s" and self.text.strip():
                index = int(self.text)
                if not 0 <= index < len(self.shared_nonblank):
                    raise ValueError(f"Invalid shared string index {index}")
                self.cell_nonblank = bool(self.shared_nonblank[index])
            elif self.text.strip():
                self.cell_nonblank = True
            if self.preview_cells is not None:
                self.cell_content += self.text
        elif name == "c":
            populated = self.cell_nonblank or self.formula
            if populated:
                self.row_nonempty = True
                if self.preview_cells is None:
                    self.result.columns_after_preview.add(self.cell_column)
                else:
                    self.result.columns.add(self.cell_column)
            if self.preview_cells is not None and (populated or self.cell_content):
                self.preview_cells[self.cell_column] = (
                    "formula" if self.formula else self.cell_type, self.cell_content, populated,
                )
        elif name == "row" and self.row_nonempty:
            self.result.nonempty_rows += 1
            if not self.result.first_nonempty_row:
                self.result.first_nonempty_row = self.row_number
            self.result.last_nonempty_row = self.row_number
            if self.preview_cells is not None:
                self.result.preview.append(PreviewRow(self.row_number, self.preview_cells))
        elif name == "sheetData":
            self.in_data = False
        elif name == "rPh":
            self.phonetic = False

    def characters(self, text: str) -> None:
        """Retain current cell text only while reading its value."""
        if self.capture:
            self.text += text


def scan_stream(stream: BinaryIO, shared_nonblank: bytearray) -> WorksheetScan:
    """Parse an entire worksheet through fixed-size decompressed reads."""
    sheet = WorksheetParser(shared_nonblank)
    parse_stream(stream, sheet)
    sheet.result.columns.update(sheet.result.columns_after_preview)
    return sheet.result


def parse_stream(stream: BinaryIO, handler: WorksheetParser) -> None:
    """Drive worksheet event handlers from fixed-size decompressed blocks."""
    parser = expat.ParserCreate()
    parser.StartElementHandler = handler.start
    parser.EndElementHandler = handler.end
    parser.CharacterDataHandler = handler.characters
    while data := stream.read(BLOCK_SIZE):
        parser.Parse(data, False)
    parser.Parse(b"", True)
