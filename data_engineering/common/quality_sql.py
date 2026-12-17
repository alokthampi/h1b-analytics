"""Exact workbook-local profiling and narrow evidence generation with DuckDB."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb

FINGERPRINT_VERSION = "oflc-tagged-json-sha256-v1"
CASE_PATTERN = r"I-[0-9]{3}-[0-9]{5}-[0-9]{6}"
DATE_NAMES = frozenset({
    "received_date", "decision_date", "original_cert_date", "case_submitted", "begin_date", "end_date",
    "employment_start_date", "employment_end_date", "period_of_employment_start_date",
    "period_of_employment_end_date", "appx_a_date_of_degree",
})
NUMERIC_NAMES = frozenset({
    "total_workers", "total_worker_positions", "new_employment", "continued_employment",
    "change_previous_employment", "new_concurrent_employment", "new_concurrent_emp", "change_employer",
    "amended_petition", "worksite_workers", "total_worksite_locations", "appx_a_no_of_exempt_workers",
    "wage_rate_of_pay_from", "wage_rate_of_pay_to", "prevailing_wage", "pw_oes_year",
    "pw_other_year", "pw_non_oes_year", "pw_source_year",
})
FLAGS = frozenset({
    "full_time_position", "agent_representing_employer", "secondary_entity", "h1b_dependent",
    "h_1b_dependent", "willful_violator", "support_h1b", "appendix_a_attached", "masters_exemption",
    "labor_con_agree", "agree_to_lc_statement",
})
FULL_FREQUENCIES = frozenset({"visa_class", "case_status"})
TOP_FREQUENCIES = FLAGS | frozenset({
    "wage_unit_of_pay", "pw_unit_of_pay", "pw_wage_level", "pw_source", "worksite_state",
    "employer_state", "employer_country", "statutory_basis",
})
DATE_PATTERNS = (
    ("iso_date", r"\d{4}-\d{2}-\d{2}", ("%Y-%m-%d",)),
    ("us_slash_date", r"\d{1,2}/\d{1,2}/\d{4}", ("%m/%d/%Y",)),
    ("us_dash_date", r"\d{1,2}-\d{1,2}-\d{4}", ("%m-%d-%Y",)),
    ("iso_datetime", r"\d{4}-\d{2}-\d{2}[T ].+", (
        "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ",
    )),
    ("us_slash_datetime", r"\d{1,2}/\d{1,2}/\d{4} .+", (
        "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p",
        "%m/%d/%Y %I:%M %p",
    )),
)
TEXT_CODES = "('s','i','t')"
WHITESPACE = r"[\s\p{Z}\x{000b}\x{0085}\x{001c}-\x{001f}]"
NUMBER = r"[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?|[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?)"

Row = dict[str, Any]
Reports = defaultdict[str, list[Row]]


def literal(value: str | Path) -> str:
    """Quote a SQL string value, including paths with apostrophes."""
    return "'" + str(value).replace("'", "''") + "'"


def base_name(name: str) -> str:
    """Recognize numbered FY2019 worksite groups without mapping their fields."""
    return name.rsplit("_", 1)[0] if name.rsplit("_", 1)[-1].isdigit() else name


def logical_type(name: str) -> str:
    """Return the field interpretation used for logical compatibility checks."""
    base = base_name(name)
    if name in DATE_NAMES:
        return "date"
    if base in NUMERIC_NAMES:
        return "numeric"
    if (base in TOP_FREQUENCIES | FULL_FREQUENCIES or base.endswith(("_code", "_fein"))
            or base in {"case_number", "appx_a_name_of_institution", "appx_a_field_of_study", "job_title"}
            or base.startswith(("employer_", "agent_", "preparer_", "soc_", "worksite_", "lawfirm_"))):
        return "text"
    return "unsupported"


def connect(temp_dir: Path, memory_mib: int, scratch_mib: int) -> duckdb.DuckDBPyConnection:
    """Isolate each worker's SQL memory manager and disk spill."""
    db = duckdb.connect(config={
        "threads": "1", "memory_limit": f"{memory_mib}MiB",
        "temp_directory": str(temp_dir), "max_temp_directory_size": f"{scratch_mib}MiB",
        "preserve_insertion_order": "false",
    })
    return db


def prepare(db: duckdb.DuckDBPyConnection, stage: Path, epoch: int) -> None:
    """Set up raw-cell decoding and deterministic logical parsers."""
    format_cases = " ".join(
        f"WHEN regexp_full_match(v,{literal(pattern)}) THEN {literal(label)}"
        for label, pattern, _ in DATE_PATTERNS
    )
    formats = ", ".join(literal(fmt) for _, _, group in DATE_PATTERNS for fmt in group)
    max_serial = 2_958_465 if epoch == 1900 else 2_957_003
    serial_base = (
        "(CASE WHEN floor(n) < 60 THEN DATE '1899-12-31' ELSE DATE '1899-12-30' END)"
        if epoch == 1900 else "DATE '1904-01-01'"
    )
    excluded = "AND floor(n) <> 60" if epoch == 1900 else ""
    db.execute(f"""
        CREATE VIEW cells AS SELECT * FROM read_parquet({literal(stage)});
        CREATE MACRO cellcode(c) AS CASE WHEN c[1] = '!' THEN c[2] ELSE c[1] END;
        CREATE MACRO raw_value(c) AS CASE
            WHEN c IS NULL OR c[1] = '!' THEN NULL
            WHEN c[1] = 'x' THEN split_part(c, ':', 2)
            ELSE c[2:] END;
        CREATE MACRO cleaned(v) AS regexp_replace(v, {literal(f'^{WHITESPACE}+|{WHITESPACE}+$')}, '', 'g');
        CREATE MACRO blank_kind(c, v, clean) AS CASE
            WHEN c IS NULL THEN 'missing'
            WHEN c[1] = '!' THEN 'explicit_blank'
            WHEN v = '' THEN 'empty_string'
            WHEN clean = '' THEN 'whitespace_only'
            ELSE 'nonblank' END;
        CREATE MACRO nonblank(c) AS
            CASE WHEN c[1] NOT IN ('!', 'f', 'e') THEN nullif(cleaned(raw_value(c)), '') END;
        CREATE MACRO exact_value(c) AS
            CASE WHEN c[1] NOT IN ('!', 'f', 'e') AND cleaned(raw_value(c)) <> ''
                 THEN raw_value(c) END;
        CREATE MACRO canonical(c) AS CASE
            WHEN c[1] IN {TEXT_CODES} THEN 't' || c[2:]
            WHEN c[1] = '!' THEN '!'
            WHEN c[1] = 'x' THEN 'x{epoch}:' || raw_value(c)
            ELSE c END;
        CREATE MACRO number_value(v) AS CASE WHEN regexp_full_match(v, {literal(NUMBER)})
            THEN CASE WHEN isfinite(try_cast(replace(v, ',', '') AS DOUBLE))
                 THEN try_cast(replace(v, ',', '') AS DOUBLE) END END;
        CREATE MACRO serial_date(n) AS CASE WHEN n >= {1 if epoch == 1900 else 0}
            AND floor(n) <= {max_serial} {excluded}
            THEN {serial_base} + try_cast(floor(n) AS INTEGER) END;
        CREATE MACRO date_format(k, v) AS CASE
            WHEN k = 'x' THEN 'excel_serial_styled'
            WHEN k = 'n' THEN 'excel_serial_unstyled'
            WHEN k = 'd' THEN 'excel_iso_date_cell'
            WHEN k IN {TEXT_CODES} THEN CASE {format_cases} ELSE 'unrecognized_text' END
            ELSE 'unsupported_cell_type' END;
        CREATE MACRO parsed_date(k, v) AS CASE
            WHEN k IN ('n','x') THEN serial_date(number_value(v))
            WHEN k IN ('d','s','i','t') THEN try_strptime(v, [{formats}])::DATE END;
    """)


def fetch(db: duckdb.DuckDBPyConnection, query: str) -> list[Row]:
    """Return a small, named aggregate result."""
    cursor = db.execute(query)
    names = [field[0] for field in cursor.description]
    return [dict(zip(names, values)) for values in cursor.fetchall()]


def json_value(value: Any) -> Any:
    """Keep date and blob representations explicit in JSON checkpoints."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(f"Unsupported report value {type(value).__name__}")


def compatibility(kind: str) -> str:
    """Match logical values independently of their Excel storage tags."""
    return {
        "date": "parsed_date(k, trimmed) IS NOT NULL",
        "numeric": "k IN ('s','i','t','n') AND number_value(trimmed) IS NOT NULL",
        "text": "k IN ('s','i','t')",
        "unsupported": "NULL::BOOLEAN",
    }[kind]


def column_profile(db: duckdb.DuckDBPyConnection, position: int, context: Row, expected_rows: int,
                   top_n: int, reports: Reports) -> None:
    """Profile one source column, weighting each distinct tagged value by its exact count."""
    name = context["normalized_column_name"]
    kind = logical_type(name)
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE value_counts AS
        WITH grouped AS (SELECT c{position} AS cell, count(*) AS n FROM cells GROUP BY cell),
        tagged AS (SELECT *, cellcode(cell) AS k, raw_value(cell) AS v FROM grouped),
        stripped AS (SELECT *, cleaned(v) AS trimmed FROM tagged)
        SELECT *, blank_kind(cell, v, trimmed) AS category FROM stripped
    """)
    compatible = compatibility(kind)
    profile, = fetch(db, f"""
        SELECT coalesce(sum(n),0) AS observations,
            coalesce(sum(n) FILTER (WHERE category = 'missing'),0) AS missing_cells,
            coalesce(sum(n) FILTER (WHERE category = 'explicit_blank'),0) AS explicit_blank_cells,
            coalesce(sum(n) FILTER (WHERE category = 'empty_string'),0) AS empty_strings,
            coalesce(sum(n) FILTER (WHERE category = 'whitespace_only'),0) AS whitespace_only,
            coalesce(sum(n) FILTER (WHERE category = 'nonblank'),0) AS nonblank,
            count(DISTINCT canonical(cell)) FILTER (WHERE category = 'nonblank') AS distinct_nonblank,
            coalesce(sum(n) FILTER (WHERE category = 'nonblank' AND ({compatible})),0) AS compatible_nonblank,
            coalesce(sum(n) FILTER (WHERE category = 'nonblank' AND NOT ({compatible})),0) AS incompatible_nonblank,
            coalesce(sum(n) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES}),0) AS text_count,
            min(length(v)) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES}) AS min_string_length,
            max(length(v)) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES}) AS max_string_length,
            sum(length(v)::HUGEINT * n) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES})
              AS total_string_length,
            coalesce(sum(n) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES}
                             AND regexp_matches(v,{literal(f'^{WHITESPACE}')})),0) AS leading_whitespace,
            coalesce(sum(n) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES}
                             AND regexp_matches(v,{literal(f'{WHITESPACE}$')})),0) AS trailing_whitespace,
            count(DISTINCT v) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES}) -
            count(DISTINCT lower(v)) FILTER (WHERE category = 'nonblank' AND k IN {TEXT_CODES})
              AS case_variant_excess_values,
            count(DISTINCT CASE WHEN k IN {TEXT_CODES} THEN 'text' WHEN k IN ('n','x') THEN 'numeric'
                                ELSE k END) FILTER (WHERE category = 'nonblank') AS mixed_storage_types
        FROM value_counts
    """)
    total = sum(profile[key] for key in ("missing_cells", "explicit_blank_cells", "empty_strings",
                                        "whitespace_only", "nonblank"))
    if total != profile["observations"] or total != expected_rows:
        raise ValueError(f"Column count reconciliation failed for {name}: observed {total}, expected {expected_rows}")
    nonblank = profile["nonblank"]
    strlen, text_count = profile.pop("total_string_length"), profile["text_count"]
    profile["mixed_storage_type_indicator"] = profile["mixed_storage_types"] > 1
    if kind == "unsupported":
        profile["compatible_nonblank"] = profile["incompatible_nonblank"] = None
    reports["column_quality_profile"].append({
        **context, "structurally_absent": False, "logical_type": kind, **profile,
        "completeness_pct": ratio(nonblank, total, factor=100),
        "distinct_ratio": ratio(profile["distinct_nonblank"], nonblank),
        "avg_string_length": ratio(strlen, text_count),
        "unexpected_format_count": profile["incompatible_nonblank"] if kind in ("date", "numeric") else None,
        "metric_method": "exact",
    })
    type_rows = fetch(db, """
        SELECT coalesce(k,'missing') AS storage_type, category, sum(n) AS observations
        FROM value_counts GROUP BY ALL ORDER BY storage_type, category
    """)
    if sum(row["observations"] for row in type_rows) != total:
        raise ValueError(f"Excel type counts fail to reconcile for {name}")
    reports["column_type_profile"].extend({**context, **row} for row in type_rows)
    base = base_name(name)
    if base in FULL_FREQUENCIES | TOP_FREQUENCIES:
        limit = "" if base in FULL_FREQUENCIES else f"LIMIT {top_n}"
        frequencies = fetch(db, f"""
            SELECT v AS value, sum(n) AS observations FROM value_counts
            WHERE category = 'nonblank' AND k IN ('s','i','t','n','b')
            GROUP BY v ORDER BY observations DESC, value {limit}
        """)
        reports["categorical_value_profile"].extend(
            {**context, "rank": rank, "frequency_scope": "all" if not limit else "top", **row}
            for rank, row in enumerate(frequencies, 1)
        )
    if kind == "numeric":
        reports["numeric_statistics"].append({**context, **numeric_profile(db, position, nonblank)})
    if kind == "date":
        date_profile(db, context, nonblank, reports)


def ratio(numerator: int | None, denominator: int, *, factor: int = 1) -> float | None:
    """Represent ratios without denominators as unsupported nulls."""
    return factor * numerator / denominator if numerator is not None and denominator else None


def numeric_profile(db: duckdb.DuckDBPyConnection, position: int, nonblank: int) -> Row:
    """Use exact continuous quantiles and outer Tukey fences in source units."""
    source = f"""
        SELECT number_value(nonblank(c{position})) AS v FROM cells
        WHERE cellcode(c{position}) IN ('s','i','t','n')
    """
    result, = fetch(db, f"""
        SELECT count(v) AS valid_numeric, min(v) AS minimum, max(v) AS maximum,
            avg(v) AS mean, stddev_pop(v) AS stddev_population,
            count(*) FILTER (WHERE v = 0) AS zeros, count(*) FILTER (WHERE v < 0) AS negatives,
            quantile_cont(v, [0.01,0.05,0.25,0.5,0.75,0.95,0.99]) AS quantiles
        FROM ({source})
    """)
    quantiles = result.pop("quantiles")
    result.update(zip(("p01", "p05", "p25", "median", "p75", "p95", "p99"), quantiles or [None] * 7))
    result["invalid_numeric"] = nonblank - result["valid_numeric"]
    result["outlier_method"] = "outer_tukey_3_iqr"
    result["percentile_method"] = "exact_continuous_type_7_double"
    result["outlier_lower_fence"] = result["outlier_upper_fence"] = result["potential_outliers"] = None
    if quantiles and quantiles[4] > quantiles[2]:
        distance = 3 * (quantiles[4] - quantiles[2])
        low, high = quantiles[2] - distance, quantiles[4] + distance
        result["outlier_lower_fence"], result["outlier_upper_fence"] = low, high
        result["potential_outliers"], = db.execute(
            f"SELECT count(*) FROM ({source}) WHERE v < ? OR v > ?", [low, high]
        ).fetchone()
    return result


def date_profile(db: duckdb.DuckDBPyConnection, context: Row, nonblank: int, reports: Reports) -> None:
    """Aggregate parsed dates, month distribution and recognized input formats."""
    db.execute("""
        CREATE OR REPLACE TEMP TABLE date_counts AS
        SELECT *, date_format(k, trimmed) AS input_format, parsed_date(k, trimmed) AS parsed
        FROM value_counts WHERE category = 'nonblank'
    """)
    result, = fetch(db, """
        SELECT min(parsed) AS earliest_date, max(parsed) AS latest_date,
            coalesce(sum(n) FILTER (WHERE parsed IS NOT NULL),0) AS valid_dates,
            coalesce(sum(n) FILTER (WHERE k IN ('n','x')),0) AS serial_cells,
            coalesce(sum(n) FILTER (WHERE k IN ('n','x') AND parsed IS NULL),0) AS invalid_serial_cells
        FROM date_counts
    """)
    result["invalid_or_unparseable_dates"] = nonblank - result["valid_dates"]
    reports["date_statistics"].append({**context, **result})
    reports["date_month_profile"].extend({**context, **row} for row in fetch(db, """
        SELECT year(parsed) AS calendar_year, month(parsed) AS calendar_month, sum(n) AS observations
        FROM date_counts WHERE parsed IS NOT NULL GROUP BY ALL ORDER BY 1, 2
    """))
    reports["date_format_profile"].extend({**context, **row} for row in fetch(db, """
        SELECT input_format, CASE WHEN k='x' THEN split_part(cell[2:],':',1) END AS excel_number_format_id,
            parsed IS NOT NULL AS parsed_successfully, sum(n) AS observations
        FROM date_counts GROUP BY ALL ORDER BY 1, 2, 3
    """))


def serialize_expr(columns: list[str]) -> str:
    """Serialize an unambiguous ordered list of tagged cells, including null positions."""
    return "to_json(list_value(" + ", ".join(columns) + "))"


def digest_expr(columns: list[str]) -> str:
    """Hash a serialized ordered cell list."""
    return f"unhex(sha256({serialize_expr(columns)}))"


def candidate_keys(family: str, fields: dict[str, str]) -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    """Declare exploratory key alternatives and distinguish required from optional components."""
    keys = {"case_number": (("case_number",), ())}
    if family == "worksites":
        keys["case_site_locality"] = (("case_number", "worksite_city", "worksite_state", "worksite_postal_code"), ())
        keys["case_site_address"] = (
            ("case_number", "worksite_address1", "worksite_city", "worksite_state", "worksite_postal_code"),
            ("worksite_address2",),
        )
    if family == "appendix_a":
        keys["case_education"] = (
            ("case_number", "appx_a_name_of_institution", "appx_a_field_of_study", "appx_a_date_of_degree"), (),
        )
    return {key: parts for key, parts in keys.items()
            if all(field in fields for field in (*parts[0], *parts[1]))}


def write_evidence(db: duckdb.DuckDBPyConnection, target: Path, fields: dict[str, str], family: str,
                   projections: dict[str, tuple[str, ...]]) -> None:
    """Persist row lineage, key evidence and shared-label projections without contact values."""
    fingerprint = digest_expr([f"canonical({fields[name]})" for name in sorted(fields)])
    columns = ["source_row", f"{fingerprint} AS row_fingerprint"]
    keys = candidate_keys(family, fields)
    for name in ("case_number", "case_status", "visa_class"):
        if name in fields:
            columns.append(f"exact_value({fields[name]}) AS {name}")
    for name in sorted(DATE_NAMES & fields.keys()):
        raw = fields[name]
        columns.append(f"parsed_date(cellcode({raw}), nonblank({raw})) AS {name}")
    for key, (required, optional) in keys.items():
        required_columns = [fields[name] for name in required]
        missing = " OR ".join(f"{col} IS NULL" for col in required_columns)
        blank = " OR ".join(f"exact_value({col}) IS NULL" for col in required_columns)
        state = f"CASE WHEN {missing} THEN 'missing' WHEN {blank} THEN 'blank' ELSE 'eligible' END"
        columns.append(f"{state} AS {key}_state")
        if key != "case_number":
            values = [f"exact_value({fields[name]})" for name in (*required, *optional)]
            columns.append(f"CASE WHEN ({state}) = 'eligible' THEN {digest_expr(values)} END AS {key}")
    for key, labels in projections.items():
        expression = digest_expr([f"canonical({fields[name]})" for name in labels])
        columns.append(f"{expression} AS {key}")
    db.execute(f"""
        COPY (SELECT {', '.join(columns)} FROM cells ORDER BY source_row)
        TO {literal(target)} (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 32768)
    """)


def key_profiles(db: duckdb.DuckDBPyConnection, target: Path, context: Row, fields: dict[str, str],
                 reports: Reports) -> None:
    """Count eligibility, exact multiplicity and fingerprint duplicates per workbook."""
    db.execute(f"CREATE VIEW evidence AS SELECT * FROM read_parquet({literal(target)})")
    for key, (required, optional) in candidate_keys(context["dataset_type"], fields).items():
        state, = fetch(db, f"""
            SELECT count(*) AS observations,
                count(*) FILTER (WHERE {key}_state = 'missing') AS missing_key_rows,
                count(*) FILTER (WHERE {key}_state = 'blank') AS blank_key_rows,
                count(*) FILTER (WHERE NOT regexp_full_match(case_number,{literal(CASE_PATTERN)})
                                  AND {key}_state = 'eligible') AS format_nonmatching_case_rows
            FROM evidence
        """)
        if key == "case_number":
            source = "SELECT case_number AS k FROM evidence WHERE case_number IS NOT NULL"
        else:
            values = [f"exact_value(cells.{fields[name]})" for name in (*required, *optional)]
            source = (f"SELECT list_value({', '.join(values)}) AS k FROM cells JOIN evidence USING (source_row) "
                      f"WHERE evidence.{key}_state = 'eligible'")
        histogram = multiplicities(db, source)
        totals = duplicate_counts(histogram)
        if state["observations"] != state["missing_key_rows"] + state["blank_key_rows"] + totals["eligible_rows"]:
            raise ValueError(f"Key eligibility counts fail to reconcile for {key}")
        reports["key_uniqueness_profile"].append({
            **context, "candidate_key": key, "required_columns": "|".join(required),
            "optional_columns": "|".join(optional), **state, **totals,
            "case_format_classification": "exploratory_observation",
            "uniqueness_ratio": ratio(totals["distinct_keys"], totals["eligible_rows"]),
        })
        reports["key_multiplicity_profile"].extend({
            **context, "candidate_key": key, "multiplicity": n, "distinct_keys": count,
        } for n, count in histogram)
    row_histogram = multiplicities(db, "SELECT row_fingerprint AS k FROM evidence")
    distinct_fingerprints = sum(groups for _, groups in row_histogram)
    if any(n > 1 for n, _ in row_histogram):
        # Confirm repeated digests using full serialized rows. Singleton digests
        # cannot hide a duplicate because equal serializations always hash equally.
        canonical_row = serialize_expr([f"canonical(cells.{fields[name]})" for name in sorted(fields)])
        verified = multiplicities(db, f"""
            SELECT {canonical_row} AS k FROM cells
            JOIN (
                SELECT source_row FROM evidence SEMI JOIN (
                    SELECT row_fingerprint FROM evidence GROUP BY row_fingerprint HAVING count(*) > 1
                ) repeated USING (row_fingerprint)
            ) candidates USING (source_row)
        """)
        exact_counts = Counter(dict(verified))
        exact_counts[1] += dict(row_histogram).get(1, 0)
        row_histogram = sorted((n, groups) for n, groups in exact_counts.items() if groups)
    totals = duplicate_counts(row_histogram)
    reports["duplicate_profile"].append({
        **context, "fingerprint_version": FINGERPRINT_VERSION, "observations": totals["eligible_rows"],
        "distinct_row_fingerprints": distinct_fingerprints,
        "distinct_serialized_rows": totals["distinct_keys"], "duplicate_row_groups": totals["duplicate_keys"],
        "rows_in_duplicate_groups": totals["rows_in_duplicate_groups"],
        "duplicate_excess_rows": totals["duplicate_excess_rows"],
    })
    reports["key_multiplicity_profile"].extend({
        **context, "candidate_key": "row_fingerprint", "multiplicity": n, "distinct_keys": count,
    } for n, count in row_histogram)


def multiplicities(db: duckdb.DuckDBPyConnection, source: str) -> list[tuple[int, int]]:
    """Group full key values before reducing to a sorted multiplicity histogram."""
    return db.execute(f"""
        SELECT n, count(*) FROM (SELECT k, count(*) AS n FROM ({source}) GROUP BY k)
        GROUP BY n ORDER BY n
    """).fetchall()


def duplicate_counts(histogram: list[tuple[int, int]]) -> dict[str, int]:
    """Derive group counts and excess observations from a multiplicity histogram."""
    return {
        "eligible_rows": sum(n * count for n, count in histogram),
        "distinct_keys": sum(count for _, count in histogram),
        "duplicate_keys": sum(count for n, count in histogram if n > 1),
        "rows_in_duplicate_groups": sum(n * count for n, count in histogram if n > 1),
        "duplicate_excess_rows": sum((n - 1) * count for n, count in histogram),
        "max_multiplicity": max((n for n, _ in histogram), default=0),
    }

