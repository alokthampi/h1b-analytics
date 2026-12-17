"""Build the Phase 2.3 schema registry from verified Phase 2.1/2.2 metadata."""

import argparse
import csv
import hashlib
import json
import logging
from collections import Counter, defaultdict
from contextlib import ExitStack
from itertools import pairwise
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .schema_layouts import LayoutField, read_layout
from .source_inventory import sha256_file
from .workbook_profiler import (
    CHECKPOINT_DIR,
    EXCEPTION_COLUMNS,
    normalize_header,
    read_checkpoint,
    read_manifest,
    write_json_atomic,
)

VERSION = "2.3.0"
BASELINE = {
    "selected_workbook_count": 45, "sheet_records": 45, "distinct_observed_schemas": 9,
    "column_records": 3260, "nonempty_data_rows": 12116937,
}
PROFILE_CSVS = (
    "workbook_inventory", "worksheet_inventory", "column_inventory",
    "record_layout_inventory", "workbook_profile_exceptions",
)
RELEASE_KEY = ("dataset_type", "fiscal_year", "quarter", "release_type")
Row = dict[str, Any]

# Candidates apply only when one label disappears and the other appears.
HISTORICAL_PAIRS = (
    ("new_concurrent_employment", "new_concurrent_emp", "high", "Abbreviated employment label"),
    ("soc_name", "soc_title", "high", "Both labels identify the SOC occupation title"),
    ("total_workers", "total_worker_positions", "high", "Both labels describe requested worker totals"),
    ("employment_start_date", "period_of_employment_start_date", "medium", "Same start-date concept; scope may differ"),
    ("employment_end_date", "period_of_employment_end_date", "medium", "Same end-date concept; scope may differ"),
    ("period_of_employment_start_date", "begin_date", "medium", "Certified-period versus requested-period wording"),
    ("period_of_employment_end_date", "end_date", "medium", "Certified-period versus requested-period wording"),
    ("employer_address", "employer_address1", "low", "Unsplit address may differ from address line one"),
    ("case_submitted", "received_date", "low", "Submission and receipt may be different events"),
    ("employer_business_dba", "trade_name_dba", "high", "Employer DBA label"),
    ("agent_attorney_law_firm_business_name", "lawfirm_name_business_name", "high", "Representative firm or business name"),
    ("pw_non_oes_year_1", "pw_other_year", "medium", "Primary worksite non-OES or other wage source year"),
    ("labor_con_agree", "agree_to_lc_statement", "medium", "Labor condition statement agreement; compare form versions"),
    ("public_disclosure_location", "public_disclosure", "medium", "Public disclosure labels; placement and response scope need review"),
)


def read_csv(path: Path) -> list[Row]:
    """Read a published metadata CSV."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_row(record: Row) -> Row:
    """Convert a checkpoint record to its CSV representation."""
    return {key: "" if value is None else str(value) for key, value in record.items()}


def index(rows: list[Row], *keys: str) -> dict[tuple[str, ...], Row]:
    """Index rows without losing duplicate keys."""
    result = {tuple(row[key] for key in keys): row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"Duplicate metadata key for {keys}")
    return result


def fingerprint(names: list[str]) -> str:
    """Reproduce the Phase 2.2 ordered normalized fingerprint."""
    return hashlib.sha256(json.dumps(names, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def read_inputs(staging: Path) -> tuple[list[Row], dict, list[Row], dict]:
    """Reconcile report hashes, manifest identifiers and all saved sheet/column evidence."""
    manifest = staging / "source_inventory.csv"
    previous = json.loads((staging / "workbook_profile_summary.json").read_text(encoding="utf-8"))
    inventory = json.loads((staging / "source_inventory_summary.json").read_text(encoding="utf-8"))
    hashes = {path.name: sha256_file(path) for path in (
        manifest, staging / "source_inventory_summary.json", staging / "workbook_profile_summary.json",
        *(staging / f"{name}.csv" for name in PROFILE_CSVS),
    )}
    for name, digest in {**previous["csv_sha256"], manifest.name: inventory["inventory_csv_sha256"]}.items():
        if hashes.get(name) != digest:
            raise ValueError(f"Published metadata checksum mismatch: {name}")
    if set(previous["csv_sha256"]) != {f"{name}.csv" for name in PROFILE_CSVS}:
        raise ValueError("Phase 2.2 summary does not identify all five CSVs")
    workbooks, sheets, columns, layouts, issues = [
        read_csv(staging / f"{name}.csv") for name in PROFILE_CSVS
    ]
    entries = read_manifest(manifest)
    sheets_by_id = index(sheets, "workbook_id")
    books_by_id = index(workbooks, "workbook_id")
    layouts_by_release = index(layouts, *RELEASE_KEY)
    by_sheet = defaultdict(list)
    for row in columns:
        by_sheet[row["workbook_id"], row["worksheet_ordinal"]].append(row)
    releases = []
    for entry in entries:
        key = (entry.workbook_id,)
        book, sheet = books_by_id[key], sheets_by_id[key]
        fields = sorted(by_sheet.pop((*key, sheet["worksheet_ordinal"])), key=lambda row: int(row["column_ordinal"]))
        path = staging / CHECKPOINT_DIR / f"{entry.workbook_id}.json"
        cached = read_checkpoint(path, entry)
        if (cached is None or csv_row(cached["workbook"]) != book
                or [csv_row(row) for row in cached["worksheets"]] != [sheet]
                or [csv_row(row) for row in cached["columns"]] != fields):
            raise ValueError(f"Checkpoint and reports disagree: {entry.relative_path}")
        hashes[f"{CHECKPOINT_DIR}/{path.name}"] = sha256_file(path)
        names = [row["normalized_column_name"] for row in fields]
        originals = [row["original_column_name"] for row in fields]
        if ([int(row["column_ordinal"]) for row in fields] != list(range(1, len(fields) + 1))
                or names != [normalize_header(name) for name in originals]
                or fingerprint(names) != sheet["schema_sha256"]
                or len(fields) != int(sheet["actual_column_count"])
                or int(sheet["nonempty_data_rows"]) != int(book["nonempty_data_rows"])):
            raise ValueError(f"Schema metadata disagrees: {entry.relative_path}")
        for field in fields:
            name = field["normalized_column_name"]
            collision = name and len({raw for raw, norm in zip(originals, names) if norm == name}) > 1
            if field["normalized_name_collision"] != str(bool(collision)):
                raise ValueError(f"Collision flag disagrees: {entry.relative_path}")
        releases.append({
            **entry.lineage, **{field: sheet[field] for field in (
                "workbook_id", "worksheet_name", "worksheet_ordinal", "xml_part",
                "header_row", "schema_sha256", "nonempty_data_rows",
            )},
            "schema_id": f"{entry.lineage['dataset_type']}-v1-{sheet['schema_sha256']}",
            "fields": fields,
        })
    keys = index(releases, *RELEASE_KEY)
    if (by_sheet or set(keys) != set(layouts_by_release)
            or { (row["workbook_id"],) for row in releases } != set(books_by_id)
            or set(books_by_id) != set(sheets_by_id)):
        raise ValueError("Orphan or missing release, workbook, worksheet or column reference")
    totals = {
        "selected_workbook_count": len(releases), "sheet_records": len(sheets),
        "distinct_observed_schemas": len({row["schema_sha256"] for row in releases}),
        "column_records": len(columns),
        "nonempty_data_rows": sum(int(row["nonempty_data_rows"]) for row in releases),
    }
    for key, actual in totals.items():
        if actual != BASELINE[key] or actual != previous[key]:
            raise ValueError(f"Phase 2.2 discrepancy for {key}: actual {actual}, summary {previous[key]}, baseline {BASELINE[key]}")
    if sum(issue["code"].startswith(("worksheet_fiscal_year_mismatch", "worksheet_quarter_mismatch"))
           for issue in issues) != 6:
        raise ValueError("Expected six Phase 2.2 worksheet label conflicts")
    releases.sort(key=lambda row: (row["dataset_type"], int(row["fiscal_year"]), int(row["quarter"] or 4)))
    return releases, layouts_by_release, issues, hashes


def domain(name: str) -> str:
    """Assign a primary business domain using ordered, source-name rules."""
    if name in ("case_number", "case_status", "visa_class"):
        return "case"
    if name in ("case_submitted", "begin_date", "end_date") or "date" in name.split("_"):
        return "dates"
    if "workers" in name or name == "total_worker_positions":
        return "worker_counts"
    if name.startswith(("agent_", "lawfirm_", "state_of_highest", "name_of_highest")):
        return "attorney_agent"
    if name.startswith(("employer_", "naics_", "trade_name")):
        return "employer"
    if name.startswith(("job_title", "soc_")):
        return "occupation"
    if name.startswith(("pw_", "prevailing_wage", "wage_")):
        return "wages"
    if name.startswith(("worksite_", "secondary_entity", "total_worksite_")):
        return "worksite"
    if name.startswith(("appx_a_", "masters_exemption")):
        return "education_exemption"
    if "employment" in name or name in ("change_employer", "amended_petition", "full_time_position"):
        return "employment"
    return "administrative" if name else "unclassified"


def release_context(release: Row) -> Row:
    """Return stable join keys and release labels for reports."""
    return {key: release[key] for key in (*RELEASE_KEY, "workbook_id", "worksheet_ordinal", "schema_id")}


def issue(release: Row, code: str, detail: str) -> Row:
    """Capture new field or release evidence using the upstream exception contract."""
    return {
        **{key: release[key] for key in EXCEPTION_COLUMNS if key in release},
        "scope": "schema_analysis", "severity": "review", "code": code, "detail": detail,
    }


def reconcile_layouts(
    releases: list[Row], layouts: dict, reference: Path, issues: list[Row], hashes: dict,
) -> list[Row]:
    """Match normalized labels within applicable documents and retain both mismatch directions."""
    cache: dict[Path, tuple[list[LayoutField], str]] = {}
    result = []
    for release in releases:
        layout = layouts[tuple(release[key] for key in RELEASE_KEY)]
        filename = layout["reference_path"]
        fields, document_hash = [], ""
        if filename:
            path = (reference / filename).resolve()
            if not path.is_relative_to(reference):
                raise ValueError(f"Layout points outside reference root: {filename}")
            if path not in cache:
                if path.is_file():
                    digest = sha256_file(path)
                    parsed, problems = read_layout(path)
                    cache[path] = (parsed, digest)
                    hashes[f"reference/{filename}"] = digest
                    issues.extend(issue(release, "layout_extraction_review", problem) for problem in problems)
                else:
                    cache[path] = ([], "")
                    issues.append(issue(release, "layout_file_unavailable", filename))
            fields, document_hash = cache[path]
        by_name = defaultdict(list)
        for field in fields:
            by_name[normalize_header(field.name)].append(field)
        observed = Counter(row["normalized_column_name"] for row in release["fields"])
        verified = bool(fields and layout["mapping_confidence"] == "high")
        base = {
            **release_context(release), **layout, "reference_sha256": document_hash,
        }
        for column in release["fields"]:
            name = column["normalized_column_name"]
            matches = by_name.get(name, [])
            if not verified:
                status = "conflicting_layout" if layout["mapping_confidence"] == "conflicting" else "unresolved_layout"
            elif len(matches) > 1 or observed[name] > 1:
                status = "ambiguous_label"
            elif not matches:
                status = "field_missing_from_layout"
            else:
                status = "exact_label" if matches[0].name == column["original_column_name"] else "normalized_label"
            if status in ("ambiguous_label", "field_missing_from_layout"):
                issues.append(issue(release, status, f"Column {column['column_ordinal']}: {name}"))
            for match in matches or [None]:
                result.append({
                    **base, "column_ordinal": column["column_ordinal"], "normalized_column_name": name,
                    "original_column_name": column["original_column_name"], "mapping_status": status,
                    **layout_location(match),
                })
        for field in fields:
            if normalize_header(field.name) not in observed:
                status = "layout_field_missing_from_release" if verified else "unverified_layout_only_field"
                result.append({
                    **base, "normalized_column_name": normalize_header(field.name),
                    "mapping_status": status, **layout_location(field),
                })
                if verified:
                    issues.append(issue(release, status, f"PDF page {field.page}: {field.name}"))
    return result


def layout_location(field: LayoutField | None) -> Row:
    """Serialize PDF location without fabricating a declared type."""
    return {
        "official_field_name": field.name if field else "",
        "pdf_page": field.page if field else "",
        "official_field_ordinal": field.ordinal if field else "",
        "official_declared_type": "",
    }


def availability(release: Row, names: set[str]) -> list[Row]:
    """Emit named-column presence and positive nonblank evidence for one release."""
    columns = defaultdict(list)
    for field in release["fields"]:
        columns[field["normalized_column_name"]].append(field)
    result = []
    for name in sorted(names):
        fields = columns[name]
        populated = {field["populated_in_data"] for field in fields}
        data_state = "absent"
        if fields:
            data_state = "any_nonblank" if "True" in populated else (
                "no_nonblank" if populated == {"False"} else "unknown"
            )
        result.append({
            **release_context(release), "normalized_column_name": name, "present": bool(fields),
            "column_positions": "|".join(field["column_ordinal"] for field in fields),
            "data_population": data_state, "null_count": "",
        })
    return result


def fy_availability(releases: list[Row], matrix: list[Row]) -> list[Row]:
    """Summarize each family's scoped presence, including years with no release."""
    years = range(min(int(row["fiscal_year"]) for row in releases),
                  max(int(row["fiscal_year"]) for row in releases) + 1)
    fields = sorted({(row["dataset_type"], row["normalized_column_name"]) for row in matrix})
    evidence = defaultdict(Counter)
    for row in matrix:
        evidence[row["dataset_type"], int(row["fiscal_year"]), row["normalized_column_name"]][row["data_population"]] += 1
    result = []
    for family, name in fields:
        for year in years:
            counts = evidence[family, year, name]
            total = counts.total()
            present = total - counts["absent"]
            status = "no_release" if not total else (
                "absent" if not present else "all_releases" if present == total else "some_releases"
            )
            result.append({
                "dataset_type": family, "fiscal_year": year, "normalized_column_name": name,
                "release_count": total, "present_release_count": present,
                "absent_release_count": counts["absent"], "availability": status,
                "releases_with_nonblank": counts["any_nonblank"],
                "present_releases_without_nonblank": counts["no_nonblank"],
                "present_releases_population_unknown": counts["unknown"],
                "null_count": "",
            })
    return result


def compare_releases(old: Row, new: Row, evidence: dict) -> tuple[list[Row], list[Row]]:
    """Compare adjacent releases at normalized-label grain with collision guards."""
    base = {
        **release_context(new), "previous_workbook_id": old["workbook_id"],
        "previous_worksheet_ordinal": old["worksheet_ordinal"], "previous_schema_id": old["schema_id"],
        "previous_fiscal_year": old["fiscal_year"], "previous_quarter": old["quarter"],
        "previous_release_type": old["release_type"],
    }
    def columns(release: Row) -> dict[str, list[Row]]:
        grouped = defaultdict(list)
        for field in release["fields"]:
            grouped[field["normalized_column_name"]].append(field)
        return dict(grouped)

    before, after = columns(old), columns(new)
    removed, added = before.keys() - after.keys(), after.keys() - before.keys()
    shared = {name for name in before.keys() & after.keys()
              if name and len(before[name]) == len(after[name]) == 1}
    ranks = [{name: rank for rank, name in enumerate(name for name in items if name in shared)}
             for items in (before, after)]

    def event(kind: str, from_name: str = "", to_name: str = "") -> Row:
        prior, current = before.get(from_name, []), after.get(to_name, [])
        return {
            **base, "event": kind, "from_name": from_name, "to_name": to_name,
            "from_ordinal": "|".join(row["column_ordinal"] for row in prior),
            "to_ordinal": "|".join(row["column_ordinal"] for row in current),
            "from_original_names": json.dumps([row["original_column_name"] for row in prior], ensure_ascii=False),
            "to_original_names": json.dumps([row["original_column_name"] for row in current], ensure_ascii=False),
        }

    events = [event("removed", from_name=name) for name in sorted(removed)]
    events.extend(event("added", to_name=name) for name in sorted(added))
    for name in sorted(shared):
        if ranks[0][name] != ranks[1][name]:
            events.append(event("reordered", name, name))
        elif before[name][0]["column_ordinal"] != after[name][0]["column_ordinal"]:
            events.append(event("ordinal_shift", name, name))
        if before[name][0]["original_column_name"] != after[name][0]["original_column_name"]:
            events.append(event("original_label_changed", name, name))
    for name in sorted((before.keys() & after.keys()) - shared):
        events.append(event("ambiguous_label", name, name))

    candidates = []
    rules = {}
    for left, right, confidence, rationale in HISTORICAL_PAIRS:
        rules[left, right] = rules[right, left] = (confidence, rationale)
    for left in sorted(removed):
        for right in sorted(added):
            if not left or not right or len(before[left]) != 1 or len(after[right]) != 1:
                continue
            rule = rules.get((left, right))
            if not rule and left.replace("_", "") == right.replace("_", ""):
                rule = ("high", "Separator-only label difference")
            if not rule and (left == right + "_1" or right == left + "_1") and domain(right) in (
                "worksite", "wages", "worker_counts",
            ):
                rule = ("medium", "Primary worksite label with and without the first site ordinal")
            if rule:
                row = event("potential_rename", left, right)
                events.append(row)
                candidates.append({
                    **row, "confidence": rule[0], "rationale": rule[1], "review_status": "pending_review",
                    "evidence": "Adjacent release header observations",
                    "from_layout_evidence": evidence.get((old["schema_id"], left), ""),
                    "to_layout_evidence": evidence.get((new["schema_id"], right), ""),
                })
    return events or [event("unchanged")], candidates


def analyze(staging: Path, reference: Path) -> tuple[dict[str, list[Row]], Row]:
    """Build report rows with deterministic IDs and ordering from validated inputs."""
    releases, layouts, upstream_issues, hashes = read_inputs(staging)
    issues = [{**row, "carried_from": "2.2"} for row in upstream_issues]
    official = reconcile_layouts(releases, layouts, reference, issues, hashes)
    citations = defaultdict(set)
    for row in official:
        if row["mapping_status"] in ("exact_label", "normalized_label"):
            citations[row["schema_id"], row["normalized_column_name"]].add(
                f"{row['reference_filename']} p.{row['pdf_page']}"
            )
    evidence = {key: " | ".join(sorted(values)) for key, values in citations.items()}
    groups, families, names = defaultdict(list), defaultdict(list), defaultdict(set)
    schema_columns, domain_rows, type_rows = [], [], []
    for release in releases:
        groups[release["schema_id"]].append(release)
        families[release["dataset_type"]].append(release)
        for field in release["fields"]:
            name = field["normalized_column_name"]
            names[release["dataset_type"]].add(name)
            schema_columns.append({**release_context(release), **field})
            type_rows.append({
                **release_context(release), "column_ordinal": field["column_ordinal"],
                "normalized_column_name": name, "observed_data_type": "",
                "type_change_status": "not_assessable",
                "evidence": "Phase 2.2 records population flags only; no per-column type observations",
            })
            for flag in ("blank_header", "duplicate_header", "normalized_name_collision"):
                if field[flag] == "True":
                    issues.append(issue(release, flag, f"Column {field['column_ordinal']}: {name!r}"))
    registry = []
    for schema_id, members in sorted(groups.items()):
        first, last = members[0], members[-1]
        registry.append({
            "registry_version": VERSION, "schema_id": schema_id, "dataset_type": first["dataset_type"],
            "schema_sha256": first["schema_sha256"], "column_count": len(first["fields"]),
            "release_count": len(members), "first_fiscal_year": first["fiscal_year"],
            "last_fiscal_year": last["fiscal_year"],
            "fiscal_years": "|".join(sorted({row["fiscal_year"] for row in members})),
            "first_workbook_id": first["workbook_id"], "last_workbook_id": last["workbook_id"],
        })
        for field in first["fields"]:
            name = field["normalized_column_name"]
            domain_rows.append({
                "schema_id": schema_id, "dataset_type": first["dataset_type"],
                "column_ordinal": field["column_ordinal"], "normalized_column_name": name,
                "domain": domain(name), "classification_basis": "source_label_rule",
            })
    transitions, candidates = [], []
    for members in families.values():
        for old, new in pairwise(members):
            changes, suggestions = compare_releases(old, new, evidence)
            transitions.extend(changes)
            candidates.extend(suggestions)
    release_matrix = [row for release in releases for row in availability(release, names[release["dataset_type"]])]
    reports = {
        "schema_registry": registry,
        "release_schema_mapping": [{key: value for key, value in row.items() if key != "fields"} for row in releases],
        "schema_evolution": transitions,
        "schema_columns": schema_columns,
        "column_availability_by_fy": fy_availability(releases, release_matrix),
        "column_availability_by_release": release_matrix,
        "column_type_evolution": type_rows,
        "official_layout_mapping": official,
        "column_domain_mapping": domain_rows,
        "candidate_column_mapping": candidates,
        "schema_exceptions": issues,
    }
    summary = {
        "registry_version": VERSION, "schema_id_algorithm_version": 1,
        "status": "reconciled_with_review_items", "phase_2_2_reconciled": BASELINE,
        "row_count_unit": "raw release observations",
        "release_counts_by_family": {family: len(rows) for family, rows in families.items()},
        "schemas_by_family": dict(Counter(row["dataset_type"] for row in registry)),
        "events_by_family": {family: dict(Counter(row["event"] for row in transitions
                                                  if row["dataset_type"] == family)) for family in families},
        "layout_field_status_counts": dict(Counter(row["mapping_status"] for row in official)),
        "layout_release_evidence_counts": dict(Counter(
            row["mapping_confidence"] + "/" + row["reference_availability"] for row in layouts.values()
        )),
        "candidate_confidence_counts": dict(Counter(row["confidence"] for row in candidates)),
        "exception_counts": dict(Counter(row["code"] for row in issues)),
        "report_row_counts": {name: len(rows) for name, rows in reports.items()},
        "input_sha256": hashes,
    }
    return reports, summary


def publish(output: Path, reports: dict[str, list[Row]], summary: Row) -> None:
    """Stage all outputs and publish the hash-bearing summary last."""
    output.mkdir(parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        staged = {}
        hashes = {}
        for name, rows in reports.items():
            filename = f"{name}.csv"
            fields = list(dict.fromkeys(key for row in rows for key in row))
            with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=output, delete=False) as stream:
                path = Path(stream.name)
                cleanup.callback(path.unlink, missing_ok=True)
                writer = csv.DictWriter(stream, fields, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
            hashes[filename] = sha256_file(path)
            staged[filename] = path
        for filename, path in staged.items():
            path.replace(output / filename)
        write_json_atomic(output / "schema_analysis_summary.json", {**summary, "csv_sha256": hashes})


def main() -> int:
    """Run Phase 2.3 without opening any source workbook."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", type=Path, default=Path("data/staging"))
    parser.add_argument("--reference-root", type=Path, default=Path("data/reference"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/staging/schema_analysis"))
    args = parser.parse_args()
    output, reference, staging = (path.resolve() for path in (args.output_dir, args.reference_root, args.staging))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        protected = (Path("data/raw").resolve(), reference, staging / CHECKPOINT_DIR)
        if output == staging or any(output.is_relative_to(path) for path in protected):
            raise ValueError("Output directory overlaps a protected source or Phase 2.2 input directory")
        reports, summary = analyze(staging, reference)
        publish(output, reports, summary)
    except (OSError, ValueError, KeyError, ImportError) as exc:
        logging.error("Schema analysis failed: %s", exc)
        return 2
    logging.info("Published %d reports to %s", len(reports) + 1, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
