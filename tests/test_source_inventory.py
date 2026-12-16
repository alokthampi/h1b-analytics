"""Exercise source inventory behavior with lightweight synthetic workbooks."""

import csv
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from data_engineering.common import source_inventory as inventory
from data_engineering.common.source_inventory import DatasetType, Release, ReleaseType


def make_file(root: Path, name: str, payload: bytes = b"synthetic workbook") -> Path:
    """Create a stand-in file whose bytes can be independently checked."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


@pytest.mark.parametrize(
    ("filename", "year", "quarter", "dataset"),
    [
        ("H-1B_Disclosure_Data_FY17.xlsx", 2017, None, DatasetType.DISCLOSURE),
        ("H-1B_Disclosure_Data_FY2018_EOY.xlsx", 2018, None, DatasetType.DISCLOSURE),
        ("H-1B FY2019.xlsx", 2019, None, DatasetType.DISCLOSURE),
        ("LCA_FY2020_Q1.xlsx", 2020, 1, DatasetType.DISCLOSURE),
        ("LCA_FY2020_AppendixA.xlsx", 2020, None, DatasetType.APPENDIX_A),
        ("H-1B_H-1B1_E-3_Worksites_FY2020.xlsx", 2020, None, DatasetType.WORKSITES),
        ("LCA_Worksites_FY2021.xlsx", 2021, None, DatasetType.WORKSITES),
        ("LCA Appendix-A FY22 Quarter 4.XLSX", 2022, 4, DatasetType.APPENDIX_A),
        ("LCA_Dislclosure_Data_FY2026_Q4.xlsx", 2026, 4, DatasetType.DISCLOSURE),
        ("LCA_Disclosure_Data_FY 2026_Annual.xlsx", 2026, None, DatasetType.DISCLOSURE),
    ],
)
def test_classify_supported_names(filename: str, year: int, quarter: int | None, dataset: DatasetType) -> None:
    classification = inventory.classify_filename(filename)
    assert classification.release == Release(year, dataset, quarter)
    assert classification.release_type == (ReleaseType.ANNUAL if quarter is None else ReleaseType.QUARTERLY)
    assert not classification.reasons


@pytest.mark.parametrize(
    "filename",
    [
        "LCA_FY2024_Q4.xlsx",
        "LCA_Worksites_FY2024.xlsx",
        "LCA_Disclosure_Data_FY2020.xlsx",
        "H-1B_Disclosure_Data_FY18_QX.xlsx",
        "LCA_Disclosure_Data_FY2026_Q5.xlsx",
        "LCA_Disclosure_Data_FY2026_Q1_Q4.xlsx",
        "LCA_Disclosure_Data_FY2026_Q4_EOY.xlsx",
        "LCA_Disclosure_Data_FY2025_FY2026_Q4.xlsx",
        "LCA_Worksites_Appendix_A_FY2026_Q4.xlsx",
        "LCA_Disclosure_Data_FY206_Q4.xlsx",
        "LCA_Disclosure_Data_FY0000_Q4.xlsx",
        "LCA_Disclosure_Data_Q4.xlsx",
        "PERM_Disclosure_Data_FY2026_Q4.xlsx",
    ],
)
def test_classify_unknown_names(filename: str) -> None:
    classification = inventory.classify_filename(filename)
    assert classification.release is None
    assert classification.reasons


def test_inventory_reconciles_duplicates_missing_and_unexpected(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    first_name = "FY2026/Q3/LCA_Disclosure_Data_FY2026_Q1.xlsx"
    second_name = "FY2025/LCA_Disclosure_Data_FY2026_Q1 (1).XLSX"
    third_name = "FY2026/LCA_Disclosure_Data_FY2026_Q3.xls"
    payload = b"fixture bytes\0" * 110_000
    first = make_file(raw_root, first_name, payload)
    second = make_file(raw_root, second_name, payload)
    make_file(raw_root, third_name, b"other")
    make_file(raw_root, "FY2026/~$LCA_Disclosure_Data_FY2026_Q1.xlsx")
    make_file(raw_root, "FY2026/notes.txt")
    make_file(raw_root, "FY2026/mystery.xlsx")
    expected = frozenset({Release(2026, DatasetType.DISCLOSURE, q) for q in (1, 2)})
    expected_hash = hashlib.sha256(payload).hexdigest()

    workbooks, summary = inventory.inventory_sources(raw_root, expected)

    assert len(workbooks) == summary["actual_file_count"] == summary["files_with_checksum"] == 4
    assert summary["expected_file_count"] == 2
    assert summary["status"] == "validation_failed"
    assert summary["duplicate_checksum_groups"] == [{"sha256": expected_hash, "relative_paths": [second_name, first_name]}]
    assert summary["missing_releases"][0]["quarter"] == 2
    assert [(item["quarter"], item["actual"], item["expected"]) for item in summary["unexpected_releases"]] == [
        (1, 2, 1), (3, 1, 0),
    ]
    assert {issue["relative_path"] for issue in summary["unexpected_files"]} == {third_name, "FY2026/notes.txt"}
    assert summary["unknown_classifications"][0]["relative_path"] == "FY2026/mystery.xlsx"
    assert {issue["relative_path"] for issue in summary["fiscal_year_discrepancies"]} == {
        second_name, "FY2026/mystery.xlsx",
    }
    assert summary["quarter_discrepancies"][0]["relative_path"] == first_name
    assert summary["excluded_excel_lock_files"] == ["FY2026/~$LCA_Disclosure_Data_FY2026_Q1.xlsx"]
    assert summary["total_size_bytes"] == 2 * len(payload) + len(b"other") + len(b"synthetic workbook")
    assert summary["counts_by_quarter"]["Q2"] == {"actual": 0, "expected": 1}
    assert summary["counts_by_dataset_type"]["unknown"] == {"actual": 1, "expected": 0}
    assert first.read_bytes() == second.read_bytes() == payload


def test_checksum_reads_bounded_chunks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class CheckedReader:
        """Fail if the hasher asks for an unbounded read."""

        def __enter__(self) -> "CheckedReader":
            return self

        def __exit__(self, *exc_info: object) -> None:
            pass

        def read(self, size: int) -> bytes:
            assert size == inventory.HASH_CHUNK_SIZE
            return next(chunks)

    filename = tmp_path / "synthetic.xlsx"
    chunks = iter((b"first", b"second", b""))
    monkeypatch.setattr(Path, "open", lambda path, mode: CheckedReader())
    assert inventory.sha256_file(filename) == hashlib.sha256(b"firstsecond").hexdigest()


@pytest.mark.parametrize("failure", ["unreadable", "changed"])
def test_checksum_failure_keeps_row_and_marks_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    source = make_file(tmp_path, "FY2017/H-1B_Disclosure_Data_FY17.xlsx")
    original_digest = inventory.sha256_file

    def fail_checksum(path: Path) -> str:
        if failure == "unreadable":
            raise PermissionError("cannot open workbook")
        checksum = original_digest(path)
        path.write_bytes(b"size changes during hashing")
        return checksum

    monkeypatch.setattr(inventory, "sha256_file", fail_checksum)
    workbooks, summary = inventory.inventory_sources(tmp_path, frozenset({Release(2017, DatasetType.DISCLOSURE)}))

    assert workbooks[0].sha256 is None
    assert workbooks[0].size_bytes == len(b"synthetic workbook")
    assert summary["status"] == "incomplete"
    assert not summary["missing_releases"]
    assert summary["files_with_checksum"] == 0
    assert summary["errors"][0]["relative_path"] == source.relative_to(tmp_path).as_posix()
    assert summary["errors"][0]["stage"] == "checksum"


def test_cli_reconciles_full_scope_and_writes_reports(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    raw_root = tmp_path / "raw"
    output_dir = tmp_path / "staging"
    for year in range(2017, 2027):
        if year < 2020:
            make_file(raw_root, f"FY{year}/H-1B_Disclosure_Data_FY{year}.xlsx", f"disclosure {year}".encode())
            continue
        for quarter in range(1, 5):
            make_file(raw_root, f"FY{year}/LCA_Disclosure_Data_FY{year}_Q{quarter}.xlsx", f"disclosure {year}-{quarter}".encode())
        for family in ("Worksites", "Appendix_A"):
            suffix = "_Q4" if year >= 2022 else ""
            make_file(raw_root, f"FY{year}/LCA_{family}_FY{year}{suffix}.xlsx", f"{family} {year}".encode())

    assert inventory.main(["--raw-root", str(raw_root), "--output-dir", str(output_dir)]) == inventory.ExitCode.OK

    with (output_dir / inventory.CSV_NAME).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    summary = json.loads((output_dir / inventory.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert len(rows) == summary["expected_file_count"] == summary["actual_file_count"] == 45
    assert reader.fieldnames == list(inventory.CSV_COLUMNS)
    assert summary["counts_by_dataset_type"] == {
        "disclosure": {"actual": 31, "expected": 31},
        "worksites": {"actual": 7, "expected": 7},
        "appendix_a": {"actual": 7, "expected": 7},
    }
    assert {key: counts["actual"] for key, counts in summary["counts_by_quarter"].items()} == {
        "annual": 7, "Q1": 7, "Q2": 7, "Q3": 7, "Q4": 17,
    }
    first = rows[0]
    assert first["original_filename"] == "H-1B_Disclosure_Data_FY2017.xlsx"
    assert first["relative_path"] == "FY2017/H-1B_Disclosure_Data_FY2017.xlsx"
    assert first["quarter"] == ""
    assert first["release_type"] == "annual"
    assert first["extension"] == ".xlsx"
    assert first["sha256"] == hashlib.sha256(b"disclosure 2017").hexdigest()
    assert float(first["size_mib"]) == round(int(first["size_bytes"]) / inventory.MIB, 6)
    assert datetime.fromisoformat(first["file_modified_at_utc"]).tzinfo == UTC
    assert datetime.fromisoformat(summary["inventory_executed_at_utc"]).tzinfo == UTC
    assert {row["inventory_executed_at_utc"] for row in rows} == {summary["inventory_executed_at_utc"]}
    assert summary["inventory_csv_sha256"] == hashlib.sha256((output_dir / inventory.CSV_NAME).read_bytes()).hexdigest()
    assert "45 actual / 45 expected" in capsys.readouterr().out


def test_cli_writes_validation_report_for_empty_tree(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    output_dir = tmp_path / "staging"

    assert inventory.main(["--raw-root", str(raw_root), "--output-dir", str(output_dir)]) == inventory.ExitCode.VALIDATION_FAILED
    summary = json.loads((output_dir / inventory.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert len(summary["missing_releases"]) == 45
    assert summary["actual_file_count"] == 0
    assert (output_dir / inventory.CSV_NAME).read_text(encoding="utf-8").splitlines() == [",".join(inventory.CSV_COLUMNS)]


def test_cli_rejects_missing_source_and_outputs_inside_raw(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    output_dir = tmp_path / "staging"
    assert inventory.main(["--raw-root", str(raw_root), "--output-dir", str(output_dir)]) == inventory.ExitCode.EXECUTION_ERROR
    assert not output_dir.exists()
    raw_root.mkdir()
    output_in_raw = raw_root / "staging"
    assert inventory.main(["--raw-root", str(raw_root), "--output-dir", str(output_in_raw)]) == inventory.ExitCode.EXECUTION_ERROR
    assert not output_in_raw.exists()


def test_cli_reports_scan_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw_root = tmp_path / "raw"
    output_dir = tmp_path / "staging"
    raw_root.mkdir()

    def unreadable_directory(path: Path, *, on_error):
        on_error(PermissionError(13, "cannot scan directory", str(path / "FY2026")))
        return iter(())

    monkeypatch.setattr(Path, "walk", unreadable_directory)
    assert inventory.main(["--raw-root", str(raw_root), "--output-dir", str(output_dir)]) == inventory.ExitCode.EXECUTION_ERROR
    summary = json.loads((output_dir / inventory.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert summary["status"] == "incomplete"
    assert summary["errors"] == [{"stage": "scan", "relative_path": "FY2026", "detail": "cannot scan directory"}]


def test_cli_preserves_existing_reports_if_staging_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw_root = tmp_path / "raw"
    output_dir = tmp_path / "staging"
    raw_root.mkdir()
    csv_report = make_file(output_dir, inventory.CSV_NAME, b"previous CSV")
    json_report = make_file(output_dir, inventory.SUMMARY_NAME, b"previous JSON")

    def fail_dump(*args: object, **kwargs: object) -> None:
        raise OSError("cannot write report")

    monkeypatch.setattr(json, "dump", fail_dump)
    assert inventory.main(["--raw-root", str(raw_root), "--output-dir", str(output_dir)]) == inventory.ExitCode.EXECUTION_ERROR
    assert csv_report.read_bytes() == b"previous CSV"
    assert json_report.read_bytes() == b"previous JSON"
    assert set(output_dir.iterdir()) == {csv_report, json_report}
