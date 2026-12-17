"""Verify checkpoint restart, invalidation and report reproduction end to end."""

from dataclasses import replace
from pathlib import Path
import time

from openpyxl import Workbook
import pytest

from data_engineering.common import row_quality
from data_engineering.common.source_inventory import sha256_file


def workbook_job(tmp_path: Path) -> row_quality.Job:
    """Create a source fixture with one row of each workbook-local key multiplicity."""
    raw = tmp_path / "raw"
    raw.mkdir()
    path = raw / "input.xlsx"
    source = Workbook()
    sheet = source.active
    sheet.append(["CASE_NUMBER", "EMPLOYER_NAME"])
    sheet.append(["I-200-12345-123456", "EXAMPLE"])
    sheet.append(["I-200-12345-123456", "EXAMPLE"])
    sheet.append([None, "Example"])
    source.save(path)
    return row_quality.Job(
        raw, tmp_path / "profiling",
        {
            "relative_path": "input.xlsx", "sha256": sha256_file(path), "size_bytes": path.stat().st_size,
            "workbook_id": "example-workbook", "worksheet_name": "Sheet", "worksheet_ordinal": "1",
            "xml_part": "xl/worksheets/sheet1.xml", "header_row": "1", "schema_id": "fixture-schema",
            "nonempty_data_rows": "3", "fiscal_year": "2024", "quarter": "4",
            "release_type": "quarterly", "dataset_type": "disclosure",
            "fields": [
                {"column_ordinal": "1", "normalized_column_name": "case_number", "original_column_name": "CASE_NUMBER"},
                {"column_ordinal": "2", "normalized_column_name": "employer_name", "original_column_name": "EMPLOYER_NAME"},
            ],
        },
        {"mapping_confidence": "high", "reference_availability": "available_local",
         "mapping_exception": "", "official_source_url": "https://example.invalid/layout.pdf"},
        {}, {}, ("visa_class",), {"version": "fixture", "categorical_top_n": 5, "rules": []},
        row_quality.Settings(batch_rows=2, shared_cache_mib=0), "fixture implementation",
    )


def test_checkpoint_recovery_and_evidence_integrity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Validate cache hits, modified sources, configuration changes, and failed scan recovery."""
    job = workbook_job(tmp_path)
    checkpoint, first, reused = row_quality.process(job)
    assert not reused
    original = row_quality.stage_workbook

    def must_not_scan(*args, **kwargs):
        raise AssertionError("a cache hit should never reparse a source worksheet")

    with monkeypatch.context() as patch:
        patch.setattr(row_quality, "stage_workbook", must_not_scan)
        assert row_quality.process(job, require_existing=True) == (checkpoint, first, True)
    config_change = replace(job, config={**job.config, "categorical_top_n": 7})
    version_change = replace(job, version_digest="changed implementation")
    assert len({config_change.checkpoint, version_change.checkpoint, job.checkpoint}) == 3
    with pytest.raises(ValueError, match="Verified checkpoint"):
        row_quality.process(config_change, require_existing=True)
    with job.source.open("ab") as stream:
        stream.write(b"modified")
    with pytest.raises(ValueError, match="SHA-256"):
        row_quality.process(job, require_existing=True)
    with job.source.open("r+b") as stream:
        stream.truncate(int(job.release["size_bytes"]))
    (checkpoint / "evidence.parquet").write_bytes(b"corrupt")
    assert row_quality.read_checkpoint(checkpoint) is None

    def fail_scan(source, target, *args, **kwargs):
        target.write_bytes(b"incomplete Parquet")
        raise RuntimeError("synthetic scan failure")

    monkeypatch.setattr(row_quality, "stage_workbook", fail_scan)
    with pytest.raises(RuntimeError, match="synthetic scan failure"):
        row_quality.process(job)
    assert not list(checkpoint.parent.glob("work-*"))
    assert row_quality.read_checkpoint(checkpoint) is None
    monkeypatch.setattr(row_quality, "stage_workbook", original)
    recovered_path, recovered, reused = row_quality.process(job)
    assert recovered_path == checkpoint and not reused
    assert recovered["artifacts"] == first["artifacts"]


def test_atomic_analytical_publication_replays_from_checkpoint(tmp_path: Path) -> None:
    """Check analytical byte identity, structural absence and evidence manifest verification."""
    job = workbook_job(tmp_path)
    path, data, reused = row_quality.process(job)
    first = row_quality.publish(job.output, "pilot", [(job, path, data, reused)], [], job.config, {}, {},
                                {"timer": time.perf_counter()})
    second = row_quality.publish(job.output, "pilot", [(job, path, data, True)], [], job.config, {}, {},
                                 {"timer": time.perf_counter()})
    assert first != second
    summary = row_quality.load(second / "profiling_summary.json")
    assert (first / "profiling_summary.json").read_bytes() == (second / "profiling_summary.json").read_bytes()
    for name, expected in summary["analytical_sha256"].items():
        assert (first / name).read_bytes() == (second / name).read_bytes()
        assert sha256_file(second / name) == expected
    assert row_quality.load(job.output / "pilot-latest.json")["path"] == second.relative_to(job.output).as_posix()
    columns = row_quality.read_csv(second / "column_quality_profile.csv")
    absent, = [row for row in columns if row["structurally_absent"] == "True"]
    assert (absent["normalized_column_name"], absent["eligible_release_observations"],
            absent["observations"], absent["missing_cells"]) == ("visa_class", "3", "0", "")
    assert columns[1]["case_variant_excess_values"] == "1"
    manifest = row_quality.load(second / "profiling_evidence_manifest.json")
    row_quality.verify_evidence_manifest(job.output, manifest)
    manifest["workbooks"][0]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="checksum mismatch"):
        row_quality.verify_evidence_manifest(job.output, manifest)

