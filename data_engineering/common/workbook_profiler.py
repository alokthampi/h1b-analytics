"""Profile workbook structure from the Phase 2.1 source inventory manifest."""

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import sys
import time
import unicodedata
import zlib
from collections import Counter, defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict
from xml.etree.ElementTree import ParseError
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile, ZipFile

from .record_layouts import LAYOUT_COLUMNS, record_layout_inventory
from .source_inventory import (
    CSV_COLUMNS, CSV_NAME, OUTPUT_DIR, RAW_ROOT, DatasetType, ExitCode, Release, log_event, sha256_file, utc_timestamp,
)
from .workbook_xml import (
    SheetPart, WorksheetScan, column_letter, column_number, normalized_dimension,
    resolve_shared_labels, scan_stream, shared_strings, workbook_parts,
)

PROFILER_VERSION = "2.2.2"
REFERENCE_ROOT = Path("data/reference")
CHECKPOINT_DIR = "workbook_profile_checkpoints"
SUMMARY_NAME = "workbook_profile_summary.json"
WORKBOOK_COLUMNS = (
    "workbook_id", *CSV_COLUMNS, "workbook_format", "sheet_count", "worksheet_count", "profiled_worksheet_count",
    "nonempty_data_rows", "processing_seconds", "process_peak_rss_bytes", "profiling_status", "error_count",
    "warning_count", "profiled_at_utc",
)
WORKSHEET_COLUMNS = (
    "workbook_id", "worksheet_name", "worksheet_ordinal", "visibility", "sheet_kind", "xml_part",
    "declared_dimension", "observed_dimension", "declared_row_end", "declared_column_end", "observed_row_end",
    "observed_column_end", "header_row", "header_detection", "nonempty_data_rows", "nonempty_rows", "physical_rows",
    "last_physical_row", "blank_rows", "blank_physical_rows", "implicit_blank_rows", "actual_column_count",
    "populated_column_count", "schema_sha256", "processing_seconds", "profiling_status", "error_count", "warning_count",
    "profiled_at_utc",
)
COLUMN_COLUMNS = (
    "workbook_id", "worksheet_name", "worksheet_ordinal", "column_ordinal", "column_letter", "original_column_name",
    "normalized_column_name", "blank_header", "duplicate_header", "normalized_name_collision", "observed_populated",
    "populated_in_data",
)
EXCEPTION_COLUMNS = (
    "scope", "workbook_id", "relative_path", "fiscal_year", "quarter", "dataset_type", "worksheet_ordinal",
    "worksheet_name", "severity", "code", "detail",
)
HEADER_ANCHORS = {"case_number", "lca_case_number", "case_no", "case_id"}
STRING_TYPES = {"s", "inlineStr", "str"}
WORKBOOK_ERRORS = (OSError, BadZipFile, EOFError, ParseError, ExpatError, ValueError, KeyError, RuntimeError, zlib.error)

type Row = dict[str, object]


class WorkbookProfile(TypedDict):
    """A complete checkpointable result for one workbook."""

    workbook: Row
    worksheets: list[Row]
    columns: list[Row]
    exceptions: list[Row]


@dataclass(frozen=True)
class ManifestEntry:
    """All source manifest lineage plus a parsed release key."""

    lineage: dict[str, str]
    release: Release

    @property
    def relative_path(self) -> str:
        """Return the manifest path relative to the source root."""
        return self.lineage["relative_path"]

    @property
    def checksum(self) -> str:
        """Return the Phase 2.1 file hash used to validate source identity."""
        return self.lineage["sha256"]

    @property
    def workbook_id(self) -> str:
        """Hash the source path and checksum, retaining separate IDs for duplicate file content."""
        return hashlib.sha256(f"{self.relative_path}\0{self.checksum}".encode()).hexdigest()


def read_manifest(path: Path) -> list[ManifestEntry]:
    """Load the Phase 2.1 contract, rejecting malformed or duplicate source identifiers."""
    entries = []
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or not set(CSV_COLUMNS).issubset(reader.fieldnames):
            raise ValueError("Manifest is missing required Phase 2.1 columns")
        for row in reader:
            if any(row[key] is None for key in CSV_COLUMNS) or None in row:
                raise ValueError(f"Malformed manifest record at line {reader.line_num}")
            lineage = {key: row[key] for key in CSV_COLUMNS}
            name = lineage["relative_path"]
            path_parts = name.split("/")
            if any(part in ("", ".", "..") or ":" in part or "\\" in part for part in path_parts):
                raise ValueError(f"Invalid source path in manifest at line {reader.line_num}")
            path_key = os.path.normcase(name)
            if path_key in seen or path_parts[-1] != lineage["original_filename"]:
                raise ValueError(f"Duplicate path or filename mismatch at line {reader.line_num}")
            if not re.fullmatch(r"[a-f0-9]{64}", lineage["sha256"]):
                raise ValueError(f"Invalid source checksum at line {reader.line_num}")
            if not lineage["size_bytes"].isdecimal():
                raise ValueError(f"Invalid source size at line {reader.line_num}")
            year = int(lineage["fiscal_year"])
            quarter = int(lineage["quarter"]) if lineage["quarter"] else None
            release = Release(year, DatasetType(lineage["dataset_type"]), quarter)
            if quarter not in (None, 1, 2, 3, 4) or lineage["release_type"] != release.release_type:
                raise ValueError(f"Invalid release period at line {reader.line_num}")
            seen.add(path_key)
            entries.append(ManifestEntry(lineage, release))
    if not entries:
        raise ValueError("Manifest contains no source workbooks")
    return sorted(entries, key=lambda entry: entry.relative_path)


def normalize_header(value: str) -> str:
    """Normalize only for comparing headers, retaining Unicode letters and numbers."""
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\W_]+", "_", value).strip("_")


def peak_rss_bytes() -> int | None:
    """Read the current process working-set high-water mark where supported."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MemoryCounters(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
                (key, ctypes.c_size_t) for key in (
                    "peak_working_set", "working_set", "peak_paged_pool", "paged_pool",
                    "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile",
                )
            ]

        counters = MemoryCounters()
        counters.size = ctypes.sizeof(counters)
        current_process = ctypes.windll.kernel32.GetCurrentProcess
        current_process.restype = wintypes.HANDLE
        memory_info = ctypes.windll.psapi.GetProcessMemoryInfo
        memory_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
        if memory_info(current_process(), ctypes.byref(counters), counters.size):
            return counters.peak_working_set
    elif sys.platform in ("linux", "darwin"):
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024
    return None


def profile_issue(entry: ManifestEntry, severity: str, code: str, detail: str, sheet: SheetPart | None = None) -> Row:
    """Create a source-linked workbook or worksheet exception."""
    return {
        "scope": "worksheet" if sheet else "workbook", "workbook_id": entry.workbook_id,
        "relative_path": entry.relative_path, "fiscal_year": entry.release.fiscal_year,
        "quarter": entry.release.quarter, "dataset_type": entry.release.dataset_type,
        "worksheet_ordinal": sheet.ordinal if sheet else None, "worksheet_name": sheet.name if sheet else None,
        "severity": severity, "code": code, "detail": detail,
    }


def find_header(scan: WorksheetScan, shared: dict[int, str]) -> tuple[int | None, dict[str, str], str]:
    """Use the OFLC case-header anchor or a conservative leading text-row heuristic."""
    rows = []
    for row in scan.preview:
        values = {column: shared[int(value)] if kind == "s" else value for column, (kind, value, _) in row.cells.items()}
        text_only = all(kind in STRING_TYPES for kind, _, populated in row.cells.values() if populated)
        anchor = any(normalize_header(values[column]) in HEADER_ANCHORS for column, (kind, _, populated) in row.cells.items()
                     if populated and kind in STRING_TYPES)
        rows.append((row.number, values, text_only, anchor))

    anchored = [(number, values) for number, values, _, anchor in rows if anchor]
    if len(anchored) == 1:
        number, values = anchored[0]
        return number, values, "oflc_case_header"
    if len(anchored) > 1:
        return None, {}, "ambiguous"
    if not rows:
        return None, {}, "empty"
    first_number, first_values, first_text, _ = rows[0]
    if first_text and all(any(char.isalpha() for char in value) for value in first_values.values() if value.strip()):
        first_width = sum(bool(value.strip()) for value in first_values.values())
        if any(text_only and sum(bool(value.strip()) for value in values.values()) > first_width
               for _, values, text_only, _ in rows[1:]):
            return None, {}, "ambiguous"
        return first_number, first_values, "leading_text_row"
    return None, {}, "unresolved"


def sheet_labels(entry: ManifestEntry, sheet: SheetPart) -> list[Row]:
    """Report sheet visibility, additional tabs, and release-label discrepancies."""
    issues = []
    if sheet.ordinal > 1 or sheet.kind != "worksheet":
        issues.append(profile_issue(entry, "warning", "unexpected_sheet", "Additional tab or non-worksheet sheet type", sheet))
    if sheet.visibility != "visible":
        issues.append(profile_issue(entry, "warning", "hidden_sheet", f"Sheet visibility is {sheet.visibility}", sheet))
    year = re.search(r"(?i)(?:^|[^a-z0-9])fy[ _-]*(\d{4})(?!\d)", sheet.name)
    quarter = re.search(r"(?i)(?:^|[_ .-]|(?<=\d))q([1-4])(?:$|[_ .-])", sheet.name)
    if year and int(year.group(1)) != entry.release.fiscal_year:
        issues.append(profile_issue(entry, "warning", "worksheet_fiscal_year_mismatch", "Worksheet name conflicts with manifest fiscal year", sheet))
    if quarter and entry.release.quarter is not None and int(quarter.group(1)) != entry.release.quarter:
        issues.append(profile_issue(entry, "warning", "worksheet_quarter_mismatch", "Worksheet name conflicts with manifest quarter", sheet))
    return issues


def summarize_sheet(
    entry: ManifestEntry, sheet: SheetPart, scan: WorksheetScan, shared: dict[int, str],
) -> tuple[Row, list[Row], list[Row]]:
    """Derive worksheet, column, and exception rows from compact streaming state."""
    header_row, header, detection = find_header(scan, shared)
    issues = []
    if detection in ("ambiguous", "unresolved"):
        issues.append(profile_issue(entry, "warning", f"{detection}_header", "Header and data row count could not be established", sheet))
    elif detection == "empty":
        issues.append(profile_issue(entry, "warning", "empty_worksheet", "Worksheet contains no populated cells", sheet))
    elif detection == "leading_text_row":
        issues.append(profile_issue(entry, "warning", "heuristic_header", "Used leading text row without OFLC case-header anchor", sheet))

    header_rows = sum(row.number <= header_row for row in scan.preview) if header_row is not None else 0
    data_rows = scan.nonempty_rows - header_rows if header_row is not None or not scan.nonempty_rows else None
    data_columns = scan.columns_after_preview | {
        column for row in scan.preview if header_row is not None and row.number > header_row
        for column, (_, _, populated) in row.cells.items() if populated
    }
    positions = [column_number(column) for column in scan.columns]
    width = max(positions, default=0)
    observed = (scan.first_nonempty_row, min(positions), scan.last_nonempty_row, width) if positions else None
    declared = normalized_dimension(scan.declared_dimension)
    if scan.declared_dimension and declared != observed and (positions or declared != (1, 1, 1, 1)):
        issues.append(profile_issue(entry, "warning", "dimension_mismatch", "Declared range differs from populated cell bounds", sheet))

    exact = Counter(value for value in header.values() if value.strip())
    aliases: dict[str, set[str]] = defaultdict(set)
    for value in exact:
        if normalized := normalize_header(value):
            aliases[normalized].add(value)
    columns = []
    normalized_schema: list[str] = []
    for ordinal in range(1, width + 1):
        letter = column_letter(ordinal)
        original = header.get(letter, "")
        normalized = normalize_header(original)
        normalized_schema.append(normalized)
        columns.append({
            "workbook_id": entry.workbook_id, "worksheet_name": sheet.name, "worksheet_ordinal": sheet.ordinal,
            "column_ordinal": ordinal, "column_letter": letter, "original_column_name": original if header_row else None,
            "normalized_column_name": normalized if header_row else None,
            "blank_header": not original.strip() if header_row else None,
            "duplicate_header": exact[original] > 1 if header_row else None,
            "normalized_name_collision": len(aliases.get(normalized, ())) > 1 if header_row else None,
            "observed_populated": letter in scan.columns, "populated_in_data": letter in data_columns if data_rows is not None else None,
        })
    for flag in ("blank_header", "duplicate_header", "normalized_name_collision"):
        affected = sum(bool(column[flag]) for column in columns)
        if affected:
            issues.append(profile_issue(entry, "warning", flag, f"{affected} affected column positions", sheet))
    schema = json.dumps(normalized_schema, ensure_ascii=False, separators=(",", ":"))
    return {
        "declared_dimension": scan.declared_dimension, "observed_dimension": (
            f"{column_letter(observed[1])}{observed[0]}:{column_letter(observed[3])}{observed[2]}" if observed else ""
        ),
        "declared_row_end": declared[2] if declared else None, "declared_column_end": declared[3] if declared else None,
        "observed_row_end": scan.last_nonempty_row, "observed_column_end": width, "header_row": header_row,
        "header_detection": detection, "nonempty_data_rows": data_rows, "nonempty_rows": scan.nonempty_rows,
        "physical_rows": scan.physical_rows, "last_physical_row": scan.last_physical_row,
        "blank_rows": scan.last_physical_row - scan.nonempty_rows, "blank_physical_rows": scan.physical_rows - scan.nonempty_rows,
        "implicit_blank_rows": scan.last_physical_row - scan.physical_rows, "actual_column_count": width,
        "populated_column_count": len(positions),
        "schema_sha256": hashlib.sha256(schema.encode()).hexdigest() if header_row is not None else None,
    }, columns, issues


def profile_sheet(
    archive: ZipFile, entry: ManifestEntry, sheet: SheetPart, string_part: str | None, flags: bytearray, timestamp: str,
) -> tuple[Row, list[Row], list[Row]]:
    """Profile a declared sheet and retain its identity even if its XML fails."""
    started = time.perf_counter()
    issues = sheet_labels(entry, sheet)
    row: Row = dict.fromkeys(WORKSHEET_COLUMNS)
    row.update(workbook_id=entry.workbook_id, worksheet_name=sheet.name, worksheet_ordinal=sheet.ordinal,
               visibility=sheet.visibility, sheet_kind=sheet.kind, xml_part=sheet.part, profiled_at_utc=timestamp)
    columns = []
    status = "profiled"
    try:
        if sheet.part is None:
            raise ValueError("No internal package part for the sheet declaration")
        if sheet.kind != "worksheet":
            status = "unsupported"
            issues.append(profile_issue(entry, "error", "unsupported_sheet", "Sheet is not a worksheet XML part", sheet))
        else:
            with archive.open(sheet.part) as stream:
                scan = scan_stream(stream, flags)
            indices = {int(value) for row_preview in scan.preview for kind, value, _ in row_preview.cells.values() if kind == "s"}
            row_data, columns, scan_issues = summarize_sheet(entry, sheet, scan, resolve_shared_labels(archive, string_part, indices))
            row.update(row_data)
            issues.extend(scan_issues)
    except WORKBOOK_ERRORS as exc:
        status = "failed"
        issues.append(profile_issue(entry, "error", "worksheet_read_failed", error_detail(exc), sheet))
    if status == "profiled" and issues:
        status = "profiled_with_warnings"
    row.update(processing_seconds=round(time.perf_counter() - started, 6), profiling_status=status,
               error_count=sum(issue["severity"] == "error" for issue in issues),
               warning_count=sum(issue["severity"] == "warning" for issue in issues))
    return row, columns, issues


def error_detail(exc: Exception) -> str:
    """Return an exception description without an OS error's absolute source path."""
    return exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)


def write_json_atomic(path: Path, payload: object) -> None:
    """Write a checkpoint or report atomically in its destination directory."""
    with ExitStack() as cleanup:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            staged = Path(stream.name)
            cleanup.callback(staged.unlink, missing_ok=True)
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        staged.replace(path)


def source_stat_key(path: Path) -> tuple[int, int, int, int]:
    """Detect changes to the source identity or metadata during reads."""
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def read_checkpoint(path: Path, entry: ManifestEntry) -> WorkbookProfile | None:
    """Reuse only a readable complete result with matching version, identity, and lineage."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc["version"] != PROFILER_VERSION or doc["checksum"] != entry.checksum:
            return None
        result = doc["profile"]
        workbook = result["workbook"]
        if (workbook["workbook_id"] != entry.workbook_id or workbook["profiling_status"] not in
                ("profiled", "profiled_with_warnings") or any(workbook[key] != value for key, value in entry.lineage.items())):
            return None
        if not all(isinstance(result[key], list) for key in ("worksheets", "columns", "exceptions")):
            return None
        sheets = result["worksheets"]
        if (len(sheets) != workbook["sheet_count"] or
                sum(sheet["actual_column_count"] for sheet in sheets) != len(result["columns"])):
            return None
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return None


def profile_workbook(
    raw_root: Path, entry: ManifestEntry, checkpoint_dir: Path, resume: bool,
) -> tuple[WorkbookProfile, bool]:
    """Verify source bytes, load compatible work or profile one workbook and checkpoint it."""
    started = time.perf_counter()
    timestamp = utc_timestamp(datetime.now(UTC))
    workbook: Row = dict.fromkeys(WORKBOOK_COLUMNS)
    workbook.update(entry.lineage, workbook_id=entry.workbook_id, profiled_at_utc=timestamp)
    profile: WorkbookProfile = {"workbook": workbook, "worksheets": [], "columns": [], "exceptions": []}
    issues = profile["exceptions"]
    checkpoint_path = checkpoint_dir / f"{entry.workbook_id}.json"
    root = raw_root.resolve()
    stage = "source_validation_failed"
    try:
        path = (root / entry.relative_path).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("Manifest entry must resolve to a file inside the raw root")
        before = source_stat_key(path)
        if sha256_file(path) != entry.checksum or source_stat_key(path) != before:
            stage = "source_checksum_mismatch"
            raise ValueError("Source differs from the stable Phase 2.1 manifest checksum")
        if resume and (cached := read_checkpoint(checkpoint_path, entry)) is not None:
            return cached, True
        stage = "workbook_read_failed"
        if path.suffix.lower() not in {".xlsx", ".xlsm", ".xltx", ".xltm"}:
            raise ValueError("Workbook format is outside the supported XML spreadsheet family")
        workbook["workbook_format"] = path.suffix.lower().removeprefix(".")
        with ZipFile(path) as archive:
            parts = workbook_parts(archive)
            workbook["sheet_count"] = len(parts.sheets)
            workbook["worksheet_count"] = sum(sheet.kind == "worksheet" for sheet in parts.sheets)
            try:
                flags = bytearray(bool(value.strip()) for value in shared_strings(archive, parts.shared_strings)) if parts.shared_strings else bytearray()
            except WORKBOOK_ERRORS as exc:
                issues.append(profile_issue(entry, "error", "shared_strings_failed", error_detail(exc)))
                flags = bytearray()
            for sheet in parts.sheets:
                sheet_row, columns, sheet_issues = profile_sheet(archive, entry, sheet, parts.shared_strings, flags, timestamp)
                profile["worksheets"].append(sheet_row)
                profile["columns"].extend(columns)
                issues.extend(sheet_issues)
        if source_stat_key(path) != before:
            profile["worksheets"].clear()
            profile["columns"].clear()
            workbook.update(sheet_count=None, worksheet_count=None)
            stage = "source_changed_during_profile"
            raise ValueError("Workbook metadata changed during profiling")
    except WORKBOOK_ERRORS as exc:
        issues.append(profile_issue(entry, "error", stage, error_detail(exc)))

    errors = sum(issue["severity"] == "error" for issue in issues)
    warnings = len(issues) - errors
    profiled = sum(sheet["profiling_status"] in ("profiled", "profiled_with_warnings") for sheet in profile["worksheets"])
    data_counts = [sheet["nonempty_data_rows"] for sheet in profile["worksheets"] if sheet["nonempty_data_rows"] is not None]
    workbook.update(
        profiled_worksheet_count=profiled, processing_seconds=round(time.perf_counter() - started, 6),
        process_peak_rss_bytes=peak_rss_bytes(), error_count=errors, warning_count=warnings,
        nonempty_data_rows=sum(data_counts) if data_counts else None,
        profiling_status=("partial" if profiled else "failed") if errors else ("profiled_with_warnings" if warnings else "profiled"),
    )
    if not errors:
        try:
            write_json_atomic(checkpoint_path, {"version": PROFILER_VERSION, "checksum": entry.checksum, "profile": profile})
        except OSError as exc:
            issues.append(profile_issue(entry, "warning", "checkpoint_write_failed", error_detail(exc)))
            workbook.update(warning_count=warnings + 1, profiling_status="profiled_with_warnings")
    return profile, False


def make_summary(
    profiles: Sequence[WorkbookProfile], layouts: list[Row], issues: list[Row],
    manifest_count: int, reused: int, seconds: float, timestamp: str,
) -> Row:
    """Reconcile outstanding exceptions, source counts, worksheet totals, and release volumes."""
    books = [profile["workbook"] for profile in profiles]
    sheets = [sheet for profile in profiles for sheet in profile["worksheets"]]
    columns = [column for profile in profiles for column in profile["columns"]]
    book_by_id = {book["workbook_id"]: book for book in books}
    status = Counter(book["profiling_status"] for book in books)
    availability = Counter(layout["reference_availability"] for layout in layouts)
    volumes: dict[str, Counter] = {"fiscal_year": Counter(), "dataset_type": Counter()}
    for book in books:
        for dimension, counts in volumes.items():
            counts[str(book[dimension])] += book["nonempty_data_rows"] or 0
    profiled_sheets = [sheet for sheet in sheets if sheet["profiling_status"] in ("profiled", "profiled_with_warnings")]
    widths = [sheet["actual_column_count"] for sheet in profiled_sheets]
    largest = sorted(profiled_sheets, key=lambda sheet: -(sheet["nonempty_data_rows"] or 0))[:5]
    scans = [(datetime.fromisoformat(book["profiled_at_utc"]), book["processing_seconds"]) for book in books]
    scan_span_seconds = (max(start + timedelta(seconds=duration) for start, duration in scans)
                         - min(start for start, _ in scans)).total_seconds()
    return {
        "profiler_version": PROFILER_VERSION, "profile_run_started_at_utc": timestamp,
        "row_count_unit": "raw release observations", "manifest_workbook_count": manifest_count,
        "selected_workbook_count": len(books), "workbooks_successfully_profiled": status["profiled"] + status["profiled_with_warnings"],
        "workbooks_failed": status["failed"], "workbooks_partial": status["partial"], "checkpoints_reused": reused,
        "worksheets_declared": sum(book["worksheet_count"] or 0 for book in books), "sheet_records": len(sheets),
        "worksheets_profiled": len(profiled_sheets), "column_records": len(columns),
        "worksheets_with_unresolved_row_count": sum(sheet["nonempty_data_rows"] is None for sheet in profiled_sheets),
        "nonempty_data_rows": sum(sheet["nonempty_data_rows"] or 0 for sheet in profiled_sheets),
        "nonempty_rows": sum(sheet["nonempty_rows"] for sheet in profiled_sheets),
        "physical_rows": sum(sheet["physical_rows"] for sheet in profiled_sheets),
        "blank_physical_rows": sum(sheet["blank_physical_rows"] for sheet in profiled_sheets),
        "implicit_blank_rows": sum(sheet["implicit_blank_rows"] for sheet in profiled_sheets),
        "blank_rows": sum(sheet["blank_rows"] for sheet in profiled_sheets),
        "run_duration_seconds": round(seconds, 6), "recorded_scan_span_seconds": round(scan_span_seconds, 6),
        "workbook_processing_seconds": round(sum(book["processing_seconds"] for book in books), 6),
        "run_peak_rss_bytes": peak_rss_bytes(),
        "profiling_peak_rss_bytes": max((book["process_peak_rss_bytes"] or 0 for book in books), default=0) or None,
        "row_counts_by_fiscal_year": dict(sorted(volumes["fiscal_year"].items())),
        "row_counts_by_dataset_type": dict(sorted(volumes["dataset_type"].items())),
        "row_counts_by_release": [{key: book[key] for key in (
            "workbook_id", "relative_path", "fiscal_year", "quarter", "release_type", "dataset_type", "nonempty_data_rows", "profiling_status",
        )} for book in books],
        "largest_worksheets": [{"relative_path": book_by_id[sheet["workbook_id"]]["relative_path"], **{
            key: sheet[key] for key in ("worksheet_name", "nonempty_data_rows", "actual_column_count")
        }} for sheet in largest],
        "minimum_column_count": min(widths, default=None), "maximum_column_count": max(widths, default=None),
        "distinct_observed_schemas": len({sheet["schema_sha256"] for sheet in profiled_sheets if sheet["schema_sha256"]}),
        "multiple_worksheet_workbooks": [book["relative_path"] for book in books if (book["worksheet_count"] or 0) > 1],
        "blank_headers": sum(column["blank_header"] is True for column in columns),
        "duplicate_headers": sum(column["duplicate_header"] is True for column in columns),
        "normalized_header_collisions": sum(column["normalized_name_collision"] is True for column in columns),
        "reference_availability": dict(sorted(availability.items())),
        "reference_available_by_dataset_type": dict(Counter(layout["dataset_type"] for layout in layouts
                                                           if layout["reference_availability"] == "available_local")),
        "reference_releases_mapped": sum(layout["mapping_confidence"] == "high" and layout["reference_availability"] != "ambiguous_local"
                                         for layout in layouts),
        "reference_releases_mapped_local": sum(layout["mapping_confidence"] == "high" and layout["reference_availability"] == "available_local"
                                               for layout in layouts),
        "reference_releases_unresolved": sum(layout["mapping_confidence"] != "high" or layout["reference_availability"] == "ambiguous_local"
                                             for layout in layouts),
        "exception_counts": dict(sorted(Counter(issue["code"] for issue in issues).items())),
    }


def write_reports(
    output: Path, profiles: Sequence[WorkbookProfile], layouts: list[Row], issues: list[Row], summary: Row,
) -> None:
    """Stage every CSV, then publish CSVs and an auditable summary of the matching hashes."""
    reports = (
        ("workbook_inventory.csv", WORKBOOK_COLUMNS, (profile["workbook"] for profile in profiles)),
        ("worksheet_inventory.csv", WORKSHEET_COLUMNS, (row for profile in profiles for row in profile["worksheets"])),
        ("column_inventory.csv", COLUMN_COLUMNS, (row for profile in profiles for row in profile["columns"])),
        ("record_layout_inventory.csv", LAYOUT_COLUMNS, layouts),
        ("workbook_profile_exceptions.csv", EXCEPTION_COLUMNS, issues),
    )
    with ExitStack() as cleanup:
        staged_reports = {}
        for filename, fields, records in reports:
            with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=output, delete=False) as stream:
                staged = Path(stream.name)
                cleanup.callback(staged.unlink, missing_ok=True)
                writer = csv.DictWriter(stream, fields)
                writer.writeheader()
                writer.writerows(records)
                staged_reports[filename] = staged
        summary["csv_sha256"] = {name: sha256_file(path) for name, path in staged_reports.items()}
        for filename, staged in staged_reports.items():
            staged.replace(output / filename)
        write_json_atomic(output / SUMMARY_NAME, summary)


def profile_entries(
    selected: Sequence[ManifestEntry], raw_root: Path, checkpoints: Path, resume: bool, workers: int,
) -> tuple[list[WorkbookProfile], int, bool]:
    """Run independently checkpointed tasks and restore manifest order for publication."""
    completed: dict[str, WorkbookProfile] = {}
    reused = 0
    fell_back = False

    def collect(result: tuple[WorkbookProfile, bool]) -> None:
        nonlocal reused
        profile, was_reused = result
        workbook = profile["workbook"]
        completed[str(workbook["workbook_id"])] = profile
        reused += was_reused
        log_event(logging.INFO, "workbook_profile_finished", relative_path=workbook["relative_path"],
                  status=workbook["profiling_status"], rows=workbook["nonempty_data_rows"],
                  seconds=workbook["processing_seconds"], checkpoint_reused=was_reused)

    if workers > 1:
        try:
            with ProcessPoolExecutor(max_workers=workers) as executor:
                by_size = sorted(selected, key=lambda entry: -int(entry.lineage["size_bytes"]))
                futures = [executor.submit(profile_workbook, raw_root, entry, checkpoints, resume) for entry in by_size]
                for future in as_completed(futures):
                    collect(future.result())
        except (BrokenProcessPool, OSError) as exc:
            log_event(logging.WARNING, "worker_pool_failed", detail=error_detail(exc))
            fell_back = True
            resume = True

    for entry in selected:
        if entry.workbook_id not in completed:
            log_event(logging.INFO, "workbook_profile_started", relative_path=entry.relative_path)
            collect(profile_workbook(raw_root, entry, checkpoints, resume))
    return [completed[entry.workbook_id] for entry in selected], reused, fell_back


def run(args: argparse.Namespace) -> int:
    """Execute a filtered or complete run with shared per-workbook checkpoints."""
    started = time.perf_counter()
    timestamp = utc_timestamp(datetime.now(UTC))
    entries = read_manifest(args.manifest)
    selected = [entry for entry in entries if (
        (args.workbook is None or args.workbook in (entry.relative_path, entry.lineage["original_filename"]))
        and (args.fiscal_year is None or args.fiscal_year == entry.release.fiscal_year)
        and (args.dataset_type is None or args.dataset_type == entry.release.dataset_type)
    )]
    if not selected or (args.workbook and len(selected) != 1):
        raise ValueError("Filters matched no workbooks or an ambiguous workbook name; use a manifest-relative path")
    output = args.output_dir.resolve()
    if any(output.is_relative_to(root.resolve()) for root in (RAW_ROOT, args.raw_root, REFERENCE_ROOT, args.reference_root)):
        raise ValueError("Report destination must be outside the source and reference trees")
    checkpoint_dir = (output / CHECKPOINT_DIR).resolve()
    if checkpoint_dir.parent != output:
        raise ValueError("Checkpoint directory must reside inside the report directory")
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    if any((args.workbook, args.fiscal_year, args.dataset_type)):
        subset = hashlib.sha256(json.dumps([entry.workbook_id for entry in selected]).encode()).hexdigest()[:16]
        subset_output = (output / "workbook_profile_subsets" / subset).resolve()
        if not subset_output.is_relative_to(output):
            raise ValueError("Subset report directory must reside inside the report directory")
        output = subset_output
        output.mkdir(parents=True, exist_ok=True)
    workers = min(args.workers, len(selected))
    log_event(logging.INFO, "workbook_profile_run_started", selected_workbooks=len(selected), workers=workers)
    profiles, reused, fell_back = profile_entries(selected, args.raw_root, checkpoint_dir, not args.no_resume, workers)

    layouts = record_layout_inventory(args.reference_root, (entry.release for entry in selected))
    issues = [issue for profile in profiles for issue in profile["exceptions"]]
    issues.extend({
        "scope": "record_layout", "fiscal_year": layout["fiscal_year"], "quarter": layout["quarter"],
        "dataset_type": layout["dataset_type"], "severity": "warning",
        "code": "reference_period_conflict" if layout["mapping_confidence"] == "conflicting" else layout["reference_availability"],
        "detail": layout["mapping_exception"], "relative_path": layout["reference_path"],
    } for layout in layouts if layout["mapping_exception"])
    summary = make_summary(profiles, layouts, issues, len(entries), reused, time.perf_counter() - started, timestamp)
    summary["workers"] = workers
    summary["worker_pool_fell_back_to_sequential"] = fell_back
    write_reports(output, profiles, layouts, issues, summary)
    print(f"Profiled {summary['workbooks_successfully_profiled']}/{len(selected)} workbooks, "
          f"{summary['worksheets_profiled']} worksheets, {summary['nonempty_data_rows']:,} raw release observations")
    print(f"Reports in {output}")
    return ExitCode.VALIDATION_FAILED if any(issue["severity"] == "error" for issue in issues) else ExitCode.OK


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, run profiling, and report fatal invocation or publication failures."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=OUTPUT_DIR / CSV_NAME)
    parser.add_argument("--raw-root", type=Path, default=RAW_ROOT)
    parser.add_argument("--reference-root", type=Path, default=REFERENCE_ROOT)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--workbook", help="manifest-relative path or unique original filename")
    parser.add_argument("--fiscal-year", type=int)
    parser.add_argument("--dataset-type", choices=list(DatasetType))
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1, help="bounded workbook processes; default: 1")
    parser.add_argument("--no-resume", action="store_true", help="reprofile sources even if compatible checkpoints exist")
    logging.basicConfig(format="%(message)s", level=logging.INFO)
    try:
        return run(parser.parse_args(argv))
    except (OSError, RuntimeError, ValueError, csv.Error) as exc:
        log_event(logging.ERROR, "profiling_failed", detail=error_detail(exc))
        return ExitCode.EXECUTION_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
