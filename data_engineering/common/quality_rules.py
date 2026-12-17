"""Versioned business checks and reporting-period evidence for observed releases."""

from __future__ import annotations

import calendar
from datetime import date
import re

import duckdb

from .quality_sql import Row, Reports, base_name, fetch, literal


def period_window(release: Row, layout: Row) -> tuple[date | None, date | None, str]:
    """Carry printed period evidence independently of the worksheet labels."""
    year = int(release["fiscal_year"])
    quarter = int(release["quarter"] or 4)
    start = date(year - 1, 10, 1)
    if year == 2017:
        return start, date(year - 1, 12, 31), "conflicting_layout"
    if year == 2026 and quarter == 2:
        return start, date(2025, 3, 31), "invalid_printed_period"
    if layout["reference_availability"] == "available_local" and layout["mapping_confidence"] == "high":
        return start, date(year, 9, 30), "verified_local_page_1"
    month = {1: 12, 2: 3, 3: 6, 4: 9}[quarter]
    if (year, quarter) in {(2021, 2), (2025, 3), (2026, 1)}:
        end_year = year - (quarter == 1)
        return start, date(end_year, month, calendar.monthrange(end_year, month)[1]), "official_remote_period"
    return None, None, "unverified_layout_period"


def usable_period(status: str) -> bool:
    """Determine whether a printed window is suitable for a coverage comparison."""
    return status in {"verified_local_page_1", "official_remote_period"}


def coverage(db: duckdb.DuckDBPyConnection, release: Row, context: Row, layout: Row,
             fields: dict[str, str], reports: Reports) -> None:
    """Measure decision-date coverage and preserve evidence for families without decision dates."""
    year = int(release["fiscal_year"])
    start, end, period_status = period_window(release, layout)
    fiscal_start, fiscal_end = date(year - 1, 10, 1), date(year, 9, 30)
    quarter = int(release["quarter"] or 4)
    nominal_start = (date(year - 1, 10, 1), date(year, 1, 1), date(year, 4, 1), date(year, 7, 1))[quarter - 1]
    nominal_end = (date(year - 1, 12, 31), date(year, 3, 31), date(year, 6, 30), fiscal_end)[quarter - 1]
    aggregates: Row = dict.fromkeys((
        "parsed_decision_rows", "observed_earliest_decision_date", "observed_latest_decision_date",
        "before_manifest_fiscal_year", "after_manifest_fiscal_year", "before_manifest_quarter",
        "in_manifest_quarter", "after_manifest_quarter", "before_printed_window",
        "in_printed_window", "after_printed_window",
    ))
    status = "no_decision_date_field"
    if "decision_date" in fields:
        status = "measured"
        window_sql = ""
        if usable_period(period_status):
            left, right = literal(start.isoformat()), literal(end.isoformat())
            window_sql = f""",
                count(*) FILTER (WHERE decision_date < {left}) AS before_printed_window,
                count(*) FILTER (WHERE decision_date BETWEEN {left} AND {right}) AS in_printed_window,
                count(*) FILTER (WHERE decision_date > {right}) AS after_printed_window"""
        if not release["quarter"]:
            nominal_start = fiscal_start
        lo, hi, fy_lo, fy_hi = map(lambda d: literal(d.isoformat()),
                                   (nominal_start, nominal_end, fiscal_start, fiscal_end))
        result, = fetch(db, f"""
            SELECT count(decision_date) AS parsed_decision_rows,
                min(decision_date) AS observed_earliest_decision_date,
                max(decision_date) AS observed_latest_decision_date,
                count(*) FILTER (WHERE decision_date < {fy_lo}) AS before_manifest_fiscal_year,
                count(*) FILTER (WHERE decision_date > {fy_hi}) AS after_manifest_fiscal_year,
                count(*) FILTER (WHERE decision_date < {lo}) AS before_manifest_quarter,
                count(*) FILTER (WHERE decision_date BETWEEN {lo} AND {hi}) AS in_manifest_quarter,
                count(*) FILTER (WHERE decision_date > {hi}) AS after_manifest_quarter
                {window_sql}
            FROM evidence
        """)
        aggregates.update(result)
    reports["reporting_period_evidence"].append({
        **context, "coverage_status": status, "manifest_window_start": nominal_start if release["quarter"] else fiscal_start,
        "manifest_window_end": nominal_end, "printed_window_start": start, "printed_window_end": end,
        "printed_window_status": period_status, "reference_availability": layout["reference_availability"],
        "mapping_confidence": layout["mapping_confidence"], "layout_exception": layout["mapping_exception"],
        "official_source_url": layout["official_source_url"], **aggregates,
    })


def predicate(rule: Row, name: str, fields: dict[str, str], window: tuple) -> tuple[str, str] | None:
    """Bind a registry checker to source columns, returning eligibility and failure predicates."""
    raw = fields[name]
    value = f"nonblank({raw})"
    number = f"number_value({value})"
    parsed = f"parsed_date(cellcode({raw}),{value})"
    populated = f"{value} IS NOT NULL"
    mode = rule["check"]
    if mode == "present":
        if not rule.get("worksite_context"):
            return "true", f"{value} IS NULL"
        suffix = name[len(base_name(name)):]
        if not suffix:
            return "true", f"{value} IS NULL"
        anchors = [fields.get(base + suffix) for base in (
            "worksite_workers", "worksite_address1", "worksite_postal_code", "worksite_city", "worksite_state",
        ) if base + suffix != name]
        anchor_sql = " OR ".join(f"nonblank({col}) IS NOT NULL" for col in anchors if col)
        return (f"({anchor_sql})", f"{value} IS NULL") if anchor_sql else None
    if mode in {"regex", "us_postal"}:
        if mode == "us_postal" and name.startswith("employer") and "employer_country" in fields:
            country = fields["employer_country"]
            populated += f" AND upper(nonblank({country})) IN ('UNITED STATES OF AMERICA','UNITED STATES','USA','US','U.S.A.')"
        return populated, f"NOT regexp_full_match({value},{literal(rule['pattern'])})"
    if mode == "domain":
        choices = ",".join(literal(choice) for choice in rule["values"])
        return populated, f"upper({value}) NOT IN ({choices})"
    if mode in {"positive", "integer"}:
        failure = f"{number} <= 0" if mode == "positive" else f"floor({number}) <> {number}"
        return f"cellcode({raw}) IN ('s','i','t','n') AND {number} IS NOT NULL", failure
    if mode == "period":
        start, end, status = window
        if usable_period(status):
            return f"{parsed} IS NOT NULL", f"{parsed} NOT BETWEEN {literal(start.isoformat())} AND {literal(end.isoformat())}"
        return None
    peer_name = rule.get("peer_by_field", {}).get(name, rule.get("peer"))
    if peer_name is None:
        raise ValueError(f"Missing peer configuration for {rule['id']}/{name}")
    peer_name += name[len(base_name(name)):]
    peer = fields.get(peer_name)
    if peer is None:
        return None
    if mode == "numeric_order":
        other = f"number_value(nonblank({peer}))"
        return (f"cellcode({raw}) IN ('s','i','t','n') AND cellcode({peer}) IN ('s','i','t','n') "
                f"AND {number} > 0 AND {other} > 0", f"{number} > {other}")
    if mode == "date_order":
        other = f"parsed_date(cellcode({peer}),nonblank({peer}))"
        return f"{parsed} IS NOT NULL AND {other} IS NOT NULL", f"{parsed} > {other}"
    raise ValueError(f"Unknown registry checker {mode}")


def evaluate(db: duckdb.DuckDBPyConnection, release: Row, context: Row, fields: dict[str, str],
             rules: list[Row], matched_layout: dict[str, Row], layout: Row, reports: Reports) -> None:
    """Evaluate applicable registry rules and retain safe physical coordinates of examples."""
    pending: list[tuple[Row, str, str]] = []
    window = period_window(release, layout)
    for rule in rules:
        if release["dataset_type"] not in rule["families"] or int(release["fiscal_year"]) < rule.get("minimum_year", 0):
            continue
        for name in fields:
            if re.fullmatch(rule["scope"], name) is None:
                continue
            field_layout = matched_layout.get(name, {})
            evidence_status = field_layout.get("mapping_status", "unavailable")
            classification = rule["classification"]
            severity = rule["severity"]
            if classification == "source_confirmed" and evidence_status not in {"exact_label", "normalized_label"}:
                classification, severity = "exploratory_observation", "information"
            row = {
                **context, "column": name, "rule_id": rule["id"], "classification": classification,
                "severity": severity, "layout_evidence_status": evidence_status,
                "layout_url": field_layout.get("official_source_url"), "layout_page": field_layout.get("pdf_page"),
            }
            conditions = predicate(rule, name, fields, window)
            if conditions is None:
                reports["data_quality_rule_results"].append({**row, "evaluation_status": "unavailable_context"})
            else:
                pending.append((row, *conditions))
    for start in range(0, len(pending), 8):
        batch = pending[start:start + 8]
        aggregates = []
        for row, eligible, failure in batch:
            failed = f"({eligible}) AND ({failure})"
            aggregates.extend((
                f"count(*) FILTER (WHERE {eligible})",
                f"count(*) FILTER (WHERE {failed})",
                f"min(source_row) FILTER (WHERE {failed})",
            ))
        values = db.execute(f"SELECT {','.join(aggregates)} FROM cells").fetchone()
        for i, (row, _, _) in enumerate(batch):
            checked, flagged, example = values[i * 3:i * 3 + 3]
            result = {**row, "evaluation_status": "measured", "eligible_rows": checked,
                      "flagged_rows": flagged, "first_flagged_source_row": example}
            reports["data_quality_rule_results"].append(result)
            if flagged:
                reports["data_quality_exceptions"].append({
                    **result, "scope": "business_rule", "code": result["rule_id"], "carried_from": "",
                })

