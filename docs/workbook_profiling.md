# Phase 2.2 workbook metadata profiling

## Execution

Run from the repository root with the Python 3.13 virtual environment after generating the Phase 2.1 manifest.

```powershell
.\.venv\Scripts\python.exe -m data_engineering.common.workbook_profiler
.\.venv\Scripts\python.exe -m data_engineering.common.workbook_profiler --fiscal-year 2026 --dataset-type disclosure
.\.venv\Scripts\python.exe -m data_engineering.common.workbook_profiler --workbook FY2026/LCA_Disclosure_Data_FY2026_Q4.xlsx
.\.venv\Scripts\python.exe -m pytest -q tests
```

The default worker count is one. `--workers 4` runs at most four separate workbook processes. If the process pool cannot start or loses a worker, the CLI continues sequentially and reuses completed checkpoints. `--no-resume` requests a fresh profile. Use `--manifest`, `--raw-root`, `--reference-root`, and `--output-dir` to substitute local inputs or destinations. Filtered runs publish a separate report set under `workbook_profile_subsets/` in the output directory and share the workbook checkpoints. The process returns `0` when structural profiling has no read or parse errors, `1` when it publishes results with workbook or sheet errors, and `2` for invocation, manifest, or publication failures. Review the exceptions CSV for structural warnings and reference gaps after any completed run.

## Processing and lineage

The manifest drives iteration. Each selected file must resolve inside the raw root and match its Phase 2.1 SHA-256 before profiling or resuming. File identity, size, and modification time are checked around reads. The profiler preserves every Phase 2.1 CSV field and uses a SHA-256 of the relative path and source checksum as the workbook ID. Paths in the workbook inventory are relative to `data/raw` by default. Reference paths are relative to `data/reference` by default.

The XML reader resolves the package's root relationship, workbook relationships, worksheet order and visibility, and shared string table. It reads worksheet XML with Expat from ZIP entries in 1 MiB blocks and retains column sets, scalar counters, and a bounded window of 24 nonempty rows per worksheet. Shared strings are streamed once into a one-byte-per-entry nonblank map. A second pass resolves only strings referenced in the header window. The profiler handles sparse positions, raw XML text, inline rich text, and shared text without loading cell values for an entire sheet. The implementation uses the standard library. The tests use the existing `pytest` and `openpyxl` packages to construct fixtures and exercise Windows temporary directory handling.

The profiler accounts for every declared tab in the worksheet inventory. Additional tabs, hidden tabs, unsupported sheet types, and explicit tab labels that conflict with the manifest produce exceptions. Filename-derived release keys stay linked to the source manifest. Formatted cells, styled rows, or a declared dimension can extend well beyond the actual values. No business type is inferred from formatting or cell content.

## Counting and headers

| Metric | Definition |
| --- | --- |
| Declared dimension | The worksheet's original XML `dimension/@ref`, with its parsed last row and column when valid. |
| Observed dimension | Inclusive bounding box of nonempty cells across the worksheet. Empty sheets have no observed range. |
| Nonempty cell | A number, boolean, error, formula, or text with at least one non-whitespace character. Zero and `FALSE` count. A formula counts even when it lacks a cached result. Shared and inline text use the same blank rule. |
| Physical rows | Serialized `<row>` elements, including formatting-only and explicitly blank rows. |
| Nonempty rows | Physical rows containing at least one nonempty cell, including any header and preamble. |
| Nonempty data rows | Nonempty rows strictly after the resolved header corresponding to raw release observations. Empty sheets contribute zero. Nonempty sheets without a resolved header have a null data row count and are flagged. |
| Blank physical rows | Physical rows minus nonempty rows. |
| Implicit blank rows | Final serialized row coordinate minus the physical row count, including leading gaps. |
| Blank rows | Blank physical rows plus implicit blank rows. Declared formatting beyond the final serialized row contributes no rows. |
| Actual column count | Rightmost populated column ordinal, with all positions from A through that ordinal retained. Wholly formatting-only trailing columns are excluded. `populated_column_count` counts only positions with at least one nonempty cell. |
| Distinct observed schemas | Unique SHA-256 signatures of the ordered list of normalized headers, including blank positions. Only resolved headers have a schema signature. |

The header search first looks for a uniquely occurring OFLC case identifier label such as `CASE_NUMBER` in the first 24 nonempty rows. A repeated candidate is ambiguous. For unfamiliar layouts, the profiler can tentatively pick the leading nonempty text row and reports the heuristic as a warning. It flags a competing wider text row and leaves the data row count unresolved. The profiler stores the header row number and original header text. Comparison names use NFKC normalization, case folding, and replacement of separators with underscores. Duplicate flags identify positions sharing an exact nonblank header. Collision flags identify positions whose distinct original names normalize to the same nonempty comparison name. A blank header can still correspond to an observed data column.

### Phase 2.2 row reconciliation

The worksheet inventory reconciles across all 45 sheets. Each has one nonempty header in row 1 and no preamble. FY2023 disclosure Q3 has 7 omitted row coordinates and FY2023 disclosure Q4 has 9. Every other sheet has zero omitted coordinates.

| Counting basis | Reconciliation |
| --- | --- |
| Serialized XML rows | 18,562,059 = 6,445,077 blank physical rows + 45 headers + 12,116,937 nonempty data rows |
| All blank row positions | 6,445,093 = 6,445,077 blank physical rows + 16 omitted row positions |
| Residual when subtracting all blank positions and data rows from physical rows | 29 = 45 headers − 16 omitted row positions |

The 29-row residual comes from subtracting a coordinate-based blank count from a serialized-row count while excluding headers from the data count. The JSON summary exposes `nonempty_rows`, `blank_physical_rows`, and `implicit_blank_rows` alongside `physical_rows`, `blank_rows`, and `nonempty_data_rows` so both counting bases can be reconciled directly. When any worksheet has unresolved header evidence, its physical and nonempty rows still contribute to the corresponding totals, while its data count remains unknown.

## Record layout evidence

The reference scan covers nested directories below `data/reference`. First-page text extraction with PDFPlumber in the available system Python verified the fiscal year and reporting period in the 24 local PDFs. The versioned release mapping uses the OFLC catalog links, the exact local filenames, and the printed reporting periods. The FY2020 and FY2021 annual-label disclosure layouts cover their full fiscal years and map to the corresponding Q4 releases. Q4 layouts from FY2022 forward map only to Q4. [OFLC release catalog](https://www.dol.gov/index.php/agencies/eta/foreign-labor/performance)

The local FY2017 PDF ends on December 31, 2016 even though the matching manifest release is annual. Its local availability is recorded separately from its conflicting mapping confidence. The official FY2021 Q2, FY2025 Q3, and FY2026 Q1–Q3 references have no local copy. The FY2026 Q2 PDF prints a reporting end date earlier than its start date, which is recorded as an exception. Earlier Q1–Q3 releases remain unverified where no release-specific reference could be established. The record layout inventory lists those rows, and the exceptions CSV is the missing-reference and mapping-review report. [FY2017 OFLC layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/H-1B_FY17_Record_Layout.pdf) [FY2021 Q2 OFLC layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Record_Layout_FY2021_Q2.pdf) [FY2025 Q3 OFLC layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Record_Layout_FY2025_Q3.pdf) [FY2026 Q2 OFLC layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Record_Layout_FY2026_Q2.pdf)

The 16 release-specific layouts with unverified applicability are FY2020 Q1–Q3, FY2021 Q1 and Q3, FY2022–FY2024 Q1–Q3, and FY2025 Q1–Q2. Together with the conflicting FY2017 annual mapping, these account for all 17 unresolved mappings. The five identified official layouts missing locally are tracked separately.

## Output contract

The first row of each CSV is the fixed field order defined in the listed code constant. Integers represent counts or one-based ordinals unless labeled otherwise. Booleans are `True` and `False`. Null values serialize to empty CSV fields. Timestamps use UTC and durations use seconds.

| Artifact in `data/staging/` | Schema | Grain and contents |
| --- | --- | --- |
| `workbook_inventory.csv` | `WORKBOOK_COLUMNS` | One row per selected manifest file with all manifest fields, workbook format, sheet counts, known data rows, elapsed time, process peak RSS, status and issue counts. |
| `worksheet_inventory.csv` | `WORKSHEET_COLUMNS` | One row per declared sheet with workbook ID, sheet ordinal, XML part, visibility, ranges, header evidence, row and column counts, schema signature, timing, status and issue counts. |
| `column_inventory.csv` | `COLUMN_COLUMNS` | One row per observed position, keyed by workbook ID, worksheet ordinal and column ordinal. Contains the original and normalized names and populated or header flags. Unknown flags are null if the header is unresolved. |
| `record_layout_inventory.csv` | `LAYOUT_COLUMNS` | One row per selected release key with document name and path, official URL or catalog evidence, availability, confidence and any exception. |
| `workbook_profile_exceptions.csv` | `EXCEPTION_COLUMNS` | One row per workbook, worksheet or record-layout issue with source keys, severity, classification and detail. |
| `workbook_profile_summary.json` | `make_summary` and publication metadata | Scope, statuses, row counts by year, dataset and release, largest worksheets, structural totals, reference status, timing, memory, and SHA-256 hashes for the CSV set. |

The staged outputs and checkpoint files are Git-ignored. A successfully read workbook is checkpointed using its source hash, manifest lineage, and profiler version. The profiler revalidates the source before using saved work. A read or parse failure is published with partial results and retried on the next run. Each checkpoint is replaced atomically. A matching set of published CSVs is identified by checksums in the JSON summary, which is published last. Rerun the command after an interrupted export to regenerate the set. Workbook timestamps and elapsed times describe the original scan, even when a later run reuses it. `recorded_scan_span_seconds` spans the earliest recorded workbook start to the last recorded workbook finish across the checkpoints used in the report. `run_duration_seconds` measures the current invocation, which may mostly verify and republish saved work.

Workbook statuses are `profiled`, `profiled_with_warnings`, `partial`, or `failed`. Unsupported or failed sheets keep their declared identity when the workbook part can be read. Counts aggregate only rows for which a data count was established. Peak RSS is the OS working-set high-water mark in bytes for the corresponding process. In a parallel run the summary reports the largest worker-process peak among the recorded results. This does not measure simultaneous total RSS across workers.

## Validation and limits

Synthetic tests cover manifest verification, workbook and sheet failure isolation, hidden and additional tabs, empty sheets, sparse or styled rows, stale dimensions, shared and inline strings, alternate worksheet part paths, unresolved headers, duplicate and normalized header comparisons, checksums, checkpoint restarts, missing references and filtered execution. The benchmark compares a read-only OpenPyXL scan with the XML profiler at a fixed row window on three source sizes. Complete per-workbook durations and working-set measurements are recorded separately by the profiler.

| Sample | Compressed size | Nonempty rows checked, including header | XML time / peak RSS | OpenPyXL time / peak RSS |
| --- | ---: | ---: | ---: | ---: |
| FY2022 Appendix A Q4 | 0.04 MiB | 538 | 0.05 s / 27.4 MiB | 2.88 s / 42.0 MiB |
| FY2020 disclosure Q1 | 74.09 MiB | 10,000 | 13.02 s / 32.9 MiB | 13.35 s / 89.5 MiB |
| FY2019 disclosure annual | 270.09 MiB | 10,000 | 31.00 s / 34.2 MiB | 44.49 s / 240.9 MiB |

Each measurement was taken in a fresh process while the full source run was active. Times reflect machine load and engine setup. Both readers produced identical counts within the benchmark window. Two complete medium disclosure jobs also ran concurrently in 58.07 seconds of wall time and completed in 51.17 and 56.84 seconds individually with concurrent load. The default remains sequential. The full run used a four-worker queue and an overlapping two-worker Worksites subset that shared its checkpoints.

Expat was selected because counting serialized row elements and skipped coordinates directly preserves the distinction between physical rows and sparse positions. The OpenPyXL 3.1.5 read-only row iterator can synthesize rows at omitted coordinates and initializes a shared-string list. The XML profiler keeps one-byte presence flags and retrieves only header-preview strings. Across the three samples it matched the nonempty row counts and used less memory, with 34.2 MiB peak RSS versus 240.9 MiB on the largest sample. The timings describe the fixed benchmark window under concurrent load. The separate full corpus run supplies whole-workbook timing and memory measurements.

The FY2019 disclosure workbook illustrates why the declared range is retained separately. It declared `A1:IZ1048548` and the populated range was `A1:IZ664617`. The serialized sheet contained 383,931 blank rows and 664,616 nonempty data rows after the header.

The full scan completed in **20 minutes 4.49 seconds**. The highest recorded peak RSS across profiling processes was **36.7 MiB**. All 45 workbooks and 45 worksheets were profiled with zero read or parse failures. The reports contain **3,260 column positions**, **9 distinct observed schemas**, and **12,116,937 raw release observations** across 6,329,404 disclosure, 5,783,343 Worksites, and 4,190 Appendix A rows. There were 18,562,059 physical XML rows and 6,445,093 blank rows. Column widths ranged from 5 to 260 positions. All workbook tabs were single, visible data worksheets, with zero blank headers, duplicate headers, or normalized collisions.

The exception report records 12 declared range differences and 6 conflicts between worksheet names and manifest labels. Three FY2020 disclosure worksheets are labeled FY2021, and the FY2022 disclosure worksheets for Q1–Q3 are all labeled Q4. The 24 baseline reference files are present locally. There are 23 supported local mappings, 5 identified official layouts missing locally, and 17 unresolved release mappings, including the FY2017 period conflict.

All **41 tests** passed, including 32 Phase 2.1 tests and 9 workbook profiling tests. An independent source pass verified all 45 SHA-256 hashes and counted serialized rows directly from each worksheet ZIP entry. A filtered FY2019 rerun verified checksum-based restart, and the final reports were republished from all 45 verified checkpoints after adding reference evidence. The generated artifacts are covered by the existing Git ignore rules.

Structural counts span cumulative and possibly revised releases. They describe raw release observations. Establish reporting periods, layout alignment, candidate keys and overlap before deriving unique Labor Condition Application counts. The profiler does not inspect row business types or establish equivalence between downloaded files and the official catalog's current workbook bytes.
