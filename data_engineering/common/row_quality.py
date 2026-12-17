"""Run Phase 2.4 source quality profiling and publish verified local artifacts."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import csv
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Iterator
from uuid import uuid4

import duckdb
import openpyxl
import pyarrow
import pyarrow.parquet as pq

from .quality_rules import coverage, evaluate
from .quality_sql import (
    FINGERPRINT_VERSION, Row, column_profile, connect, json_value, key_profiles,
    literal, prepare, write_evidence,
)
from .quality_xml import stage_workbook
from .schema_analyzer import RELEASE_KEY, read_csv, read_inputs, release_context
from .source_inventory import sha256_file, utc_timestamp
from .workbook_profiler import peak_rss_bytes, source_stat_key

LOGGER = logging.getLogger(__name__)
VERSION = "2.4.0"
DEFAULT_OUTPUT = Path("data/exports/profiling/row_quality")
BASE_ROWS = {"disclosure": 6_329_404, "worksites": 5_783_343, "appendix_a": 4_190}
PILOT = frozenset({
    ("disclosure", "2019", ""), ("disclosure", "2020", "1"),
    ("worksites", "2024", "4"), ("appendix_a", "2022", "4"),
})
RELEASE_COLUMNS = (*RELEASE_KEY, "workbook_id", "worksheet_ordinal", "schema_id")
COLUMN_COLUMNS = (*RELEASE_COLUMNS, "column_ordinal", "normalized_column_name", "original_column_name")
REPORTS = {
    "release_quality_summary": RELEASE_COLUMNS,
    "column_quality_profile": COLUMN_COLUMNS,
    "column_type_profile": (*COLUMN_COLUMNS, "storage_type", "category", "observations"),
    "numeric_statistics": COLUMN_COLUMNS,
    "date_statistics": COLUMN_COLUMNS,
    "date_format_profile": (*COLUMN_COLUMNS, "input_format", "excel_number_format_id"),
    "date_month_profile": (*COLUMN_COLUMNS, "calendar_year", "calendar_month"),
    "categorical_value_profile": (*COLUMN_COLUMNS, "rank", "value", "observations"),
    "key_uniqueness_profile": (*RELEASE_COLUMNS, "candidate_key"),
    "key_multiplicity_profile": (*RELEASE_COLUMNS, "candidate_key", "multiplicity", "distinct_keys"),
    "duplicate_profile": RELEASE_COLUMNS,
    "data_quality_rule_registry": ("rule_registry_version", "id", "description", "classification", "severity"),
    "data_quality_rule_results": (*RELEASE_COLUMNS, "column", "rule_id", "evaluation_status"),
    "data_quality_exceptions": (*RELEASE_COLUMNS, "scope", "code", "severity"),
    "reporting_period_evidence": RELEASE_COLUMNS,
    "profiling_performance": RELEASE_COLUMNS,
}


@dataclass(frozen=True)
class Settings:
    """Per-process bounds. Workers operate with one DuckDB execution thread."""

    batch_rows: int = 8192
    shared_cache_mib: int = 64
    sql_memory_mib: int = 384
    sql_scratch_mib: int = 2048


@dataclass(frozen=True)
class Job:
    """A verified source release and the profile settings bound to that release."""

    raw_root: Path
    output: Path
    release: Row
    layout: Row
    field_layouts: dict[str, Row]
    projections: dict[str, tuple[str, ...]]
    absent_fields: tuple[str, ...]
    config: Row
    settings: Settings
    version_digest: str

    @property
    def source(self) -> Path:
        return self.raw_root / self.release["relative_path"]

    @property
    def checkpoint(self) -> Path:
        signature = fingerprint({
            "implementation": self.version_digest, "settings": asdict(self.settings),
            "config": self.config, "release": self.release, "layout": self.layout,
            "field_layouts": self.field_layouts, "absent_fields": self.absent_fields,
            "projections": self.projections,
        })
        return self.output / "checkpoints" / self.release["workbook_id"] / signature


def fingerprint(value: object) -> str:
    """Hash a canonical JSON object for checkpoint and projection identifiers."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def dump(path: Path, value: object) -> None:
    """Write stable UTF-8 JSON with strict numbers and canonical dates."""
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, sort_keys=True, default=json_value, allow_nan=False)
        stream.write("\n")


def load(path: Path) -> Any:
    """Read UTF-8 JSON metadata."""
    return json.loads(path.read_text(encoding="utf-8"))


def implementation_digest() -> str:
    """Invalidate saved worksheet computations on source code or engine changes."""
    modules = (
        "row_quality.py", "quality_xml.py", "quality_sql.py", "quality_rules.py",
        "workbook_xml.py", "workbook_profiler.py",
    )
    return fingerprint({
        "version": VERSION,
        "modules": {name: sha256_file(Path(__file__).with_name(name)) for name in modules},
        "versions": {"duckdb": duckdb.__version__, "openpyxl": openpyxl.__version__,
                     "pyarrow": pyarrow.__version__, "python": list(sys.version_info[:3])},
    })


def file_record(path: Path) -> Row:
    """Identify a local artifact by byte size and SHA-256."""
    return {"bytes": path.stat().st_size, "sha256": sha256_file(path)}


def verify_file(path: Path, expected: Row) -> bool:
    """Check the recorded length and content hash of an artifact."""
    return path.is_file() and file_record(path) == expected


def source_stat(job: Job) -> tuple[int, int, int, int]:
    """Verify that the original file is unchanged against Phase 2.1."""
    source = job.source
    if not source.resolve().is_relative_to(job.raw_root.resolve()):
        raise ValueError("Source path resolves outside the read-only raw tree")
    before = source_stat_key(source)
    if source.stat().st_size != int(job.release["size_bytes"]) or sha256_file(source) != job.release["sha256"]:
        raise ValueError("Source SHA-256 or size differs from the verified inventory")
    if source_stat_key(source) != before:
        raise ValueError("Source changed during checksum validation")
    return before


def discard(path: Path, root: Path) -> None:
    """Remove only a verified generated directory rooted in this output area."""
    if not path.resolve().is_relative_to(root.resolve()) or path.resolve() == root.resolve():
        raise ValueError(f"Refusing to remove a path outside generated artifacts: {path}")
    shutil.rmtree(path)


def read_checkpoint(path: Path) -> Row | None:
    """Reject incomplete, stale or damaged evidence and report payloads."""
    try:
        meta = load(path / "checkpoint.json")
        if meta["signature"] != path.name or set(meta["artifacts"]) != {"metrics.json", "evidence.parquet"}:
            return None
        if not all(verify_file(path / name, spec) for name, spec in meta["artifacts"].items()):
            return None
        return meta
    except (OSError, KeyError, TypeError, ValueError):
        return None


def process(job: Job, require_existing: bool = False) -> tuple[Path, Row, bool]:
    """Hash the original, restore a checkpoint or execute one complete worksheet scan."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(process)d %(levelname)s %(message)s")
    start = time.perf_counter()
    recorded_start = utc_timestamp(datetime.now(UTC))
    cpu = time.process_time()
    before = source_stat(job)
    checkpoint = job.checkpoint
    cached = read_checkpoint(checkpoint)
    if cached is not None:
        if source_stat_key(job.source) != before:
            raise ValueError("Source changed while verifying its checkpoint")
        return checkpoint, cached, True
    if require_existing:
        raise ValueError("Verified checkpoint required for report-only execution")
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    for orphan in checkpoint.parent.glob("work-*"):
        discard(orphan, job.output)
    pending = checkpoint.parent / f"work-{uuid4().hex}"
    pending.mkdir()
    release = job.release
    context = release_context(release)
    reports = defaultdict(list)
    names = tuple(row["normalized_column_name"] for row in release["fields"])
    fields = {name: f"c{position}" for position, name in enumerate(names)}
    stage = pending / "cells.parquet"
    evidence = pending / "evidence.parquet"
    try:
        LOGGER.info("Starting %s (%s rows)", release["relative_path"], release["nonempty_data_rows"])
        start_scan = time.perf_counter()
        stage_stats = stage_workbook(
            job.source, stage, release, names, job.settings.batch_rows, job.settings.shared_cache_mib * 2**20,
            lambda rows: LOGGER.info("%s streamed %s rows", release["relative_path"], f"{rows:,}"),
        )
        if source_stat_key(job.source) != before:
            raise ValueError("Source changed during worksheet scan")
        scan_seconds = time.perf_counter() - start_scan
        stage_size = stage.stat().st_size
        start_sql = time.perf_counter()
        with connect(pending / "sql-spill", job.settings.sql_memory_mib, job.settings.sql_scratch_mib) as db:
            prepare(db, stage, stage_stats["excel_date_system"])
            for position, row in enumerate(release["fields"]):
                ctx = {**context, **{key: row[key] for key in COLUMN_COLUMNS[len(RELEASE_COLUMNS):]}}
                layout_evidence = job.field_layouts.get(names[position], {})
                ctx.update(layout_evidence_status=layout_evidence.get("mapping_status", "unavailable"),
                           layout_url=layout_evidence.get("official_source_url"),
                           layout_page=layout_evidence.get("pdf_page"))
                column_profile(db, position, ctx, stage_stats["observations"],
                               job.config["categorical_top_n"], reports)
            for name in job.absent_fields:
                reports["column_quality_profile"].append({
                    **context, "normalized_column_name": name, "structurally_absent": True,
                    "eligible_release_observations": stage_stats["observations"],
                    "observations": 0, "metric_method": "not_applicable",
                })
            write_evidence(db, evidence, fields, context["dataset_type"], job.projections)
            key_profiles(db, evidence, context, fields, reports)
            coverage(db, release, context, job.layout, fields, reports)
            evaluate(db, release, context, fields, job.config["rules"], job.field_layouts, job.layout, reports)
        if pq.ParquetFile(evidence).metadata.num_rows != stage_stats["observations"]:
            raise ValueError("Evidence Parquet row count disagrees with the worksheet")
        stage.unlink()
        spill = pending / "sql-spill"
        if spill.is_dir():
            discard(spill, job.output)
        quality = [row for row in reports["column_quality_profile"] if not row["structurally_absent"]]
        reports["release_quality_summary"].append({
            **context, "source_sha256": release["sha256"], "relative_path": release["relative_path"],
            "worksheet_name": release["worksheet_name"], **stage_stats,
            "source_columns": len(fields), "structurally_absent_fields": len(job.absent_fields),
            "mixed_type_columns": sum(row["mixed_storage_type_indicator"] for row in quality),
            "fully_blank_columns": sum(not row["nonblank"] for row in quality),
            "source_cells": len(fields) * stage_stats["observations"],
            **{key: sum(row[key] for row in quality)
               for key in ("missing_cells", "explicit_blank_cells", "empty_strings", "whitespace_only", "nonblank")},
        })
        dump(pending / "metrics.json", reports)
        artifacts = {path.name: file_record(path) for path in (pending / "metrics.json", evidence)}
        info = {
            "signature": checkpoint.name, "artifacts": artifacts,
            "performance": {
                **context, "relative_path": release["relative_path"], "start_utc": recorded_start,
                "finish_utc": utc_timestamp(datetime.now(UTC)), "elapsed_seconds": round(time.perf_counter() - start, 3),
                "scan_seconds": round(scan_seconds, 3), "sql_seconds": round(time.perf_counter() - start_sql, 3),
                "cpu_seconds": round(time.process_time() - cpu, 3), "peak_worker_rss_bytes": peak_rss_bytes(),
                "compressed_source_bytes": int(release["size_bytes"]), "stage_parquet_bytes": stage_size,
                "evidence_bytes": artifacts[evidence.name]["bytes"],
                "source_cells": len(fields) * stage_stats["observations"], "observations": stage_stats["observations"],
            },
        }
        dump(pending / "checkpoint.json", info)
        if checkpoint.exists():
            discard(checkpoint, job.output)
        pending.rename(checkpoint)
        LOGGER.info("Completed %s in %.1f seconds", release["relative_path"], info["performance"]["elapsed_seconds"])
        return checkpoint, info, False
    finally:
        if pending.exists():
            discard(pending, job.output)


def launch(job: Job, coordinator: Path, existing_only: bool, debug: bool) -> tuple[Path, Row, bool]:
    """Launch an isolated worker using files for control and its inherited log streams."""
    request = coordinator / f"{job.release['workbook_id']}.json"
    dump(request, {
        "job": {**asdict(job), "raw_root": str(job.raw_root), "output": str(job.output)},
        "existing_only": existing_only, "debug": debug,
    })
    result = subprocess.run([sys.executable, "-m", __spec__.name, "--worker-job", str(request)], check=False)
    response = load(request.with_suffix(".result.json"))
    if result.returncode:
        raise ValueError(response["error"])
    return Path(response["checkpoint"]), response["metadata"], response["reused"]


def work(request: Path) -> int:
    """Execute an isolated workbook job on behalf of the locked coordinator."""
    request_data = load(request)
    arguments = request_data["job"]
    arguments["raw_root"] = Path(arguments["raw_root"])
    arguments["output"] = Path(arguments["output"])
    arguments["settings"] = Settings(**arguments["settings"])
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(process)d %(levelname)s %(message)s")
    logging.Formatter.converter = time.gmtime
    response = request.with_suffix(".result.json")
    try:
        path, meta, reused = process(Job(**arguments), request_data["existing_only"])
    except Exception as error:
        LOGGER.error("Worker failed: %s", error, exc_info=request_data["debug"])
        dump(response, {"error": str(error)})
        return 2
    dump(response, {"checkpoint": str(path), "metadata": meta, "reused": reused})
    return 0


def projection_catalog(releases: list[Row]) -> tuple[dict[str, dict[str, tuple[str, ...]]], dict[str, Row]]:
    """Plan one shared-label digest per distinct schema intersection within a family."""
    schemas: dict[str, dict[str, set[str]]] = defaultdict(dict)
    for release in releases:
        names = [row["normalized_column_name"] for row in release["fields"]]
        if not all(names) or len(set(names)) != len(names):
            raise ValueError(f"Ambiguous normalized positions in {release['relative_path']}")
        schemas[release["dataset_type"]][release["schema_id"]] = set(names)
    plans: dict[str, dict[str, tuple[str, ...]]] = defaultdict(dict)
    catalog: dict[str, Row] = {}
    for family, variants in sorted(schemas.items()):
        ordered = sorted(variants)
        for i, left in enumerate(ordered):
            for right in ordered[i + 1:]:
                fields = tuple(sorted(variants[left] & variants[right]))
                if not fields:
                    continue
                name = f"shared_{fingerprint(fields)[:16]}"
                for schema in (left, right):
                    plans[schema][name] = fields
                entry = catalog.setdefault(name, {"fields": fields, "schema_pairs": [], "dataset_type": family})
                if tuple(entry["fields"]) != fields or entry["dataset_type"] != family:
                    raise ValueError(f"Ambiguous projection identifier {name}")
                entry["schema_pairs"].append([left, right])
    return {schema: dict(sorted(plan.items())) for schema, plan in plans.items()}, catalog


def inputs(staging: Path, registry: Path) -> tuple[list[Row], dict, list[Row], dict, dict]:
    """Reconcile published Phase 2.3 metadata with the verified Phase 2.2 inventory."""
    releases, layouts, _, _ = read_inputs(staging)
    summary_path = registry / "schema_analysis_summary.json"
    registry_summary = load(summary_path)
    hashes = registry_summary["csv_sha256"]
    if len(hashes) != 11 or not all((registry / name).is_file() and sha256_file(registry / name) == digest
                                    for name, digest in hashes.items()):
        raise ValueError("Phase 2.3 report hashes disagree with the registry summary")
    candidate = read_csv(registry / "candidate_column_mapping.csv")
    if len(candidate) != 57 or any(row["review_status"] != "pending_review" for row in candidate):
        raise ValueError("Expected all 57 historical mappings pending review")
    registry_releases = {row["workbook_id"]: row for row in read_csv(registry / "release_schema_mapping.csv")}
    if len(registry_releases) != len(releases) or any(
        {key: value for key, value in release.items() if key != "fields"} != registry_releases.get(release["workbook_id"])
        for release in releases
    ):
        raise ValueError("Phase 2.3 release lineage disagrees with Phase 2.2")
    observed_columns = read_csv(registry / "schema_columns.csv")
    pairs = {(row["workbook_id"], row["column_ordinal"]): row for row in observed_columns}
    for release in releases:
        for field in release["fields"]:
            row = pairs.pop((field["workbook_id"], field["column_ordinal"]))
            if not all(row.get(key) == value for key, value in field.items() if key in row):
                raise ValueError("Phase 2.3 observed columns disagree with Phase 2.2")
    if pairs or len(observed_columns) != 3260:
        raise ValueError("Phase 2.3 column count differs from the baseline")
    count_by_family: Counter = Counter()
    for release in releases:
        count_by_family[release["dataset_type"]] += int(release["nonempty_data_rows"])
    if count_by_family != BASE_ROWS:
        raise ValueError("Phase 2.2 family row counts disagree with the baseline")
    evidence: dict[str, dict[str, Row]] = defaultdict(dict)
    for row in read_csv(registry / "official_layout_mapping.csv"):
        if row["column_ordinal"]:
            evidence[row["workbook_id"]][row["normalized_column_name"]] = row
    return (
        releases, layouts, read_csv(registry / "schema_exceptions.csv"), evidence,
        {"schema_analysis_summary.json": sha256_file(summary_path), **hashes},
    )


def validate_config(config: Row) -> None:
    """Reject unsupported or ambiguous checks before a workbook is opened."""
    checkers = {"present", "regex", "domain", "us_postal", "positive", "numeric_order", "integer",
                "period", "date_order"}
    if not config["version"] or not 1 <= config["categorical_top_n"] <= 1000:
        raise ValueError("Invalid version or categorical limit in rule registry")
    seen: set[str] = set()
    for rule in config["rules"]:
        if (not all(rule.get(field) for field in ("id", "description", "rationale", "families", "scope", "evidence"))
                or rule["id"] in seen or set(rule["families"]) - BASE_ROWS.keys()
                or rule["check"] not in checkers or rule["classification"] not in {
                    "source_confirmed", "potential_anomaly", "exploratory_observation"
                } or rule["severity"] not in {"warning", "review", "information"}):
            raise ValueError(f"Invalid rule configuration: {rule.get('id', '<missing>')}")
        re.compile(rule["scope"])
        seen.add(rule["id"])


@contextmanager
def output_lock(output: Path) -> Iterator[None]:
    """Coordinate one writer for the checkpoint and publication area."""
    output.mkdir(parents=True, exist_ok=True)
    with (output / "write.lock").open("a+b") as file:
        if file.tell() == 0:
            file.write(b"1")
            file.flush()
        file.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def write_csv(path: Path, rows: list[Row], base: tuple[str, ...]) -> None:
    """Publish stable report fields with required identities first."""
    columns = list(base) + sorted(set().union(*(row.keys() for row in rows)) - set(base))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({
                key: json.dumps(val, sort_keys=True, separators=(",", ":")) if isinstance(val, (tuple, list, dict))
                else val for key, val in row.items()
            })


def verify_evidence_manifest(output: Path, manifest: Row) -> None:
    """Reconcile all evidence paths, bytes, hashes and row counts."""
    keys = set()
    total = 0
    for entry in manifest["workbooks"]:
        path = (output / entry["parquet_path"]).resolve()
        if not path.is_relative_to((output / "checkpoints").resolve()):
            raise ValueError(f"Invalid evidence path: {path}")
        if not verify_file(path, {"bytes": entry["bytes"], "sha256": entry["sha256"]}):
            raise ValueError(f"Evidence manifest checksum mismatch: {path}")
        with pq.ParquetFile(path) as table:
            if (table.metadata.num_rows != entry["rows"] or
                    table.schema_arrow.names != entry["parquet_columns"]):
                raise ValueError(f"Evidence manifest metadata disagrees: {path}")
        if entry["workbook_id"] in keys:
            raise ValueError(f"Duplicate evidence manifest release: {path}")
        keys.add(entry["workbook_id"])
        total += entry["rows"]
    if total != manifest["observations"] or len(keys) != manifest["workbook_count"]:
        raise ValueError("Evidence manifest totals fail to reconcile")


def publish(output: Path, scope: str, completed: list[tuple[Job, Path, Row, bool]], issues: list[Row],
            config: Row, catalog: dict[str, Row], input_hashes: Row, operational: Row) -> Path:
    """Publish an immutable validated snapshot through a single atomic pointer replacement."""
    reports: dict[str, list[Row]] = defaultdict(list)
    workbooks = []
    counts: Counter = Counter()
    years: Counter = Counter()
    selected = set()
    for job, path, checkpoint, reused in completed:
        release = job.release
        selected.add(release["workbook_id"])
        for name, rows in load(path / "metrics.json").items():
            reports[name].extend(rows)
        reports["profiling_performance"].append({**checkpoint["performance"], "checkpoint_reused": reused})
        count = int(release["nonempty_data_rows"])
        counts[release["dataset_type"]] += count
        years[release["dataset_type"], release["fiscal_year"]] += count
        evidence = path / "evidence.parquet"
        with pq.ParquetFile(evidence) as table:
            parquet_columns = table.schema_arrow.names
        workbooks.append({
            **release_context(release), **checkpoint["artifacts"]["evidence.parquet"],
            "source_sha256": release["sha256"],
            **{key: release[key] for key in ("relative_path", "worksheet_name", "xml_part")},
            "parquet_path": evidence.relative_to(output).as_posix(), "rows": count,
            "parquet_columns": parquet_columns, "projection_columns": sorted(job.projections),
            "excel_date_system": reports["release_quality_summary"][-1]["excel_date_system"],
        })
    reports["data_quality_exceptions"].extend(row for row in issues if row["workbook_id"] in selected)
    reports["data_quality_rule_registry"] = [
        {"rule_registry_version": config["version"], **rule} for rule in config["rules"]
    ]
    present = sum(not row["structurally_absent"] for row in reports["column_quality_profile"])
    absent = len(reports["column_quality_profile"]) - present
    schemas = len({job.release["schema_id"] for job, _, _, _ in completed})
    if scope == "full" and (len(workbooks), counts, present, absent, schemas) != (45, BASE_ROWS, 3260, 7128, 9):
        raise ValueError("Full report totals disagree with Phases 2.2 and 2.3")
    if sum(row["observations"] for row in reports["release_quality_summary"]) != sum(counts.values()):
        raise ValueError("Release summaries disagree with evidence manifest")
    manifest = {
        "fingerprint_version": FINGERPRINT_VERSION, "format": "Parquet", "unit": "raw release observations",
        "scope": scope, "workbook_count": len(workbooks), "observations": sum(counts.values()),
        "path_base": "profiling output root", "projections": catalog, "workbooks": workbooks,
    }
    verify_evidence_manifest(output, manifest)
    root = output / "reports"
    root.mkdir(exist_ok=True)
    pending = root / f"publishing-{uuid4().hex}"
    pending.mkdir()
    try:
        hashes = {}
        for name, base in REPORTS.items():
            filename = name + ".csv"
            write_csv(pending / filename, reports[name], base)
            if name != "profiling_performance":
                hashes[filename] = sha256_file(pending / filename)
        dump(pending / "profiling_evidence_manifest.json", manifest)
        hashes["profiling_evidence_manifest.json"] = sha256_file(pending / "profiling_evidence_manifest.json")
        dump(pending / "profiling_summary.json", {
            "version": VERSION, "rule_registry_version": config["version"], "scope": scope,
            "status": "reconciled", "unit": "raw release observations", "release_count": len(workbooks),
            "worksheet_count": len(workbooks), "source_sha256_verified": len(workbooks),
            "normalized_schemas": schemas, "observations": sum(counts.values()),
            "observations_by_family": dict(counts), "observations_by_family_and_fiscal_year": [
                {"dataset_type": family, "fiscal_year": year, "observations": count}
                for (family, year), count in sorted(years.items())
            ],
            "present_columns": present, "structurally_absent_fields": absent, "pending_historical_candidates": 57,
            "carried_exceptions": sum(row["workbook_id"] in selected for row in issues),
            "report_row_counts": {name: len(rows) for name, rows in reports.items() if name != "profiling_performance"},
            "analytical_sha256": hashes, "upstream_sha256": input_hashes,
            "evidence_bytes": sum(entry["bytes"] for entry in workbooks),
        })
        operational.update(
            completed_at_utc=utc_timestamp(datetime.now(UTC)),
            run_seconds=round(time.perf_counter() - operational.pop("timer"), 3),
            worker_max_peak_rss_bytes=max((row["peak_worker_rss_bytes"] or 0 for row in
                                           reports["profiling_performance"]), default=0) or None,
            coordinator_peak_rss_bytes=peak_rss_bytes(), disk_free_after_bytes=shutil.disk_usage(output).free,
            source_worker_cpu_seconds=round(sum(row["cpu_seconds"] for row in reports["profiling_performance"]), 3),
            largest_stage_parquet_bytes=max(row["stage_parquet_bytes"] for row in reports["profiling_performance"]),
        )
        dump(pending / "run_performance.json", operational)
        destination = root / f"{scope}-{uuid4().hex}"
        pending.rename(destination)
        pointer = output / f"{scope}-latest.json"
        temporary = pointer.with_suffix(".tmp")
        dump(temporary, {
            "path": destination.relative_to(output).as_posix(),
            "summary_sha256": sha256_file(destination / "profiling_summary.json"),
        })
        temporary.replace(pointer)
    finally:
        if pending.exists():
            discard(pending, output)
    return destination


def run(args: argparse.Namespace) -> Path:
    """Validate inputs, coordinate scans, and publish only complete selected results."""
    timer = time.perf_counter()
    started = utc_timestamp(datetime.now(UTC))
    output = args.output.resolve()
    raw = args.raw.resolve()
    staging = args.staging.resolve()
    if (output.is_relative_to(raw) or raw.is_relative_to(output) or output.is_relative_to(staging)
            or staging.is_relative_to(output)):
        raise ValueError("Use a dedicated output directory separate from raw workbooks and prior reports")
    config = load(args.rules)
    validate_config(config)
    releases, layouts, issues, evidence, input_hashes = inputs(staging, args.registry or staging / "schema_analysis")
    plans, catalog = projection_catalog(releases)
    union = defaultdict(set)
    for release in releases:
        union[release["dataset_type"]].update(row["normalized_column_name"] for row in release["fields"])
    settings = Settings(args.batch_rows, args.shared_cache_mib, args.sql_memory_mib, args.sql_scratch_mib)
    engine_digest = implementation_digest()
    jobs = []
    for release in releases:
        if args.pilot and (release["dataset_type"], release["fiscal_year"], release["quarter"]) not in PILOT:
            continue
        key = tuple(release[field] for field in RELEASE_KEY)
        names = {field["normalized_column_name"] for field in release["fields"]}
        jobs.append(Job(raw, output, release, layouts[key], evidence[release["workbook_id"]],
                        plans.get(release["schema_id"], {}), tuple(sorted(union[release["dataset_type"]] - names)),
                        config, settings, engine_digest))
    scope = "pilot" if args.pilot else "full"
    LOGGER.info("Starting %s with %s releases and %s workers", scope, len(jobs), args.workers)
    with output_lock(output):
        free_before = shutil.disk_usage(output).free
        finished: dict[str, tuple[Job, Path, Row, bool]] = {}
        failures = []
        coordinator = output / f"worker-control-{uuid4().hex}"
        coordinator.mkdir()
        try:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                scheduled = {pool.submit(launch, job, coordinator, args.existing_only, args.debug): job for job in
                             sorted(jobs, key=lambda job: -int(job.release["size_bytes"]))}
                for task in as_completed(scheduled):
                    job = scheduled[task]
                    label = job.release["relative_path"]
                    try:
                        path, checkpoint, reused = task.result()
                    except Exception as exc:
                        failures.append(label)
                        LOGGER.error("%s failed: %s", label, exc, exc_info=args.debug)
                        continue
                    finished[job.release["workbook_id"]] = job, path, checkpoint, reused
                    LOGGER.info("%s %s (%d/%d)", "Reused" if reused else "Recorded", label, len(finished), len(jobs))
        finally:
            discard(coordinator, output)
        if failures:
            raise ValueError(f"{len(failures)} selected workbooks failed. A complete report was not published.")
        return publish(output, scope, [finished[job.release["workbook_id"]] for job in jobs], issues, config, catalog,
                       input_hashes, {
                           "timer": timer, "start_utc": started, "workers": args.workers,
                           "settings": asdict(settings), "disk_free_before_bytes": free_before,
                           "checkpoints_reused": sum(result[3] for result in finished.values()),
                           "workbooks_scanned": sum(not result[3] for result in finished.values()),
                       })


def main(argv: list[str] | None = None) -> int:
    """Run the Phase 2.4 CLI and surface failures with an actionable exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--staging", type=Path, default=Path("data/staging"))
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--rules", type=Path, default=Path("config/data_quality_rules.json"))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--batch-rows", type=int, default=Settings.batch_rows)
    parser.add_argument("--shared-cache-mib", type=int, default=Settings.shared_cache_mib)
    parser.add_argument("--sql-memory-mib", type=int, default=Settings.sql_memory_mib)
    parser.add_argument("--sql-scratch-mib", type=int, default=Settings.sql_scratch_mib)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--existing-only", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--worker-job", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker_job:
        return work(args.worker_job)
    if not 1 <= args.workers <= 61 or not 1 <= args.batch_rows <= 65536 or args.shared_cache_mib < 0:
        parser.error("Invalid worker count or batch/cache bounds")
    if args.sql_memory_mib < 64 or args.sql_scratch_mib < 64:
        parser.error("Use at least 64 MiB each for SQL memory and scratch")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(process)d %(levelname)s %(message)s")
    logging.Formatter.converter = time.gmtime
    try:
        destination = run(args)
    except (OSError, ValueError, KeyError, duckdb.Error) as error:
        LOGGER.error("%s", error, exc_info=args.debug)
        return 2
    print(destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

