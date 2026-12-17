"""Independently known Phase 2.4 metric and OOXML regressions."""

from collections import Counter, defaultdict
from datetime import date
from io import BytesIO

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data_engineering.common.quality_review import review_domain, review_presence
from data_engineering.common.quality_rules import evaluate, period_window, usable_period
from data_engineering.common.quality_sql import (
    column_profile, key_profiles, prepare, write_evidence,
)
from data_engineering.common.quality_xml import SharedValues, ValueSheet
from data_engineering.common.row_quality import projection_catalog
from data_engineering.common.workbook_xml import parse_stream


def test_sparse_cells_and_storage_categories() -> None:
    """Trailing formatting cells retain their distinct physical coordinates."""
    source = b"""<worksheet><sheetData>
    <row r="1"><c r="A1" t="inlineStr"><is><t>CASE_NUMBER</t></is></c>
    <c r="B1" t="inlineStr"><is><t>EMPLOYER_NAME</t></is></c></row>
    <row r="3"><c r="A3" t="s"><v>0</v></c><c r="B3" t="inlineStr"><is/></c>
    <c r="C3"/><c r="D3"/></row>
    <row r="7"><c r="A7" t="s"><v>0</v></c><c r="B7"/></row>
    <row r="8"><c r="A8" t="s"><v>0</v></c></row>
    <row r="9"><c r="B9" t="inlineStr"><is><t> </t></is></c></row></sheetData></worksheet>"""
    rows = []
    parser = ValueSheet(("case_number", "employer_name"), 1,
                        SharedValues(["sCASE"], BytesIO(), BytesIO(), 1),
                        {}, lambda number, row: rows.append((number, row)))
    parse_stream(BytesIO(source), parser)
    assert rows == [(3, ["sCASE", "i"]), (7, ["sCASE", "!n"]), (8, ["sCASE", None])]


def test_malformed_physical_cell_reference() -> None:
    """A cell reference for a different row cannot silently change lineage."""
    source = b'<worksheet><sheetData><row r="1"><c r="A2"/></row></sheetData></worksheet>'
    parser = ValueSheet(("case_number",), 1, SharedValues([], BytesIO(), BytesIO(), 0),
                        {}, lambda *_: None)
    with pytest.raises(ValueError, match="physical row"):
        parse_stream(BytesIO(source), parser)


def test_exact_aggregates_and_projected_evidence(tmp_path) -> None:
    """Exercise numeric and date parsers, completeness, keys and stable row digests."""
    path = tmp_path / "source.parquet"
    pq.write_table(pa.table({
        "source_row": [2, 3, 4, 5, 6, 7, 8, 9],
        "c0": ["sI-200-12345-123456", "iI-200-12345-123456", None, "!n", "i", "s  ",
               "sI-200-11111-111111", "sI-200-11111-111111"],
        "c1": ["n0", "n0", "n1", "n2", "n-1", "sbad", "n9", "n9"],
        "c2": ["x14:59", "x14:59", "n60", "n61", "i12/31/2020", "i2020-02-30", "i", None],
    }), path)
    reports = defaultdict(list)
    evidence = tmp_path / "evidence.parquet"
    with duckdb.connect(config={"threads": 1}) as db:
        prepare(db, path, 1900)
        columns = {"case_number": "c0", "total_worker_positions": "c1", "decision_date": "c2"}
        for ordinal, name in enumerate(columns):
            column_profile(db, ordinal, {"normalized_column_name": name}, 8, 20, reports)
        write_evidence(db, evidence, columns, "disclosure", {"shared": ("case_number", "decision_date")})
        key_profiles(db, evidence, {"dataset_type": "disclosure"}, columns, reports)
        digests = db.execute("SELECT row_fingerprint, shared FROM evidence ORDER BY source_row").fetchall()
    profile = reports["column_quality_profile"][0]
    assert tuple(profile[key] for key in (
        "missing_cells", "explicit_blank_cells", "empty_strings", "whitespace_only", "nonblank",
        "distinct_nonblank",
    )) == (1, 1, 1, 1, 4, 2)
    numeric = reports["numeric_statistics"][0]
    assert (numeric["minimum"], numeric["maximum"], numeric["median"], numeric["zeros"],
            numeric["negatives"], numeric["invalid_numeric"]) == (-1, 9, 1, 2, 1, 1)
    dates = reports["date_statistics"][0]
    assert dates["earliest_date"] == date(1900, 2, 28)
    assert dates["latest_date"] == date(2020, 12, 31)
    assert dates["invalid_or_unparseable_dates"] == 2
    keys = reports["key_uniqueness_profile"][0]
    assert (keys["eligible_rows"], keys["distinct_keys"], keys["duplicate_keys"],
            keys["duplicate_excess_rows"]) == (4, 2, 2, 2)
    assert digests[0] == digests[1]
    assert digests[6] != digests[7]
    assert reports["duplicate_profile"][0]["duplicate_excess_rows"] == 1


def test_worksite_keys_keep_repeated_cases_and_distinguish_child_candidates(tmp_path) -> None:
    """Missing addresses can make one candidate ineligible while another remains complete."""
    path = tmp_path / "worksites.parquet"
    reference = "sI-200-12345-123456"
    pq.write_table(pa.table({
        "source_row": [2, 3, 4, 5, 6],
        "c0": [reference] * 5,
        "c1": ["sStreet One", "iStreet One", "sStreet Two", None, "sStreet One"],
        "c2": [None, None, None, None, "sSuite A"],
        "c3": ["sCity"] * 5,
        "c4": ["sNY"] * 5,
        "c5": ["s01000"] * 5,
    }), path)
    names = ("case_number", "worksite_address1", "worksite_address2", "worksite_city", "worksite_state",
             "worksite_postal_code")
    fields = {name: f"c{i}" for i, name in enumerate(names)}
    evidence = tmp_path / "evidence.parquet"
    reports = defaultdict(list)
    with duckdb.connect(config={"threads": 1}) as db:
        prepare(db, path, 1904)
        assert db.execute("SELECT serial_date(0), serial_date(1.9), serial_date(-1)").fetchone() == (
            date(1904, 1, 1), date(1904, 1, 2), None,
        )
        write_evidence(db, evidence, fields, "worksites", {})
        key_profiles(db, evidence, {"dataset_type": "worksites"}, fields, reports)
        assert "worksite_address1" not in pq.read_schema(evidence).names
    keys = {record["candidate_key"]: record for record in reports["key_uniqueness_profile"]}
    assert keys["case_number"]["max_multiplicity"] == 5
    assert keys["case_site_locality"]["duplicate_excess_rows"] == 4
    address = keys["case_site_address"]
    assert (address["missing_key_rows"], address["eligible_rows"], address["distinct_keys"],
            address["duplicate_excess_rows"]) == (1, 4, 3, 1)


def test_cross_schema_projections_keep_historical_labels_separate() -> None:
    """A historical field candidate cannot enter an exact-label intersection."""
    releases = [
        {"dataset_type": "disclosure", "schema_id": schema, "relative_path": f"{schema}.xlsx",
         "fields": [{"normalized_column_name": label} for label in labels]}
        for schema, labels in (
            ("historical", ("case_number", "worksite_city_1", "case_submitted")),
            ("modern", ("received_date", "worksite_city", "case_number")),
        )
    ]
    plans, catalog = projection_catalog(releases)
    projection, = catalog
    assert plans["historical"][projection] == plans["modern"][projection] == ("case_number",)
    assert catalog[projection]["schema_pairs"] == [["historical", "modern"]]


def test_1904_date_system_and_unparseable_date(tmp_path) -> None:
    """Apply the workbook epoch and preserve independently known invalid inputs."""
    stage = tmp_path / "epoch.parquet"
    pq.write_table(pa.table({"c0": ["n0", "n1.5", "n-1", "s02/29/1904", "s02/29/1905"]}), stage)
    with duckdb.connect(config={"threads": 1}) as db:
        prepare(db, stage, 1904)
        actual = db.execute("""
            SELECT parsed_date(cellcode(c0), nonblank(c0)) FROM cells
        """).fetchall()
    assert actual == [
        (date(1904, 1, 1),), (date(1904, 1, 2),), (None,), (date(1904, 2, 29),), (None,),
    ]


def test_rule_evidence_controls_classification(tmp_path) -> None:
    """Use a physical source pointer and grade an unverified layout conservatively."""
    stage = tmp_path / "rules.parquet"
    pq.write_table(pa.table({"source_row": [3, 5, 8], "c0": ["sY", "iother", None]}), stage)
    rule = {
        "id": "FULL_TIME_DOMAIN", "families": ["disclosure"], "scope": "full_time_position",
        "classification": "source_confirmed", "severity": "warning", "check": "domain",
        "values": ["Y", "N"],
    }
    release = {"dataset_type": "disclosure", "fiscal_year": "2024", "quarter": "4"}
    context = {"worksheet_ordinal": "1"}
    layout = {"reference_availability": "available_local", "mapping_confidence": "high"}
    fields = {"full_time_position": "c0"}
    with duckdb.connect(config={"threads": 1}) as db:
        prepare(db, stage, 1900)
        for evidence, classification in (
            ({}, "exploratory_observation"),
            ({"full_time_position": {"mapping_status": "exact_label"}}, "source_confirmed"),
        ):
            reports = defaultdict(list)
            evaluate(db, release, context, fields, [rule], evidence, layout, reports)
            result, = reports["data_quality_rule_results"]
            assert (result["classification"], result["eligible_rows"], result["flagged_rows"],
                    result["first_flagged_source_row"]) == (classification, 2, 1, 5)


def test_conflicting_period_is_preserved_but_ineligible() -> None:
    """Preserve the published FY2026 Q2 inconsistency without using it as a rule window."""
    start, end, status = period_window({"fiscal_year": "2026", "quarter": "2"}, {})
    assert (start, end, status) == (date(2025, 10, 1), date(2025, 3, 31), "invalid_printed_period")
    assert not usable_period(status)


def test_report_review_accepts_observed_domain_variants() -> None:
    """Known spellings reconcile from complete frequencies without source rows."""
    status = {"rule_id": "STATUS_DOMAIN", "eligible_rows": 3, "flagged_rows": 2,
              "first_flagged_source_row": 7}
    review_domain(status, [{"value": "Certified - Withdrawn", "observations": 2},
                           {"value": "Denied", "observations": 1}])
    assert status["flagged_rows"] == 0
    assert status["literal_flags_before_review"] == 2
    assert status["first_flagged_source_row"] == ""
    representation = {"rule_id": "REPRESENTATION_DOMAIN", "eligible_rows": 2, "flagged_rows": 2}
    review_domain(representation, [{"value": "Yes", "observations": 1}])
    assert representation["evaluation_status"] == "unavailable_category_coverage"
    assert representation["flagged_rows"] == ""


def test_report_review_distinguishes_formula_cells_from_blanks() -> None:
    """Whole-column presence counts can be recovered exactly from cell categories."""
    result = {"eligible_rows": 6, "flagged_rows": 4, "first_flagged_source_row": 2}
    column = {"observations": 6, "missing_cells": 1, "explicit_blank_cells": 1}
    review_presence(result, column, Counter(f=2))
    assert result["flagged_rows"] == 2
    assert result["formula_or_error_present"] == 2
    assert result["first_flagged_source_row"] == ""
