"""Exercise Phase 2.3 evidence boundaries and report contracts."""

import csv
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from data_engineering.common import schema_analyzer as schema
from data_engineering.common.schema_layouts import read_layout


def release(year, quarter, names, *, family="disclosure"):
    """Make a small release with the same field contract as the analyzer."""
    return {
        "dataset_type": family, "fiscal_year": str(year), "quarter": str(quarter),
        "release_type": "quarterly" if quarter else "annual",
        "workbook_id": f"{family}-{year}-{quarter}", "worksheet_ordinal": "1",
        "schema_id": f"{family}-v1-{schema.fingerprint([name.lower() for name in names])}",
        "fields": [
            {"normalized_column_name": name.lower(), "original_column_name": name,
             "column_ordinal": str(ordinal), "populated_in_data": "False" if ordinal == 1 else "True"}
            for ordinal, name in enumerate(names, 1)
        ],
    }


def test_fingerprint_retains_order_and_blank_positions():
    assert schema.fingerprint(["case_number", ""]) != schema.fingerprint(["case_number"])
    assert schema.fingerprint(["case_number", "job"]) != schema.fingerprint(["job", "case_number"])


def test_comparison_separates_move_rename_and_original_label_change():
    old = release(2020, 4, ["CASE_NUMBER", "SOC_NAME", "job_title", "other"])
    new = release(2021, 1, ["other", "SOC_TITLE", "JOB_TITLE", "CASE_NUMBER"])
    changes, candidates = schema.compare_releases(old, new, {})
    assert {row["event"] for row in changes} == {
        "removed", "added", "reordered", "original_label_changed", "potential_rename",
    }
    assert len(candidates) == 1
    assert (candidates[0]["from_name"], candidates[0]["to_name"]) == ("soc_name", "soc_title")
    assert candidates[0]["review_status"] == "pending_review"
    assert candidates[0]["previous_workbook_id"] == old["workbook_id"]
    assert candidates[0]["workbook_id"] == new["workbook_id"]


def test_insertion_shifts_ordinals_without_reordering_shared_fields():
    old = release(2024, 1, ["CASE_NUMBER", "EMPLOYER_NAME"])
    new = release(2024, 2, ["CASE_NUMBER", "EMPLOYER_FEIN", "EMPLOYER_NAME"])
    changes, candidates = schema.compare_releases(old, new, {})
    assert [row["event"] for row in changes] == ["added", "ordinal_shift"]
    assert not candidates


def test_same_schema_can_change_original_labels():
    old = release(2020, 2, ["CASE_NUMBER"])
    new = release(2020, 3, ["case_number"])
    assert old["schema_id"] == new["schema_id"]
    changes, _ = schema.compare_releases(old, new, {})
    assert [row["event"] for row in changes] == ["original_label_changed"]


def test_collisions_do_not_produce_one_to_one_equivalence():
    old = release(2020, 1, ["SOC_NAME", "soc_name"])
    new = release(2020, 2, ["SOC_TITLE"])
    events, candidates = schema.compare_releases(old, new, {})
    assert not candidates
    assert events[0]["from_ordinal"] == "1|2"
    with pytest.raises(ValueError, match="Duplicate"):
        schema.index([{"name": "a"}, {"name": "a"}], "name")


def test_availability_separates_absent_and_no_nonblank():
    first = release(2021, 1, ["CASE_NUMBER", "SOC_TITLE"])
    second = release(2021, 2, ["CASE_NUMBER"])
    third = release(2022, 1, ["CASE_NUMBER"], family="worksites")
    matrix = schema.availability(first, {"case_number", "soc_title"})
    matrix += schema.availability(second, {"case_number", "soc_title"})
    matrix += schema.availability(third, {"case_number"})
    assert [row["data_population"] for row in matrix] == [
        "no_nonblank", "any_nonblank", "no_nonblank", "absent", "no_nonblank",
    ]
    assert all(row["null_count"] == "" for row in matrix)
    fy = schema.fy_availability([first, second, third], matrix)
    soc = [row for row in fy if row["normalized_column_name"] == "soc_title"]
    assert [(row["availability"], row["present_release_count"], row["absent_release_count"])
            for row in soc] == [("some_releases", 1, 1), ("no_release", 0, 0)]


def test_layout_extracts_split_field_area_and_keeps_pdf_pages(monkeypatch):
    records = [["", "FIELD NAME", None, "DESCRIPTION"], ["", "PW_NON-OES_YEA", "", "value"],
               ["CASE_NUMBER", None, None, "identifier"], ["Bad label", None, None, "description"]]
    grid = SimpleNamespace(extract=lambda: records, rows=[
        SimpleNamespace(bbox=(0, index, 40, index + 1), cells=[(0, index, 10, index + 1)] * 4)
        for index in range(len(records))
    ])
    page = SimpleNamespace(find_tables=lambda: [grid], extract_words=lambda: [
        {"text": "PW_NON-OES_YEAR", "x0": 1, "top": 1},
    ])
    def fake_open(path):
        from contextlib import nullcontext
        return nullcontext(SimpleNamespace(pages=[page]))
    monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=fake_open))
    fields, issues = read_layout(Path("layout.pdf"))
    assert [(field.name, field.page, field.ordinal) for field in fields] == [
        ("PW_NON-OES_YEAR", 1, 1), ("CASE_NUMBER", 1, 2),
    ]
    assert "Bad label" in issues[0]


def test_layout_reconciliation_keeps_conflicting_reference_provisional(tmp_path, monkeypatch):
    from data_engineering.common.schema_layouts import LayoutField
    path = tmp_path / "layout.pdf"
    path.write_bytes(b"fixture")
    source = release(2017, "", ["CASE_NUMBER", "EXTRA"])
    key = tuple(source[field] for field in schema.RELEASE_KEY)
    layout = {"reference_path": path.name, "mapping_confidence": "conflicting"}
    monkeypatch.setattr(schema, "read_layout", lambda _: ([LayoutField("CASE_NUMBER", 2, 1)], []))
    rows = schema.reconcile_layouts([source], {key: layout}, tmp_path, [], {})
    assert [row["mapping_status"] for row in rows] == ["conflicting_layout"] * 2
    assert rows[0]["pdf_page"] == 2
    assert rows[1]["pdf_page"] == ""


def test_publication_reproducible_and_checksummed(tmp_path):
    output = tmp_path / "report"
    reports = {"schema_registry": [{"schema_id": "id", "coverage": 1}]}
    schema.publish(output, reports, {"version": schema.VERSION})
    baseline = {path.name: path.read_bytes() for path in output.iterdir()}
    schema.publish(output, reports, {"version": schema.VERSION})
    assert {path.name: path.read_bytes() for path in output.iterdir()} == baseline
    summary = json.loads(baseline["schema_analysis_summary.json"])
    path = output / "schema_registry.csv"
    assert summary["csv_sha256"][path.name] == schema.sha256_file(path)
    with path.open(newline="", encoding="utf-8") as stream:
        assert list(csv.DictReader(stream)) == [{"schema_id": "id", "coverage": "1"}]
