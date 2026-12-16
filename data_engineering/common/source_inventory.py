"""Inventory and reconcile the local OFLC LCA source workbooks."""

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import stat
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict

RAW_ROOT = Path("data/raw")
OUTPUT_DIR = Path("data/staging")
CSV_NAME = "source_inventory.csv"
SUMMARY_NAME = "source_inventory_summary.json"
MIB = 1024**2
GIB = 1024**3
HASH_CHUNK_SIZE = MIB
EXCEL_EXTENSIONS = {".xls", ".xlsx", ".xlsm", ".xlsb", ".xlt", ".xltx", ".xltm", ".xla", ".xlam"}
LOGGER = logging.getLogger(__name__)


class ExitCode(IntEnum):
    """CLI outcomes for clean, unreconciled, and incomplete runs."""

    OK = 0
    VALIDATION_FAILED = 1
    EXECUTION_ERROR = 2


class DatasetType(StrEnum):
    """Source families in the scoped OFLC catalog."""

    DISCLOSURE = "disclosure"
    WORKSITES = "worksites"
    APPENDIX_A = "appendix_a"


class ReleaseType(StrEnum):
    """Release labels independent of workbook reporting-period coverage."""

    ANNUAL = "annual"
    QUARTERLY = "quarterly"


@dataclass(frozen=True)
class Release:
    """Expected count of one workbook for this fiscal year, family, and period."""

    fiscal_year: int
    dataset_type: DatasetType
    quarter: int | None = None

    @property
    def period(self) -> str:
        """Return the grouping label used in validation counts."""
        return ReleaseType.ANNUAL if self.quarter is None else f"Q{self.quarter}"

    @property
    def release_type(self) -> ReleaseType:
        """Keep an explicit Q4 release distinct from an annual release."""
        return ReleaseType.ANNUAL if self.quarter is None else ReleaseType.QUARTERLY


# Project scope reconciled to the OFLC release tables. This baseline is independent
# of the discovered files. See docs/source_inventory.md for evidence and exclusions.
EXPECTED_RELEASES = frozenset(
    [Release(year, DatasetType.DISCLOSURE) for year in range(2017, 2020)]
    + [Release(year, DatasetType.DISCLOSURE, q) for year in range(2020, 2027) for q in range(1, 5)]
    + [
        Release(year, dataset, None if year <= 2021 else 4)
        for year in range(2020, 2027)
        for dataset in (DatasetType.WORKSITES, DatasetType.APPENDIX_A)
    ]
)
UNMARKED_ANNUAL_RELEASES = frozenset(release for release in EXPECTED_RELEASES if release.quarter is None)

YEAR_TOKEN = re.compile(r"\bfy\s*(\d+[a-z0-9]*|[a-z]?)\b")
QUARTER_TOKEN = re.compile(r"\bq(?:uarter)?\s*(\d+[a-z0-9]*|[a-z]?)\b")
ANNUAL_TOKEN = re.compile(r"\b(?:eoy|annual|end of year|full year)\b")
PROGRAM_PREFIX = re.compile(r"^(?:lca|h\s*1b)\b")
DATASET_MARKERS = {
    DatasetType.DISCLOSURE: re.compile(r"\b(?:disclosure|dislclosure)\b"),
    DatasetType.WORKSITES: re.compile(r"\bwork\s*sites?\b"),
    DatasetType.APPENDIX_A: re.compile(r"\bappendix\s*a\b"),
}


@dataclass(frozen=True)
class Classification:
    """Filename metadata with unresolved fields left empty."""

    fiscal_year: int | None
    quarter: int | None
    release_type: ReleaseType | None
    dataset_type: DatasetType | None
    reasons: tuple[str, ...]

    @property
    def release(self) -> Release | None:
        """Return the complete release key when all required fields resolved."""
        if self.reasons or self.fiscal_year is None or self.dataset_type is None or self.release_type is None:
            return None
        return Release(self.fiscal_year, self.dataset_type, self.quarter)

    @property
    def period(self) -> str:
        """Return annual, a quarter label, or unknown for grouping."""
        if self.release_type is None:
            return "unknown"
        return self.release_type if self.quarter is None else f"Q{self.quarter}"


type Issue = dict[str, object]
type CountComparison = dict[str, dict[str, int]]


class InventorySummary(TypedDict):
    """JSON report schema."""

    inventory_executed_at_utc: str
    status: str
    actual_file_count: int
    expected_file_count: int
    files_with_checksum: int
    total_size_bytes: int
    total_size_gib: float
    counts_by_dataset_type: CountComparison
    counts_by_fiscal_year: CountComparison
    counts_by_quarter: CountComparison
    release_distribution: list[Issue]
    duplicate_checksum_groups: list[Issue]
    missing_releases: list[Issue]
    unexpected_releases: list[Issue]
    unexpected_files: list[Issue]
    unknown_classifications: list[Issue]
    fiscal_year_discrepancies: list[Issue]
    quarter_discrepancies: list[Issue]
    errors: list[Issue]
    excluded_excel_lock_files: list[str]


@dataclass(frozen=True)
class Workbook:
    """File metadata and checksum captured during one inventory run."""

    original_filename: str
    relative_path: str
    classification: Classification
    extension: str
    size_bytes: int | None
    sha256: str | None
    file_modified_at_utc: str | None
    inventory_executed_at_utc: str

    def csv_row(self) -> dict[str, str | int | float | None]:
        """Flatten workbook metadata into the CSV schema."""
        return {
            "original_filename": self.original_filename,
            "relative_path": self.relative_path,
            "fiscal_year": self.classification.fiscal_year,
            "quarter": self.classification.quarter,
            "release_type": self.classification.release_type,
            "dataset_type": self.classification.dataset_type,
            "extension": self.extension,
            "size_bytes": self.size_bytes,
            "size_mib": round(self.size_bytes / MIB, 6) if self.size_bytes is not None else None,
            "sha256": self.sha256,
            "file_modified_at_utc": self.file_modified_at_utc,
            "inventory_executed_at_utc": self.inventory_executed_at_utc,
        }


CSV_COLUMNS = (
    "original_filename", "relative_path", "fiscal_year", "quarter", "release_type",
    "dataset_type", "extension", "size_bytes", "size_mib", "sha256",
    "file_modified_at_utc", "inventory_executed_at_utc",
)


def utc_timestamp(value: datetime) -> str:
    """Format a timestamp as ISO 8601 UTC."""
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def log_event(level: int, event: str, **context: object) -> None:
    """Emit a structured JSON event to the configured logging stream."""
    LOGGER.log(level, "%s", json.dumps({
        "timestamp_utc": utc_timestamp(datetime.now(UTC)),
        "level": logging.getLevelName(level),
        "event": event,
        **context,
    }))


def normalize_label(label: str) -> str:
    """Normalize filename separators without modifying the source name."""
    return re.sub(r"[\s_.-]+", " ", label.casefold()).strip()


def parse_fiscal_year(token: str) -> int | None:
    """Expand two-digit fiscal years in the project's 20xx naming convention."""
    if not token.isdecimal():
        return None
    if len(token) == 2:
        return 2000 + int(token)
    return int(token) if len(token) == 4 and int(token) >= 1000 else None


def parse_quarter(token: str) -> int | None:
    """Resolve Q1–Q4 and reject invalid numeric quarter labels."""
    return int(token) if token in {"1", "2", "3", "4"} else None


def classify_filename(filename: str) -> Classification:
    """Use filename evidence and narrowly scoped OFLC naming conventions."""
    label = normalize_label(Path(filename).stem)
    years = {parse_fiscal_year(token) for token in YEAR_TOKEN.findall(label)}
    quarter_values = {parse_quarter(token) for token in QUARTER_TOKEN.findall(label)}
    fiscal_year = next(iter(years)) if len(years) == 1 else None
    quarter = next(iter(quarter_values)) if len(quarter_values) == 1 else None
    annual_marker = bool(ANNUAL_TOKEN.search(label))
    reasons = []
    if fiscal_year is None:
        reasons.append("missing, invalid, or conflicting fiscal year tokens")

    datasets = [dataset for dataset, marker in DATASET_MARKERS.items() if marker.search(label)]
    dataset_type = datasets[0] if PROGRAM_PREFIX.match(label) and len(datasets) == 1 else None
    if not datasets and (
        re.fullmatch(r"h\s*1b fy ?(?:17|18|19|2017|2018|2019)", label)
        or re.fullmatch(r"lca fy ?(?:20|2020) q ?[1-4]", label)
    ):
        dataset_type = DatasetType.DISCLOSURE
    if dataset_type is None:
        reasons.append("missing, unsupported, or conflicting LCA dataset markers")

    release_type = None
    if quarter_values:
        if quarter is None or annual_marker:
            reasons.append("invalid or conflicting quarter or annual tokens")
            quarter = None
        else:
            release_type = ReleaseType.QUARTERLY
    elif annual_marker or (
        fiscal_year is not None and dataset_type is not None
        and Release(fiscal_year, dataset_type) in UNMARKED_ANNUAL_RELEASES
    ):
        release_type = ReleaseType.ANNUAL
    else:
        reasons.append("release period could not be determined")

    return Classification(fiscal_year, quarter, release_type, dataset_type, tuple(reasons))


def check_directory_labels(path: Path, classification: Classification) -> tuple[Issue | None, Issue | None]:
    """Compare all explicit folder year and quarter labels with filename metadata."""
    folders = [normalize_label(part) for part in path.parent.parts]
    year_tokens = sorted({token for label in folders for token in YEAR_TOKEN.findall(label)})
    quarter_tokens = sorted({token for label in folders for token in QUARTER_TOKEN.findall(label)})
    year_issue = quarter_issue = None
    if year_tokens and (
        classification.fiscal_year is None
        or any(parse_fiscal_year(token) != classification.fiscal_year for token in year_tokens)
    ):
        year_issue = {
            "relative_path": path.as_posix(),
            "filename_fiscal_year": classification.fiscal_year,
            "directory_fiscal_year_labels": [f"FY{token}" for token in year_tokens],
        }
    if quarter_tokens and (
        classification.quarter is None
        or any(parse_quarter(token) != classification.quarter for token in quarter_tokens)
    ):
        quarter_issue = {
            "relative_path": path.as_posix(),
            "filename_quarter": classification.quarter,
            "filename_release_type": classification.release_type,
            "directory_quarter_labels": [f"Q{token}" for token in quarter_tokens],
        }
    return year_issue, quarter_issue


def sha256_file(path: Path) -> str:
    """Hash a workbook using a fixed-size read buffer."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def compare_counts(actual: Iterable[str], expected: Iterable[str]) -> CountComparison:
    """Compare count distributions including unexpected and missing labels."""
    actual_counts, expected_counts = Counter(actual), Counter(expected)
    return {
        key: {"actual": actual_counts[key], "expected": expected_counts[key]}
        for key in sorted(actual_counts.keys() | expected_counts.keys())
    }


def release_distribution(workbooks: Sequence[Workbook], expected: frozenset[Release]) -> list[Issue]:
    """Compare each release key to its expected workbook count."""
    paths_by_release: dict[Release, list[str]] = defaultdict(list)
    for workbook in workbooks:
        if (release := workbook.classification.release) is not None:
            paths_by_release[release].append(workbook.relative_path)
    return [
        {
            "fiscal_year": release.fiscal_year,
            "quarter": release.quarter,
            "release_type": release.release_type,
            "dataset_type": release.dataset_type,
            "expected": int(release in expected),
            "actual": len(paths_by_release[release]),
            "relative_paths": paths_by_release[release],
        }
        for release in sorted(
            expected | paths_by_release.keys(),
            key=lambda item: (item.fiscal_year, item.quarter or 0, item.dataset_type),
        )
    ]


def inventory_sources(
    raw_root: Path, expected: frozenset[Release] = EXPECTED_RELEASES,
) -> tuple[list[Workbook], InventorySummary]:
    """Read source metadata and reconcile the directory against a release baseline."""
    executed_at = utc_timestamp(datetime.now(UTC))
    raw_root = raw_root.resolve(strict=True)
    if not raw_root.is_dir():
        raise NotADirectoryError(f"Source root is not a directory: {raw_root}")

    paths: list[Path] = []
    errors: list[Issue] = []
    unexpected_files: list[Issue] = []
    unknown_classifications: list[Issue] = []
    fiscal_year_discrepancies: list[Issue] = []
    quarter_discrepancies: list[Issue] = []
    excluded_locks: list[str] = []

    def record_error(stage: str, path: Path, exc: Exception) -> None:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        issue = {"stage": stage, "relative_path": path.relative_to(raw_root).as_posix(), "detail": detail}
        errors.append(issue)
        log_event(logging.ERROR, "source_read_failed", **issue)

    def record_scan_error(exc: OSError) -> None:
        record_error("scan", Path(exc.filename) if exc.filename else raw_root, exc)

    for directory, subdirs, filenames in raw_root.walk(on_error=record_scan_error):
        for name in sorted(subdirs):
            path = directory / name
            if path.is_junction():
                subdirs.remove(name)
                unexpected_files.append({"relative_path": path.relative_to(raw_root).as_posix(), "reason": "directory junction"})
        paths.extend(directory / filename for filename in filenames)

    workbooks = []
    paths_by_checksum: dict[str, list[str]] = defaultdict(list)
    for path in sorted(paths, key=lambda item: item.as_posix()):
        relative_path = path.relative_to(raw_root)
        relative_name = relative_path.as_posix()
        extension = path.suffix.lower()
        if extension in EXCEL_EXTENSIONS and path.name.startswith("~$"):
            excluded_locks.append(relative_name)
            continue
        if extension not in EXCEL_EXTENSIONS:
            unexpected_files.append({"relative_path": relative_name, "reason": "non-Excel file"})
            continue

        metadata = None
        try:
            metadata = path.lstat()
        except OSError as exc:
            record_error("stat", path, exc)
        if metadata is not None and not stat.S_ISREG(metadata.st_mode):
            unexpected_files.append({"relative_path": relative_name, "reason": "not a regular workbook file"})
            continue
        if extension != ".xlsx":
            unexpected_files.append({"relative_path": relative_name, "reason": "unexpected Excel extension"})

        classification = classify_filename(path.name)
        if classification.reasons:
            unknown_classifications.append({"relative_path": relative_name, "reasons": classification.reasons})
        year_issue, quarter_issue = check_directory_labels(relative_path, classification)
        if year_issue is not None:
            fiscal_year_discrepancies.append(year_issue)
        if quarter_issue is not None:
            quarter_discrepancies.append(quarter_issue)

        checksum = None
        size_bytes = None
        modified_at = None
        if metadata is not None:
            size_bytes = metadata.st_size
            try:
                modified_at = utc_timestamp(datetime.fromtimestamp(metadata.st_mtime, UTC))
            except (OSError, OverflowError, ValueError) as exc:
                record_error("modification_timestamp", path, exc)
            try:
                digest = sha256_file(path)
                current = path.lstat()
                if (
                    not stat.S_ISREG(current.st_mode)
                    or not os.path.samestat(current, metadata)
                    or current.st_size != size_bytes
                    or current.st_mtime_ns != metadata.st_mtime_ns
                ):
                    raise OSError("Workbook changed during inventory")
                checksum = digest
                paths_by_checksum[digest].append(relative_name)
            except OSError as exc:
                record_error("checksum", path, exc)

        workbooks.append(Workbook(
            path.name, relative_name, classification, extension, size_bytes, checksum, modified_at, executed_at,
        ))

    distribution = release_distribution(workbooks, expected)
    missing = [item for item in distribution if item["actual"] == 0]
    unexpected = [item for item in distribution if item["actual"] != 0 and item["actual"] != item["expected"]]
    duplicates = [
        {"sha256": checksum, "relative_paths": paths}
        for checksum, paths in sorted(paths_by_checksum.items())
        if len(paths) > 1
    ]
    size = sum(workbook.size_bytes or 0 for workbook in workbooks)
    status = "complete"
    if errors:
        status = "incomplete"
    elif any((missing, unexpected, duplicates, unexpected_files, unknown_classifications,
              fiscal_year_discrepancies, quarter_discrepancies)):
        status = "validation_failed"

    return workbooks, {
        "inventory_executed_at_utc": executed_at,
        "status": status,
        "actual_file_count": len(workbooks),
        "expected_file_count": len(expected),
        "files_with_checksum": sum(workbook.sha256 is not None for workbook in workbooks),
        "total_size_bytes": size,
        "total_size_gib": round(size / GIB, 6),
        "counts_by_dataset_type": compare_counts(
            (workbook.classification.dataset_type or "unknown" for workbook in workbooks),
            (release.dataset_type for release in expected),
        ),
        "counts_by_fiscal_year": compare_counts(
            (str(workbook.classification.fiscal_year or "unknown") for workbook in workbooks),
            (str(release.fiscal_year) for release in expected),
        ),
        "counts_by_quarter": compare_counts(
            (workbook.classification.period for workbook in workbooks),
            (release.period for release in expected),
        ),
        "release_distribution": distribution,
        "duplicate_checksum_groups": duplicates,
        "missing_releases": missing,
        "unexpected_releases": unexpected,
        "unexpected_files": unexpected_files,
        "unknown_classifications": unknown_classifications,
        "fiscal_year_discrepancies": fiscal_year_discrepancies,
        "quarter_discrepancies": quarter_discrepancies,
        "errors": errors,
        "excluded_excel_lock_files": excluded_locks,
    }


def write_reports(output_dir: Path, workbooks: Sequence[Workbook], summary: InventorySummary) -> None:
    """Stage both reports before replacing either destination file."""
    output_dir.mkdir(parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=output_dir, delete=False) as handle:
            csv_path = Path(handle.name)
            cleanup.callback(csv_path.unlink, missing_ok=True)
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(workbook.csv_row() for workbook in workbooks)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output_dir, delete=False) as handle:
            json_path = Path(handle.name)
            cleanup.callback(json_path.unlink, missing_ok=True)
            json.dump({**summary, "inventory_csv_sha256": sha256_file(csv_path)}, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        csv_path.replace(output_dir / CSV_NAME)
        json_path.replace(output_dir / SUMMARY_NAME)


def print_summary(summary: InventorySummary, output_dir: Path) -> None:
    """Print human-readable count comparisons and exception details."""
    print(f"Source inventory {summary['status'].replace('_', ' ')}")
    print(f"Workbooks: {summary['actual_file_count']} actual / {summary['expected_file_count']} expected")
    print(f"Size: {summary['total_size_gib']:.3f} GiB ({summary['total_size_bytes']:,} bytes)")
    print(f"SHA-256 checksums: {summary['files_with_checksum']}")
    print("Distribution (actual/expected)")
    for label, counts in (
        ("Dataset type", summary["counts_by_dataset_type"]),
        ("Fiscal year", summary["counts_by_fiscal_year"]),
        ("Release period", summary["counts_by_quarter"]),
    ):
        items = ", ".join(f"{key} {count['actual']}/{count['expected']}" for key, count in counts.items())
        print(f"  {label}: {items}")
    for label, issues in (
        ("Duplicate checksum groups", summary["duplicate_checksum_groups"]),
        ("Missing releases", summary["missing_releases"]),
        ("Unexpected releases", summary["unexpected_releases"]),
        ("Unexpected files", summary["unexpected_files"]),
        ("Unknown classifications", summary["unknown_classifications"]),
        ("Fiscal year discrepancies", summary["fiscal_year_discrepancies"]),
        ("Quarter discrepancies", summary["quarter_discrepancies"]),
        ("Read errors", summary["errors"]),
    ):
        print(f"{label}: {len(issues)}")
        for issue in issues:
            print(f"  {json.dumps(issue)}")
    print(f"Excluded Excel lock files: {len(summary['excluded_excel_lock_files'])}")
    print(f"Reports: {output_dir / CSV_NAME} and {output_dir / SUMMARY_NAME}")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the inventory from the repository root and return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=RAW_ROOT, help="source root (default: data/raw)")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR, help="report directory (default: data/staging)")
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(message)s", level=logging.INFO)
    log_event(logging.INFO, "inventory_started", raw_root=str(args.raw_root))
    try:
        output_dir = args.output_dir.resolve()
        if any(output_dir.is_relative_to(root.resolve()) for root in (RAW_ROOT, args.raw_root)):
            raise ValueError("The report directory must be outside the source roots")
        workbooks, summary = inventory_sources(args.raw_root)
        write_reports(output_dir, workbooks, summary)
    except (OSError, RuntimeError, ValueError) as exc:
        log_event(logging.ERROR, "inventory_failed", detail=str(exc))
        return ExitCode.EXECUTION_ERROR

    print_summary(summary, args.output_dir)
    log_event(logging.INFO, "inventory_finished", status=summary["status"], actual_file_count=len(workbooks))
    if summary["status"] == "incomplete":
        return ExitCode.EXECUTION_ERROR
    return ExitCode.OK if summary["status"] == "complete" else ExitCode.VALIDATION_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
