"""Review Phase 2.4 rule and numeric findings from verified analytical snapshots."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import shutil
from uuid import uuid4

from .row_quality import DEFAULT_OUTPUT, REPORTS, discard, dump, load, output_lock, write_csv
from .schema_analyzer import read_csv
from .source_inventory import sha256_file

VERSION = "2.4.1"
DOMAIN_VALUES = {
    "STATUS_DOMAIN": ("CERTIFIED", "CERTIFIED-WITHDRAWN", "DENIED", "WITHDRAWN"),
    "REPRESENTATION_DOMAIN": ("Y", "N", "YES", "NO"),
}
BLANK_FIELDS = ("missing_cells", "explicit_blank_cells", "empty_strings", "whitespace_only")
Row = dict[str, str | int]


def field_key(row: Row, field: str = "normalized_column_name") -> tuple[str, str]:
    """Identify a source field within its workbook."""
    return str(row["workbook_id"]), str(row[field])


def number(row: Row, field: str) -> int:
    """Read a report count represented as an integer or absent value."""
    return int(row.get(field) or 0)


def domain_token(rule_id: str, value: str) -> str:
    """Normalize case and the printed separator in documented status labels."""
    trimmed = value.strip().upper()
    if rule_id == "STATUS_DOMAIN":
        return re.sub(r"\s*-\s*", "-", trimmed)
    return trimmed


def review_domain(result: Row, frequencies: list[Row]) -> None:
    """Re-evaluate a domain only when its saved frequencies cover every eligible row."""
    rule_id = str(result["rule_id"])
    original = number(result, "flagged_rows")
    eligible = number(result, "eligible_rows")
    result["literal_flags_before_review"] = original
    if sum(number(row, "observations") for row in frequencies) != eligible:
        result.update(evaluation_status="unavailable_category_coverage", flagged_rows="",
                      first_flagged_source_row="", review_method="incomplete_saved_frequencies")
        return
    flags = sum(number(row, "observations") for row in frequencies
                if domain_token(rule_id, str(row["value"])) not in DOMAIN_VALUES[rule_id])
    result.update(flagged_rows=flags, review_method="observed_label_variants")
    if flags != original:
        result["first_flagged_source_row"] = ""


def review_presence(result: Row, column: Row, types: Counter) -> None:
    """Count exact structural blanks where the rule covers the whole workbook."""
    if number(result, "eligible_rows") != number(column, "observations"):
        result["review_method"] = "source_scalar_availability_in_context"
        return
    original = number(result, "flagged_rows")
    flags = sum(number(column, label) for label in BLANK_FIELDS)
    result.update(flagged_rows=flags, scalar_unavailable_before_review=original,
                  formula_or_error_present=types["f"] + types["e"], review_method="serialized_cell_presence")
    if flags != original:
        result["first_flagged_source_row"] = ""


def review_reports(base: Path) -> dict[str, list[Row]]:
    """Apply documented representation checks using only exact saved aggregates."""
    columns = read_csv(base / "column_quality_profile.csv")
    present_columns = {field_key(row): row for row in columns if row["structurally_absent"] == "False"}
    types = defaultdict(Counter)
    for row in read_csv(base / "column_type_profile.csv"):
        if row["category"] == "nonblank":
            types[field_key(row)][row["storage_type"]] += number(row, "observations")
    frequencies = defaultdict(list)
    for row in read_csv(base / "categorical_value_profile.csv"):
        frequencies[field_key(row)].append(row)
    registry = read_csv(base / "data_quality_rule_registry.csv")
    checkers = {row["id"]: row["check"] for row in registry}
    for row in registry:
        row["review_version"] = VERSION
        if row["id"] in DOMAIN_VALUES:
            row["values"] = DOMAIN_VALUES[row["id"]]
            row["review_method"] = "observed_label_variants"
        if row["id"] == "STATUS_DOMAIN":
            row["description"] = "Observed decision status matches a documented category"
            row["rationale"] = "Capitalization and spacing around the hyphen can vary by release."
        if row["id"] == "REPRESENTATION_DOMAIN":
            row["description"] = "Agent representation indicator expresses yes or no"
            row["rationale"] = "Release exports represent the binary response as Y/N or Yes/No."
    results = read_csv(base / "data_quality_rule_results.csv")
    for row in results:
        if row["evaluation_status"] != "measured":
            continue
        key = field_key(row, "column")
        if row["rule_id"] in DOMAIN_VALUES:
            review_domain(row, frequencies[key])
        elif checkers[row["rule_id"]] == "present":
            review_presence(row, present_columns[key], types[key])
    numeric = read_csv(base / "numeric_statistics.csv")
    for row in numeric:
        key = field_key(row)
        column = present_columns[key]
        formulas, date_styles = types[key]["f"], types[key]["x"]
        excluded = number(row, "invalid_numeric")
        invalid = excluded - formulas - date_styles
        if invalid < 0 or number(row, "valid_numeric") + excluded != number(column, "nonblank"):
            raise ValueError(f"Numeric eligibility fails to reconcile for {key}")
        row.update(invalid_numeric=invalid, excluded_from_numeric_statistics=excluded,
                   unsupported_formula_values=formulas, unsupported_date_styled_values=date_styles)
        column.update(incompatible_nonblank=invalid, unexpected_format_count=invalid,
                      unsupported_numeric_nonblank=formulas + date_styles)
    exceptions = [
        {**row, "scope": "business_rule", "code": row["rule_id"], "carried_from": ""}
        for row in results if number(row, "flagged_rows")
    ]
    exceptions.extend(row for row in read_csv(base / "data_quality_exceptions.csv")
                      if row["scope"] != "business_rule")
    return {
        "column_quality_profile": columns, "numeric_statistics": numeric, "data_quality_rule_registry": registry,
        "data_quality_rule_results": results, "data_quality_exceptions": exceptions,
    }


def resolve_snapshot(root: Path, scope: str, snapshot: str | None) -> Path:
    """Resolve a reviewed input within the profiling report directory."""
    pointer = load(root / f"{scope}-latest.json") if snapshot is None else None
    path = (root / (snapshot if snapshot is not None else pointer["path"])).resolve()
    if not path.is_relative_to((root / "reports").resolve()):
        raise ValueError("Analytical snapshot must be inside the profiling reports directory")
    if pointer and sha256_file(path / "profiling_summary.json") != pointer["summary_sha256"]:
        raise ValueError("Analytical snapshot summary checksum mismatch")
    return path


def publish_review(root: Path, scope: str, snapshot: str | None = None) -> Path:
    """Verify the source snapshot and publish all reviewed reports atomically."""
    root = root.resolve()
    for protected in (Path("data/raw").resolve(), Path("data/staging").resolve()):
        if root.is_relative_to(protected) or protected.is_relative_to(root):
            raise ValueError("Review output must be separate from sources and upstream reports")
    if not (root / "reports").is_dir():
        raise ValueError("Profiling output must contain completed analytical reports")
    with output_lock(root):
        base = resolve_snapshot(root, scope, snapshot)
        summary_path = base / "profiling_summary.json"
        summary = load(summary_path)
        hashes = summary["analytical_sha256"]
        required = {f"{name}.csv" for name in REPORTS if name != "profiling_performance"}
        required.add("profiling_evidence_manifest.json")
        if (summary["scope"] != scope or required != hashes.keys()
                or any(sha256_file(base / name) != digest for name, digest in hashes.items())):
            raise ValueError("Analytical snapshot scope or checksums disagree")
        revised = review_reports(base)
        destination = root / "reports" / f"{scope}-reviewed-{uuid4().hex}"
        destination.mkdir()
        complete = False
        try:
            for name in sorted(required | {"profiling_performance.csv", "run_performance.json"}):
                path = destination / name
                report = path.stem
                if report in revised:
                    write_csv(path, revised[report], REPORTS[report])
                    summary["report_row_counts"][report] = len(revised[report])
                else:
                    shutil.copyfile(base / name, path)
            summary.update(review_version=VERSION, base_analytical_summary_sha256=sha256_file(summary_path),
                           review_implementation_sha256=sha256_file(Path(__file__)),
                           analytical_sha256={name: sha256_file(destination / name) for name in sorted(required)})
            dump(destination / "profiling_summary.json", summary)
            target = root / f"{scope}-reviewed-latest.json"
            temp = target.with_suffix(".tmp")
            dump(temp, {"path": destination.relative_to(root).as_posix(),
                        "summary_sha256": sha256_file(destination / "profiling_summary.json")})
            temp.replace(target)
            complete = True
        finally:
            if not complete:
                discard(destination, root)
    return destination


def main() -> int:
    """Validate and revise the analytical result without opening a source workbook."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--scope", choices=("pilot", "full"), default="full")
    parser.add_argument("--snapshot", help="Input report path relative to the profiling output directory")
    args = parser.parse_args()
    print(publish_review(args.output, args.scope, args.snapshot))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
