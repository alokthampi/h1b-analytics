"""Stream source-valued OOXML cells into bounded Parquet row groups."""

from collections.abc import Callable
from functools import lru_cache
import json
from pathlib import Path
import re
import struct
from tempfile import TemporaryFile
from typing import BinaryIO
from zipfile import ZipFile

import pyarrow as pa
import pyarrow.parquet as pq
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format

from .workbook_profiler import normalize_header
from .workbook_xml import (
    MAX_ROW, ROW_DIGITS, WorkbookParts, column_letter, column_number, local_name, parse_stream, read_xml,
    shared_strings, workbook_parts,
)

STRING_TYPES = {"s": "s", "inlineStr": "i", "str": "t"}
EXCEL_ESCAPE = re.compile(r"_x([0-9a-fA-F]{4})_")
OFFSET = struct.Struct("<QI")


def excel_text(value: str) -> str:
    """Decode OOXML escaped code points without reinterpreting literal escape sequences."""
    if "_x" not in value:
        return value
    decoded = EXCEL_ESCAPE.sub(lambda match: chr(int(match[1], 16)), value)
    if any(0xD800 <= ord(character) <= 0xDFFF for character in decoded):
        decoded = decoded.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return decoded


class SharedValues:
    """Keep a bounded prefix resident and index remaining strings in temporary files."""

    def __init__(self, values: list[str], data: BinaryIO, offsets: BinaryIO, count: int) -> None:
        self.values = values
        self.data = data
        self.offsets = offsets
        self.count = count
        self.get_spilled = lru_cache(maxsize=512)(self.read_spilled)

    def read_spilled(self, index: int) -> str:
        """Read a length-delimited UTF-8 value by zero-based index."""
        self.offsets.seek((index - len(self.values)) * OFFSET.size)
        start, size = OFFSET.unpack(self.offsets.read(OFFSET.size))
        self.data.seek(start)
        return self.data.read(size).decode("utf-8")

    def __getitem__(self, index: int) -> str:
        if not 0 <= index < self.count:
            raise ValueError(f"Invalid shared string index {index}")
        if index < len(self.values):
            return self.values[index]
        return self.get_spilled(index)


def load_strings(archive: ZipFile, part: str | None, data: BinaryIO, offsets: BinaryIO,
                 cache_bytes: int) -> SharedValues:
    """Resolve shared strings once with a bounded memory cache and disk fallback."""
    values: list[str] = []
    consumed = count = 0
    if part:
        for raw in shared_strings(archive, part):
            value = "s" + excel_text(raw)
            consumed += 64 + 4 * len(value)
            if consumed <= cache_bytes:
                values.append(value)
            else:
                encoded = value.encode("utf-8")
                offsets.write(OFFSET.pack(data.tell(), len(encoded)))
                data.write(encoded)
            count += 1
    return SharedValues(values, data, offsets, count)


def read_date_styles(archive: ZipFile, parts: WorkbookParts) -> dict[str, int]:
    """Identify number formats used by date-styled numeric cells."""
    if parts.styles is None:
        return {}
    tree = read_xml(archive, parts.styles)
    custom = {int(node.attrib["numFmtId"]): node.attrib["formatCode"]
              for node in tree.findall("./{*}numFmts/{*}numFmt")}
    styles = {}
    for index, item in enumerate(tree.findall("./{*}cellXfs/{*}xf")):
        format_id = int(item.get("numFmtId", "0"))
        if is_date_format(custom.get(format_id, BUILTIN_FORMATS.get(format_id))):
            styles[str(index)] = format_id
    return styles


class ValueSheet:
    """Decode one physical XML row at a time with source cell-type tags."""

    def __init__(self, names: tuple[str, ...], header: int, shared: SharedValues,
                 date_styles: dict[str, int], emit: Callable[[int, list[str | None]], None]) -> None:
        self.names = names
        self.header = header
        self.shared = shared
        self.date_styles = {style: f"x{number_format}:" for style, number_format in date_styles.items()}
        self.emit = emit
        self.positions = {column_letter(index + 1): index for index in range(len(names))}
        self.row = 0
        self.row_text = ""
        self.header_validated = False
        self.in_data = self.capture = self.phonetic = False
        self.cells: list[str | None] = []
        self.text = ""
        self.formula: dict[str, str] | None = None
        self.expression = ""
        self.present = False
        self.position = -1
        self.code = ""
        self.populated = False

    def start(self, name: str, attrs: dict[str, str]) -> None:
        """Record row coordinates and the current cell's storage and content elements."""
        if ":" in name:
            name = local_name(name)
        if not self.in_data:
            self.in_data = name == "sheetData"
            return
        if name == "c":
            ref = attrs.get("r")
            position = self.position + 1
            if ref:
                letters = ref.rstrip(ROW_DIGITS)
                if ref[len(letters):] != self.row_text:
                    raise ValueError(f"Cell {ref!r} disagrees with physical row {self.row}")
                position = self.positions.get(letters)
                if position is None:
                    position = column_number(letters) - 1
            if position <= self.position:
                raise ValueError(f"Unordered or duplicate cell at row {self.row}")
            self.position = position
            kind = attrs.get("t", "n")
            self.code = STRING_TYPES.get(kind, kind)
            if kind == "n":
                self.code = self.date_styles.get(attrs.get("s", "0"), "n")
            elif self.code not in {"s", "i", "t", "d", "b", "e"}:
                raise ValueError(f"Unknown Excel cell type {kind!r}")
            self.text = self.expression = ""
            self.formula = None
            self.present = False
        elif name == "v" or (name == "t" and self.code == "i" and not self.phonetic):
            self.capture = True
            self.present = True
        elif name == "row":
            row = int(attrs.get("r") or self.row + 1)
            if not self.row < row <= MAX_ROW:
                raise ValueError(f"Invalid or unordered worksheet row {row}")
            self.row = row
            self.row_text = str(row)
            self.cells = [None] * len(self.names)
            self.position = -1
            self.populated = False
        elif name == "f":
            self.formula = attrs
            self.capture = True
        elif name == "is" and self.code == "i":
            self.present = True
        elif name == "rPh":
            self.phonetic = True

    def end(self, name: str) -> None:
        """Emit populated data rows and verify the upstream header coordinate."""
        if not self.in_data:
            return
        if ":" in name:
            name = local_name(name)
        if name == "v" or name == "t":
            self.capture = False
        elif name == "f":
            self.expression, self.text = self.text, ""
            self.capture = False
        elif name == "c":
            self.finish_cell()
        elif name == "row":
            if self.row == self.header:
                observed = tuple(normalize_header(value[1:]) if value else "" for value in self.cells)
                if observed != self.names:
                    raise ValueError(f"Header disagrees with Phase 2.3 at physical row {self.row}")
                self.header_validated = True
            elif self.row > self.header and self.populated:
                self.emit(self.row, self.cells)
        elif name == "rPh":
            self.phonetic = False
        elif name == "sheetData":
            self.in_data = False

    def finish_cell(self) -> None:
        """Encode absent, blank, text, numeric, Boolean, error and formula cells."""
        code = self.code
        if code == "s" and self.text.strip():
            value = self.shared[int(self.text)]
            populated = bool(value[1:].strip())
        elif self.present and (self.text or code in {"i", "t"}):
            value = code + (excel_text(self.text) if code in {"i", "t"} else self.text)
            populated = bool(self.text.strip())
        else:
            value = "!" + code[0]
            populated = False
        if self.formula is not None:
            value = "f" + json.dumps([self.expression, self.formula, value], ensure_ascii=False,
                                      sort_keys=True, separators=(",", ":"))
            populated = True
        if populated:
            self.populated = True
        if self.position < len(self.names):
            self.cells[self.position] = value
        elif populated:
            raise ValueError(f"Populated cell outside the registered schema at row {self.row}")

    def characters(self, text: str) -> None:
        """Accumulate character events only inside a cell value or formula."""
        if self.capture:
            self.text += text


def stage_workbook(source: Path, target: Path, layout: dict, names: tuple[str, ...],
                   batch_rows: int, cache_bytes: int, progress: Callable[[int], None]) -> dict:
    """Stage one worksheet in private scratch space using bounded Arrow batches."""
    schema = pa.schema([("source_row", pa.int32())] + [(f"c{i}", pa.string()) for i in range(len(names))])
    rows: list[tuple] = []
    pending_chars = total = 0
    with (ZipFile(source) as archive, TemporaryFile(dir=target.parent) as spill_data,
          TemporaryFile(dir=target.parent) as spill_offsets,
          pq.ParquetWriter(target, schema, compression="zstd") as writer):
        parts = workbook_parts(archive)
        sheet, = parts.sheets
        if (sheet.part, sheet.name, sheet.ordinal) != (
            layout["xml_part"], layout["worksheet_name"], int(layout["worksheet_ordinal"])
        ):
            raise ValueError("Worksheet identity disagrees with Phase 2.3")
        shared = load_strings(archive, parts.shared_strings, spill_data, spill_offsets, cache_bytes)

        def flush() -> None:
            nonlocal pending_chars
            if rows:
                columns = [pa.array(values, type=field.type) for field, values in zip(schema, zip(*rows))]
                writer.write_batch(pa.RecordBatch.from_arrays(columns, schema=schema))
                rows.clear()
                pending_chars = 0

        def emit(number: int, cells: list[str | None]) -> None:
            nonlocal total, pending_chars
            rows.append((number, *cells))
            total += 1
            pending_chars += sum(map(len, filter(None, cells)))
            if len(rows) >= batch_rows or pending_chars >= 8 * 1024 * 1024:
                flush()
            if total % 100_000 == 0:
                progress(total)

        handler = ValueSheet(names, int(layout["header_row"]), shared, read_date_styles(archive, parts), emit)
        with archive.open(sheet.part) as stream:
            parse_stream(stream, handler)
        flush()
        if not handler.header_validated or total != int(layout["nonempty_data_rows"]):
            raise ValueError(f"Phase 2.2 row reconciliation failed: observed {total}, expected "
                             f"{layout['nonempty_data_rows']}")
    return {"observations": total, "excel_date_system": 1904 if parts.date1904 else 1900}

