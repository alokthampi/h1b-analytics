# Phase 2.3 schema registry

The registry contains nine ordered normalized schemas across 45 OFLC releases. Its column report preserves all 3,260 workbook column observations. The source reports count 12,116,937 raw release observations. Distinct LCA applications require separate overlap and revision analysis.

## Reproduce

From the repository root, use a Python 3.13 interpreter that already has PDFPlumber. The local system interpreter has PDFPlumber 0.11.9. Unit tests use the existing project virtual environment.

```powershell
py -m data_engineering.common.schema_analyzer
.\.venv\Scripts\python.exe -m pytest -q tests
```

The analyzer defaults to the Phase 2.1/2.2 metadata in `data/staging/`, PDFs in `data/reference/`, and a dedicated ignored output directory at `data/staging/schema_analysis/`. Use `--staging`, `--reference-root`, and `--output-dir` to specify alternate locations. The run checks report hashes, joins manifest records and checkpoints, and independently recomputes the ordered-header fingerprints and baseline counts. It exits with code 2 and reports the offending key or invariant if validation fails. The analyzer never opens a raw workbook. PDF table extraction is local.

## Identity and publication

Registry version `2.3.0` uses the identifier `{dataset_type}-v1-{schema_sha256}`. The full hash is Phase 2.2's SHA-256 of compact UTF-8 JSON for the ordered normalized header list, including blank positions if present. Catalog revision, release order, and changes to original punctuation that normalize identically leave this identifier stable. Keep the workbook ID, worksheet ordinal, and column ordinal when joining physical observations or investigating collisions. A schema-level field joins on schema ID and column ordinal. Release coverage is available through the registry summary and the complete lineage in the release mapping.

| Report in schema_analysis | Grain |
| --- | --- |
| schema_registry.csv | Family and normalized fingerprint, with width, version, and fiscal-year and release coverage |
| release_schema_mapping.csv | One manifest release and worksheet with source path, checksum, IDs, and raw observation count |
| schema_columns.csv | One physical column position per release, including original spelling and upstream flags |
| schema_evolution.csv | One field event or unchanged marker per adjacent release pair within a family |
| column_availability_by_fy.csv | Family, normalized label and fiscal year |
| column_availability_by_release.csv | Release and normalized label from its family-wide field union |
| column_type_evolution.csv | Type evidence status per observed column position |
| official_layout_mapping.csv | Observed release column and PDF field match, or unmatched entry on either side |
| column_domain_mapping.csv | One primary business domain per schema and column ordinal |
| candidate_column_mapping.csv | One proposed field pair per affected adjacent release transition |
| schema_exceptions.csv | Carried Phase 2.2 exceptions and new field reconciliation issues |
| schema_analysis_summary.json | Reconciled counts, status distributions, and input and output hashes |

The CLI stages all CSVs before replacing the reports and publishes the deterministic JSON summary last. Validate CSVs against its hashes when loading a set. After an interrupted publication, rerun the analyzer. The summary excludes run timing so identical inputs produce byte-identical output.
