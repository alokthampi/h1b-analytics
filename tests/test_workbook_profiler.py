"""Test OOXML metadata profiling, source lineage, and recovery with synthetic inputs."""

import csv
import json
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.styles import Font

from data_engineering.common import workbook_profiler as profiler
from data_engineering.common.record_layouts import record_layout_inventory
from data_engineering.common.source_inventory import CSV_COLUMNS, DatasetType, ExitCode, Release, sha256_file


def create_workbook(path: Path) -> Workbook:
    """Save a small workbook with an anchored header and two data rows."""
    workbook = Workbook()
    workbook.active.title = "LCA"
    workbook.active.append(["CASE_NUMBER", "NAME"])
    workbook.active.append(["case-1", 0])
    workbook.active.append(["case-2", False])
    workbook.save(path)
    return workbook


def entry_for(path: Path, root: Path, *, year: int = 2025, quarter: int | None = 4) -> profiler.ManifestEntry:
    """Create a complete manifest record from a synthetic source path."""
    lineage = dict.fromkeys(CSV_COLUMNS, "")
    lineage.update(
        original_filename=path.name, relative_path=path.relative_to(root).as_posix(), fiscal_year=str(year),
        quarter=str(quarter) if quarter else "", release_type="quarterly" if quarter else "annual",
        dataset_type="disclosure", extension=path.suffix, sha256=sha256_file(path), size_bytes=str(path.stat().st_size),
        file_modified_at_utc="2026-01-01T00:00:00Z", inventory_executed_at_utc="2026-01-02T00:00:00Z",
    )
    return profiler.ManifestEntry(lineage, Release(year, DatasetType.DISCLOSURE, quarter))


def write_manifest(manifest: Path, *entries: profiler.ManifestEntry) -> None:
    """Write a Phase 2.1-compatible manifest for CLI tests."""
    with manifest.open("w", encoding="utf-8", newline="") as stream:
        records = csv.DictWriter(stream, fieldnames=CSV_COLUMNS)
        records.writeheader()
        records.writerows(entry.lineage for entry in entries)


def replace_parts(path: Path, replacements: dict[str, bytes], removed: set[str] | None = None) -> None:
    """Rewrite only synthetic ZIP parts to exercise edge cases OpenPyXL will not create."""
    with ZipFile(path) as source:
        contents = {name: source.read(name) for name in source.namelist() if name not in (removed or ())}
    with ZipFile(path, "w") as dest:
        for name, content in (contents | replacements).items():
            dest.writestr(name, content)


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    """Create isolated directories with the caller's temporary-directory setup."""
    raw, checkpoints = tmp_path / "raw", tmp_path / "checkpoints"
    raw.mkdir()
    checkpoints.mkdir()
    return raw, checkpoints


def test_single_worksheet_and_lineage(roots: tuple[Path, Path]) -> None:
    raw, checkpoints = roots
    path = raw / "single.xlsx"
    create_workbook(path)
    entry = entry_for(path, raw)
    result, reused = profiler.profile_workbook(raw, entry, checkpoints, resume=True)

    assert not reused
    assert result["workbook"]["workbook_format"] == "xlsx"
    assert result["workbook"]["worksheet_count"] == 1
    assert all(result["workbook"][key] == value for key, value in entry.lineage.items())
    assert result["worksheets"][0]["header_row"] == 1
    assert result["worksheets"][0]["nonempty_data_rows"] == 2
    assert result["worksheets"][0]["observed_dimension"] == "A1:B3"
    assert [column["original_column_name"] for column in result["columns"]] == ["CASE_NUMBER", "NAME"]
    assert all(column["populated_in_data"] for column in result["columns"])
    assert sha256_file(path) == entry.checksum


def test_hidden_empty_and_unexpected_worksheets(roots: tuple[Path, Path]) -> None:
    raw, checkpoints = roots
    path = raw / "multiple.xlsx"
    workbook = create_workbook(path)
    hidden = workbook.create_sheet("Internal")
    hidden.sheet_state = "hidden"
    hidden.append(["CASE_NUMBER", "NAME"])
    hidden.append(["case-9", "keep"])
    empty = workbook.create_sheet("Empty")
    empty.sheet_state = "veryHidden"
    workbook.save(path)

    result, _ = profiler.profile_workbook(raw, entry_for(path, raw), checkpoints, resume=False)
    worksheets = result["worksheets"]
    assert [sheet["worksheet_name"] for sheet in worksheets] == ["LCA", "Internal", "Empty"]
    assert [sheet["worksheet_ordinal"] for sheet in worksheets] == [1, 2, 3]
    assert [sheet["visibility"] for sheet in worksheets] == ["visible", "hidden", "veryHidden"]
    assert [sheet["nonempty_data_rows"] for sheet in worksheets] == [2, 1, 0]
    assert worksheets[-1]["actual_column_count"] == 0
    assert [issue["code"] for issue in result["exceptions"]].count("unexpected_sheet") == 2
    assert [issue["code"] for issue in result["exceptions"]].count("hidden_sheet") == 2


def test_sparse_formatted_rows_stale_dimensions_and_column_flags(roots: tuple[Path, Path]) -> None:
    raw, checkpoints = roots
    path = raw / "sparse.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["CASE_NUMBER", "   ", "Employer Name", "Employer Name", "EMPLOYER_NAME"])
    sheet["Z3"].font = Font(bold=True)
    sheet["A7"], sheet["F7"] = "case-2", False
    sheet["A10"] = "=1+2"
    sheet["B20"].font = Font(bold=True)
    workbook.save(path)
    with ZipFile(path) as source:
        xml = source.read("xl/worksheets/sheet1.xml")
    replace_parts(path, {"xl/worksheets/sheet1.xml": xml.replace(b'A1:Z20', b'A1:A2')})

    result, _ = profiler.profile_workbook(raw, entry_for(path, raw), checkpoints, resume=False)
    sheet_row = result["worksheets"][0]
    assert sheet_row["declared_dimension"] == "A1:A2"
    assert sheet_row["observed_dimension"] == "A1:F10"
    assert sheet_row["physical_rows"] == 5 and sheet_row["nonempty_rows"] == 3
    assert sheet_row["blank_physical_rows"] == 2 and sheet_row["implicit_blank_rows"] == 15
    assert sheet_row["blank_rows"] == 17 and sheet_row["nonempty_data_rows"] == 2
    summary = profiler.make_summary([result], [], result["exceptions"], 1, 0, 0, result["workbook"]["profiled_at_utc"])
    assert summary["physical_rows"] == summary["blank_physical_rows"] + summary["nonempty_rows"] == 5
    assert summary["blank_rows"] == summary["blank_physical_rows"] + summary["implicit_blank_rows"] == 17
    assert summary["nonempty_rows"] - summary["nonempty_data_rows"] == 1
    assert sheet_row["actual_column_count"] == 6 and sheet_row["populated_column_count"] == 5
    columns = result["columns"]
    assert columns[1]["blank_header"] and columns[1]["original_column_name"] == "   "
    assert not columns[1]["observed_populated"]
    assert columns[2]["duplicate_header"] and columns[3]["duplicate_header"]
    assert all(column["normalized_name_collision"] for column in columns[2:5])
    assert columns[-1]["blank_header"] and columns[-1]["populated_in_data"]
    assert not columns[2]["populated_in_data"]


def test_header_preamble_and_ambiguous_headers(roots: tuple[Path, Path]) -> None:
    raw, checkpoints = roots
    path = raw / "header.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"], sheet["A4"], sheet["B4"], sheet["A7"] = "Report title", "CASE_NUMBER", "NAME", "case-1"
    workbook.save(path)
    valid, _ = profiler.profile_workbook(raw, entry_for(path, raw), checkpoints, resume=False)
    assert valid["worksheets"][0]["header_row"] == 4
    assert valid["worksheets"][0]["nonempty_data_rows"] == 1
    sheet["A8"] = "CASE_NUMBER"
    workbook.save(path)
    ambiguous, _ = profiler.profile_workbook(raw, entry_for(path, raw), checkpoints, resume=False)
    assert ambiguous["worksheets"][0]["header_row"] is None
    assert ambiguous["workbook"]["nonempty_data_rows"] is None
    assert ambiguous["worksheets"][0]["header_detection"] == "ambiguous"
    assert all(column["blank_header"] is None for column in ambiguous["columns"])


def test_relationships_sparse_shared_and_inline_strings(roots: tuple[Path, Path]) -> None:
    raw, checkpoints = roots
    path = raw / "shared.xlsx"
    create_workbook(path)
    main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    with ZipFile(path) as source:
        relations = source.read("xl/_rels/workbook.xml.rels")
    relations = relations.replace(b'/xl/worksheets/sheet1.xml', b'data/custom.xml')
    relations = relations.replace(b'</Relationships>', b'<Relationship Id="rId99" '
                                  b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
                                  b'Target="common/strings.xml"/></Relationships>')
    worksheet = f'''<x:worksheet xmlns:x="{main_ns}"><x:dimension ref="A1:C10"/><x:sheetData>
        <x:row r="3"><x:c r="A3" t="s"><x:v>2</x:v></x:c><x:c r="C3" t="inlineStr">
          <x:is><x:r><x:t>Location</x:t></x:r><x:rPh><x:t>ignored</x:t></x:rPh></x:is></x:c></x:row>
        <x:row r="5"><x:c r="A5" t="s"><x:v>0</x:v></x:c></x:row>
        <x:row r="10"><x:c t="s"><x:v>1</x:v></x:c><x:c r="C10" t="inlineStr">
          <x:is><x:t>Dallas</x:t></x:is></x:c></x:row></x:sheetData></x:worksheet>'''.encode()
    strings = f'''<sst xmlns="{main_ns}"><si><t>  </t></si><si><t>case-1</t></si>
        <si><r><t>CASE</t></r><r><t>_NUMBER</t></r></si></sst>'''.encode()
    replace_parts(path, {"xl/_rels/workbook.xml.rels": relations, "xl/data/custom.xml": worksheet,
                         "xl/common/strings.xml": strings}, {"xl/worksheets/sheet1.xml"})

    result, _ = profiler.profile_workbook(raw, entry_for(path, raw), checkpoints, resume=False)
    sheet = result["worksheets"][0]
    assert sheet["xml_part"] == "xl/data/custom.xml"
    assert sheet["header_row"] == 3 and sheet["nonempty_data_rows"] == 1
    assert sheet["observed_dimension"] == "A3:C10" and sheet["physical_rows"] == 3
    assert [column["original_column_name"] for column in result["columns"]] == ["CASE_NUMBER", "", "Location"]


def test_checkpoint_restart_version_and_changed_source(roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    raw, checkpoints = roots
    path = raw / "checkpoint.xlsx"
    workbook = create_workbook(path)
    entry = entry_for(path, raw)
    original, reused = profiler.profile_workbook(raw, entry, checkpoints, resume=True)
    assert not reused
    checkpoint, = checkpoints.glob("*.json")
    resumed, reused = profiler.profile_workbook(raw, entry, checkpoints, resume=True)
    assert resumed == original and reused
    monkeypatch.setattr(profiler, "PROFILER_VERSION", "synthetic-next-version")
    _, reused = profiler.profile_workbook(raw, entry, checkpoints, resume=True)
    assert not reused
    assert json.loads(checkpoint.read_text(encoding="utf-8"))["version"] == "synthetic-next-version"
    workbook.active.append(["case-3", "next"])
    workbook.save(path)
    failed, reused = profiler.profile_workbook(raw, entry, checkpoints, resume=True)
    assert not reused and failed["workbook"]["profiling_status"] == "failed"
    assert failed["exceptions"][0]["code"] == "source_checksum_mismatch"
    changed, reused = profiler.profile_workbook(raw, entry_for(path, raw), checkpoints, resume=True)
    assert not reused and changed["workbook"]["nonempty_data_rows"] == 3
    assert changed["workbook"]["workbook_id"] != original["workbook"]["workbook_id"]


def test_partial_sheets_and_corrupt_and_missing_sources(tmp_path: Path, roots: tuple[Path, Path]) -> None:
    raw, _ = roots
    good = raw / "success.xlsx"
    create_workbook(good)
    partial = raw / "partial.xlsx"
    workbook = create_workbook(partial)
    workbook.create_sheet("Broken")
    workbook.save(partial)
    replace_parts(partial, {"xl/worksheets/sheet2.xml": b"<broken>"})
    corrupt = raw / "corrupt.xlsx"
    corrupt.write_bytes(b"not an OOXML ZIP")
    missing = raw / "missing.xlsx"
    create_workbook(missing)
    entries = [entry_for(path, raw) for path in (good, partial, corrupt, missing)]
    missing.unlink()
    manifest = tmp_path / "manifest.csv"
    write_manifest(manifest, *entries)
    output = tmp_path / "reports"

    assert profiler.main(["--manifest", str(manifest), "--raw-root", str(raw), "--output-dir", str(output),
                          "--reference-root", str(tmp_path / "no-references")]) == ExitCode.VALIDATION_FAILED
    summary = json.loads((output / profiler.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert (summary["workbooks_successfully_profiled"], summary["workbooks_partial"], summary["workbooks_failed"]) == (1, 1, 2)
    assert summary["worksheets_declared"] == summary["sheet_records"] == 3
    assert summary["worksheets_profiled"] == 2 and summary["nonempty_data_rows"] == 4
    assert summary["recorded_scan_span_seconds"] >= 0
    assert summary["reference_availability"] == {"missing_local": 1}
    assert summary["exception_counts"]["worksheet_read_failed"] == 1
    assert summary["exception_counts"]["source_validation_failed"] == 1
    assert summary["exception_counts"]["workbook_read_failed"] == 1
    assert len(list((output / profiler.CHECKPOINT_DIR).glob("*.json"))) == 1
    for filename, checksum in summary["csv_sha256"].items():
        assert sha256_file(output / filename) == checksum


def test_missing_manifest_and_reference_mapping(tmp_path: Path) -> None:
    output = tmp_path / "reports"
    assert profiler.main(["--manifest", str(tmp_path / "missing.csv"), "--output-dir", str(output)]) == ExitCode.EXECUTION_ERROR
    assert not output.exists()
    documents = tmp_path / "references"
    documents.mkdir()
    (documents / "H-1B_FY17_Record_Layout.pdf").write_bytes(b"synthetic reference")
    (documents / "LCA_Record_Layout_FY2025_Q4.pdf").write_bytes(b"synthetic reference")
    annual, q1, q4 = record_layout_inventory(documents, [
        Release(2017, DatasetType.DISCLOSURE), Release(2025, DatasetType.DISCLOSURE, 1),
        Release(2025, DatasetType.DISCLOSURE, 4),
    ])
    assert annual["mapping_confidence"] == "conflicting" and annual["reference_availability"] == "available_local"
    assert q1["reference_availability"] == "unverified" and not q1["reference_filename"]
    assert q4["reference_availability"] == "available_local" and q4["mapping_confidence"] == "high"
    verified, = record_layout_inventory(documents, [Release(2021, DatasetType.DISCLOSURE, 2)])
    assert verified["reference_availability"] == "missing_local"
    assert verified["official_source_url"].endswith("LCA_Record_Layout_FY2021_Q2.pdf")


def test_parallel_and_filtered_cli_keep_complete_results(tmp_path: Path, roots: tuple[Path, Path]) -> None:
    raw, _ = roots
    paths = [raw / "one.xlsx", raw / "two.xlsx"]
    for path in paths:
        create_workbook(path)
    manifest = tmp_path / "manifest.csv"
    write_manifest(manifest, entry_for(paths[0], raw, year=2024), entry_for(paths[1], raw))
    output = tmp_path / "reports"
    args = ["--manifest", str(manifest), "--raw-root", str(raw), "--output-dir", str(output)]
    process = subprocess.run([sys.executable, "-m", "data_engineering.common.workbook_profiler", "--workers", "2", *args],
                             check=True, capture_output=True, text=True, timeout=30)
    assert "Profiled 2/2" in process.stdout
    full = (output / profiler.SUMMARY_NAME).read_bytes()
    assert profiler.main([*args, "--fiscal-year", "2024"]) == ExitCode.OK
    subset, = (output / "workbook_profile_subsets").rglob(profiler.SUMMARY_NAME)
    summary = json.loads(subset.read_text(encoding="utf-8"))
    assert summary["selected_workbook_count"] == summary["checkpoints_reused"] == 1
    assert (output / profiler.SUMMARY_NAME).read_bytes() == full
