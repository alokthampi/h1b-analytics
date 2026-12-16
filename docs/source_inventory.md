# Phase 2.1 source file inventory

## Scope and release evidence

This inventory covers the project's 45 original DOL Office of Foreign Labor Certification (OFLC) Labor Condition Application (LCA) workbooks under `data/raw/`. It reconciles the local filenames with the LCA entries in the current disclosure and historical release tables. The scope includes FY2017–FY2019 annual disclosure, FY2020–FY2026 Q1–Q4 disclosure, and one Worksites and one Appendix A release per year from FY2020 through FY2026. Any additional supplemental releases that OFLC has published outside this selection are outside the 45-file baseline. [OFLC release catalog](https://www.dol.gov/index.php/agencies/eta/foreign-labor/performance)

| Fiscal year | Disclosure releases | Worksites releases | Appendix A releases | Expected | Actual |
| --- | --- | --- | --- | ---: | ---: |
| FY2017 | Annual | | | 1 | 1 |
| FY2018 | Annual | | | 1 | 1 |
| FY2019 | Annual | | | 1 | 1 |
| FY2020 | Q1–Q4 | Annual | Annual | 6 | 6 |
| FY2021 | Q1–Q4 | Annual | Annual | 6 | 6 |
| FY2022 | Q1–Q4 | Q4 | Q4 | 6 | 6 |
| FY2023 | Q1–Q4 | Q4 | Q4 | 6 | 6 |
| FY2024 | Q1–Q4 | Q4 | Q4 | 6 | 6 |
| FY2025 | Q1–Q4 | Q4 | Q4 | 6 | 6 |
| FY2026 | Q1–Q4 | Q4 | Q4 | 6 | 6 |
| **Total** | **31 files** | **7 files** | **7 files** | **45** | **45** |

- The older local disclosure names include `FY17`, `FY2018_EOY`, and `FY2019`. The OFLC catalog places one release in each of those years. The FY2020 and FY2021 supplemental releases also have no quarter label in the catalog or local filenames. Those seven release keys form the allowlist for annual filenames without an annual marker. [OFLC release catalog](https://www.dol.gov/index.php/agencies/eta/foreign-labor/performance)
- Local names include `LCA_FY2020_AppendixA.xlsx` and `LCA_Appendix_A_FY2021.xlsx`. The OFLC catalog uses shorter disclosure labels for FY2020 and uses `Dislclosure` in its FY2026 disclosure labels. The parser supports these variants, preserves original filenames and reports conflicting tokens. [OFLC release catalog](https://www.dol.gov/index.php/agencies/eta/foreign-labor/performance)
- `annual` has an empty quarter field. Files explicitly labeled `Q4` have `quarter = 4` and `release_type = quarterly`. These are release labels. Establish actual workbook reporting periods, cumulative coverage and revisions during content profiling. OFLC documents the scope of its releases on the performance page. [OFLC disclosure data](https://www.dol.gov/index.php/agencies/eta/foreign-labor/performance)

## Reproduce

Run from the repository root using the existing Python 3.13 virtual environment.

```powershell
.\.venv\Scripts\python.exe -m data_engineering.common.source_inventory
.\.venv\Scripts\python.exe -m pytest -q tests
```

The inventory uses the Python standard library. The optional `--raw-root` and `--output-dir` arguments accept filesystem paths. Report destinations must be outside the source tree. The scanner recursively enumerates files, excludes Excel lock files prefixed with `~$`, and avoids following directory links. It flags non-Excel files, nonregular workbook paths, and workbook extensions outside the official `.xlsx` baseline. It compares explicit `FY` and `Q` folder labels with filename metadata. Filename metadata drives the release count, and folder discrepancies are reported separately.

The CLI prints a reconciliation summary to stdout and writes JSON log events to stderr. Exit code `0` means the inventory reconciled, `1` means validation exceptions were found, and `2` means an input, scan, read, export, or invocation error prevented a complete run. With per-file I/O errors the reports contain partial results and the summary status is `incomplete`. A file whose metadata changes while being hashed is reported as an error with an empty checksum so a rerun can capture a stable version.

## Reports and validation

- `data/staging/source_inventory.csv` contains one row per discovered workbook with original filename, path relative to the raw root, filename-derived fiscal year, quarter, release type and dataset type, normalized extension, exact bytes, MiB, SHA-256, modification time and inventory run time. Both timestamps use UTC. SHA-256 uses 1 MiB reads.
- `data/staging/source_inventory_summary.json` includes file and byte totals, actual and expected distributions, a row for each `(fiscal year, quarter, release type, dataset type)` combination, and details on missing or unexpected releases, placement discrepancies, unknown classifications, errors and duplicate content. Extra copies of an expected release count as an unexpected release even when their bytes differ. Duplicate checksum groups list every matching path for review.
- Each run stages both reports before replacing the local outputs and publishes the JSON last. The run timestamp and `inventory_csv_sha256` in the JSON allow consumers to identify a matching CSV, including an empty inventory. After an interrupted export, rerun the inventory to refresh the pair.

The local run reconciled **45 of 45 workbooks**, totaling **3,956,628,210 bytes (3.685 GiB)**. Counts by release label were 7 annual, 7 Q1, 7 Q2, 7 Q3, and 17 Q4. The run produced 45 distinct SHA-256 checksums with zero duplicate groups, missing or unexpected releases, unexpected files, unknown classifications, year or quarter discrepancies, or read errors. All 32 tests passed. A separate validation pass recomputed all workbook hashes and verified both generated reports and Git ignore coverage.

This run verifies release keys against the OFLC catalog and records hashes of the local bytes. Byte-for-byte equivalence with OFLC downloads remains unverified. Workbook sheets, headers, row counts, revisions and join keys are pending content profiling. When interpreting those results, treat LCA records as Department of Labor labor condition applications. USCIS petition decisions are outside this data source.
