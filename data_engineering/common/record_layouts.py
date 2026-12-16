"""Match local OFLC record-layout documents to evidenced workbook releases."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .source_inventory import DatasetType, EXPECTED_RELEASES, Release

OFLC_CATALOG = "https://www.dol.gov/index.php/agencies/eta/foreign-labor/performance"
PDF_BASE = "https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/"


@dataclass(frozen=True)
class CatalogLayout:
    """Local filename and official link backed by the OFLC catalog."""

    filename: str
    url: str
    source: str
    issue: str = ""


def baseline_layout(release: Release) -> CatalogLayout:
    """Encode the documented filename variants in the 24-document baseline."""
    year, dataset = release.fiscal_year, release.dataset_type
    if year < 2020:
        stem = f"H-1B_FY{year % 100}_Record_Layout"
    elif dataset == DatasetType.DISCLOSURE and year == 2020:
        stem = "LCA_Record_Layout_FY20"
    else:
        family = {
            DatasetType.DISCLOSURE: "LCA",
            DatasetType.APPENDIX_A: "LCA_Appendix_A",
            DatasetType.WORKSITES: "LCA_Worksite" if year <= 2023 else "LCA_Worksites",
        }[dataset]
        stem = f"{family}_Record_Layout_FY{year}" + ("_Q4" if year >= 2022 else "")
    filename = stem + ".pdf"
    official_path = ("FY26Q4/" if year == 2026 else "") + filename
    full_year_disclosure = year in (2020, 2021) and dataset == DatasetType.DISCLOSURE
    detail = "OFLC catalog and official PDF reporting period ending September 30" if full_year_disclosure else "OFLC catalog matching family and release label"
    issue = ""
    if year == 2017:
        issue = "Catalog-linked PDF reports Q1 ending December 31, 2016; applicability to the annual workbook is unresolved"
    return CatalogLayout(filename, PDF_BASE + official_path, detail, issue)


BASELINE_LAYOUTS = {
    release: baseline_layout(release) for release in EXPECTED_RELEASES if release.quarter in (None, 4)
}
QUARTER_LAYOUTS = {
    Release(2021, DatasetType.DISCLOSURE, 2): CatalogLayout(
        "LCA_Record_Layout_FY2021_Q2.pdf", PDF_BASE + "LCA_Record_Layout_FY2021_Q2.pdf",
        "Official OFLC disclosure PDF covers October 1, 2020 through March 31, 2021",
    ),
    Release(2025, DatasetType.DISCLOSURE, 3): CatalogLayout(
        "LCA_Record_Layout_FY2025_Q3.pdf", PDF_BASE + "LCA_Record_Layout_FY2025_Q3.pdf",
        "Official OFLC disclosure PDF covers October 1, 2024 through June 30, 2025",
    ),
    Release(2026, DatasetType.DISCLOSURE, 1): CatalogLayout(
        "LCA_Record_Layout_FY2026_Q1.pdf", PDF_BASE + "LCA_Record_Layout_FY2026_Q1.pdf",
        "Official OFLC Q1 disclosure record layout",
    ),
    Release(2026, DatasetType.DISCLOSURE, 2): CatalogLayout(
        "LCA_Record_Layout_FY2026_Q2.pdf", PDF_BASE + "LCA_Record_Layout_FY2026_Q2.pdf",
        "Official OFLC Q2 disclosure record layout", "Official Q2 PDF prints an ending year of 2025 before its starting date",
    ),
    Release(2026, DatasetType.DISCLOSURE, 3): CatalogLayout(
        "LCA_Record_Layout_FY2026_Q3.pdf", OFLC_CATALOG,
        "Q3 release version of the OFLC catalog lists the quarterly record layout",
    ),
}

LAYOUT_COLUMNS = (
    "dataset_type", "fiscal_year", "quarter", "release_type", "reference_filename", "reference_path",
    "official_source_url", "reference_availability", "mapping_confidence", "mapping_evidence", "mapping_exception",
)


def record_layout_inventory(reference_root: Path, releases: Iterable[Release]) -> list[dict[str, object]]:
    """Return one row per requested release, including missing or unconfirmed mappings."""
    root = reference_root.resolve()
    local_files: dict[str, list[Path]] = defaultdict(list)
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() == ".pdf" and path.is_file() and path.resolve().is_relative_to(root):
                local_files[path.name.casefold()].append(path)

    rows = []
    for release in sorted(set(releases), key=lambda item: (item.fiscal_year, item.quarter or 0, item.dataset_type)):
        layout = BASELINE_LAYOUTS.get(release) or QUARTER_LAYOUTS.get(release)
        matches = local_files.get(layout.filename.casefold(), []) if layout else []
        reference_path = ""
        exception = ""
        if len(matches) == 1:
            reference_path = matches[0].relative_to(root).as_posix()
            availability = "available_local"
        elif len(matches) > 1:
            availability = "ambiguous_local"
            exception = "Multiple local files match the official document name"
        elif layout is not None:
            availability = "missing_local"
            exception = "Official layout identified; local copy missing"
        else:
            availability = "unverified"
            exception = "No release-specific layout verified; year-end layout applicability is unresolved"
        if layout and layout.issue:
            exception = ". ".join(filter(None, (exception, layout.issue)))
        confidence = "high" if layout else "unverified"
        if release.fiscal_year == 2017 and layout:
            confidence = "conflicting"
        rows.append(dict(zip(LAYOUT_COLUMNS, (
            release.dataset_type, release.fiscal_year, release.quarter, release.release_type,
            layout.filename if layout else "", reference_path, layout.url if layout else "",
            availability, confidence, layout.source if layout else "", exception,
        ), strict=True)))
    return rows
