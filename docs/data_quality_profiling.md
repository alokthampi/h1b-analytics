# Phase 2.4 row-level quality profiling

The profiling unit is one nonempty source observation in a specific release and worksheet. The same labor condition application may appear across releases or in multiple source families. The Phase 2.2 baseline is 12,116,937 observations in 45 workbooks and worksheets. Phase 2.3 supplies nine normalized schemas and 3,260 observed column positions.

## Run locally

Use the project Python 3.13 environment from the repository root. The CLI validates the upstream inventories and registry reports in `data/staging/`. Checkpoints and reports are generated under the ignored `data/exports/profiling/` directory.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-profiling.txt
.\.venv\Scripts\python.exe -m data_engineering.common.row_quality --pilot --workers 4 --sql-memory-mib 768 --shared-cache-mib 96
.\.venv\Scripts\python.exe -m data_engineering.common.row_quality --workers 4 --sql-memory-mib 768 --shared-cache-mib 96
.\.venv\Scripts\python.exe -m data_engineering.common.row_quality --existing-only --workers 4 --sql-memory-mib 768 --shared-cache-mib 96
.\.venv\Scripts\python.exe -m data_engineering.common.quality_review
.\.venv\Scripts\python.exe -m pytest -q tests
```

Use the same resource settings and output root for compatible checkpoint reuse. The worker count can change independently. `--existing-only` verifies source and checkpoint hashes and generates a fresh report snapshot from saved results without reading worksheet XML. The latest successfully published snapshot is identified by `pilot-latest.json` or `full-latest.json`. Validate the summary hash against that pointer, the report hashes against the summary, and the evidence shards against the evidence manifest.

Run the review command against the same output root to publish the final interpretation of rule and numeric eligibility results as `full-reviewed-latest.json`. It verifies the base report checksums and uses exact saved aggregates. It accepts the documented status spellings and observed binary response formats, recovers whole-column presence from the cell categories, and reports unsupported formula and date-styled values alongside invalid scalar values. Regular numeric statistics describe the accepted scalar subset. For the measured run, pass `--output data/exports/profiling/row_quality_verified` to both commands. See the [measured findings](data_quality_findings.md).

## Column metrics

Completeness categories are mutually exclusive. An omitted cell coordinate is missing. A serialized cell with no value is explicitly blank. An empty resolved string is an empty string. A nonempty string consisting solely of whitespace is whitespace-only. Other observed payloads, including formulas and errors, are nonblank. Structural absence is represented separately for labels that occur elsewhere in the same source family. An absent field has zero applicable observations and no completeness denominator.

Distinct counts use resolved tagged values with a common text tag across text storage mechanisms. String lengths and whitespace indicators use nonblank text and count Unicode code points. Case variants compare raw text with its lowercase equivalent. The type profile preserves the distinction among shared, inline, and other strings, numerics and date-styled numerics, Boolean, error, formula, and missing categories. Formulas are profiled as serialized expressions with their cached payload. Logical compatibility interpretations are tied to observed labels, and the report carries the release-specific layout match status and page. Layout gaps and unsupported types limit conclusions about historical semantics.

The `storage_type` tags are `s` for shared string, `i` for inline string, `t` for a plain OOXML string cell, `n` for numeric, `x` for date-formatted numeric, `d` for ISO date, `b` for Boolean, `e` for spreadsheet error and `f` for formula. `missing` represents an omitted position. The category column also distinguishes an explicitly blank cell's associated storage type. Compatibility for formulas uses the formula category and does not evaluate cached calculations.

`unexpected_format_count` in the column report is populated for the numeric and date parsers. Field-specific lexical and categorical checks are in the rule results. Unsupported logical types, format checks without an evidenced rule, undefined ratios and unperformed outlier checks are null. Frequent values are exact counts. Case status and visa class use complete observed scalar distributions. Selected other categorical fields use the top 20 by default, with a lexical tie-breaker. Free-text, contact fields and identifiers are excluded from value-frequency tables.

## Numeric, date and key methods

Numerics use finite double values, population standard deviation, and exact continuous Type 7 quantile ranks with linear interpolation for p01, p05, p25, p50, p75, p95 and p99. Floating-point representation applies to numeric results. Potential outliers use the outer Tukey fences, three interquartile ranges beyond p25 and p75. A field with no positive interquartile range has an unavailable outlier count. Wage measurements remain in source units.

Date parsing distinguishes ISO and U.S. date strings, ISO date cells, and styled and unstyled numeric serials in date fields. The workbook's 1900 or 1904 date system determines the serial epoch. The nonexistent 1900-system day 60 is invalid. Fractional serials use their date portion. The format report distinguishes a recognized but invalid date from unrecognized text and identifies source number format IDs for styled dates. The month report groups successful parses by calendar year and month. Reporting coverage compares Disclosure decision dates with the filename-derived release window and applicable OFLC period evidence. Worksites and Appendix A in scope lack decision-date columns, and their own layout periods are retained. [Excel date systems](https://support.microsoft.com/en-gb/excel/date-systems-in-excel)

Candidate keys are scoped by release and family. Single-case keys use exact resolved, nonblank values. Composite counts group full tuples, with required and optional parts documented per candidate. Duplicate key groups and excess rows are separate metrics. Row duplicates use the versioned canonical serialization. The digest locates candidate groups, and the engine verifies repeated digests against the full serialization before counting duplicates.

## Reports

| Artifact | Grain |
| --- | --- |
| `profiling_summary.json` | Reconciliation, scope, upstream inputs, and analytical checksums |
| `release_quality_summary.csv` | Release and worksheet |
| `column_quality_profile.csv`, `column_type_profile.csv` | Source column or absent family field, with storage type and completeness breakdown for observed columns |
| `numeric_statistics.csv`, `date_statistics.csv`, `date_format_profile.csv`, `date_month_profile.csv` | Applicable source field, format or calendar period |
| `categorical_value_profile.csv` | Exact source-value frequencies for selected fields |
| `key_uniqueness_profile.csv`, `key_multiplicity_profile.csv`, `duplicate_profile.csv` | Release-local keys, multiplicities, and serialized row duplicates |
| `data_quality_rule_registry.csv`, `data_quality_rule_results.csv`, `data_quality_exceptions.csv` | Versioned rules, release-specific evaluations, and carried or observed exceptions |
| `reporting_period_evidence.csv` | Release labels, documented period status, and observed decision dates |
| `profiling_performance.csv`, `run_performance.json` | Workbook and invocation runtime and resource metrics |
| `profiling_evidence_manifest.json` | Versioned Parquet shards and shared-label projections |

See [the architecture](profiling_architecture.md) for checkpoint and evidence design and [the rule definitions](data_quality_rules.md) for flags and eligibility.
