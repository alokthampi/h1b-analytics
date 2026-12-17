# Project status

## Milestones

| Phase | Status | Basis |
| --- | --- | --- |
| Phase 1 — Repository and local setup | Completed | User confirmation. Local inspection verified the scaffolding, Git remote, and Python virtual environment. |
| Phase 2 — Source Data Profiling | In progress | Source inventory, workbook structure and schema evolution are complete. Quarterly coverage, revisions, and key validation are pending. |
| Phase 2.1 — Source File Inventory | Completed | 45 original workbooks, 3.685 GiB, and 45 distinct SHA-256 checksums. All scoped release keys reconciled. |
| Phase 2.2 — Excel Workbook Metadata Profiling | Completed | 45 workbooks, 45 worksheets, 3,260 column positions, and 12,116,937 raw release observations. All 41 tests passed. Layout and worksheet-label exceptions remain documented for follow-up. |
| Phase 2.3 — Schema Evolution Analysis and Schema Registry | Implemented, awaiting review | 45 releases mapped to nine schemas, with 3,260 column observations reconciled and 57 candidate equivalence rows pending review. See the [registry](schema_registry.md), [evolution analysis](schema_evolution.md), and [source data dictionary](source_data_dictionary.md). |
| Phase 2.4 — Row-Level Data Quality Profiling | Implemented and validated, awaiting review | Reconciled 45 source hashes and worksheets, nine schemas, and 12,116,937 raw release observations. Reused four pilot checkpoints and verified byte-identical analytical replay. See the [profiling method](data_quality_profiling.md) and [full findings](data_quality_findings.md). |

## Repository inspection

- The checkout is on `main` and tracks `origin/main`. The configured remote is `alokthampi/h1b-analytics`.
- Local scaffolding includes `.github/workflows/`, `ai/`, `backend/`, `config/`, `data/`, `data_engineering/`, `dbt/`, `docs/`, `frontend/`, `infrastructure/`, and `tests/`. Git tracks repository files and omits empty directories.
- The Windows environment has PowerShell and VS Code available. The `.venv` interpreter reports Python 3.13.0. Installed packages include `openpyxl`, `pandas`, `polars`, `pyarrow`, `duckdb`, and `pytest`.
- `data/raw/` contains 45 `.xlsx` files in FY2017–FY2026 directories. The [source inventory](source_inventory.md) reconciles 31 disclosure, 7 Worksites, and 7 Appendix A workbooks with the scoped OFLC release catalog. It generated a CSV manifest and JSON summary in `data/staging/` with zero exceptions. The local reference tree contains 24 record layout PDFs.
- [Workbook profiling](workbook_profiling.md) produced six reports under `data/staging/`. Independent validation matched all 45 SHA-256 hashes and per-sheet physical row counts. The source run found 9 distinct observed schemas, 12 declared-dimension differences, and 6 worksheet-name conflicts with manifest release labels. Every worksheet was profiled and its header located.
- The Phase 2.2 review reconciled 18,562,059 physical XML rows as 6,445,077 blank physical rows, 45 headers, and 12,116,937 nonempty data rows. The 16 omitted coordinates in FY2023 Q3 and Q4 produce the 29-row residual when the all-position blank total is used. The JSON summary now publishes both blank-row components, and the sparse-row test covers the aggregate identities. The reports were refreshed from validated checkpoints.
- Git ignore checks cover the raw workbooks, the generated inventory, reference and profiling paths, `.venv/`, `.env` variants, and Databricks credentials at `.databrickscfg` and under `.databricks/`.

## Phase 2 setup gaps and open checks

- The Phase 2.4 profiler uses [pinned dependencies](../requirements-profiling.txt). Phase 2.3's separate PDF layout extraction environment is documented in the [schema registry guide](schema_registry.md).
- Review the six conflicting sheet labels and historical field candidates. Of 45 releases, 23 have supported local layouts, five have identified official layouts missing locally, and 17 have unresolved applicability. Phase 2.3 records two additional layout-label differences for FY2018.
- Phase 2.4 measured decision-date coverage and candidate keys at workbook grain. Review the documented coverage conflicts, unusual degree dates, and unsupported formula or number-format cases. The local evidence supports later overlap, revision, and relationship analysis.
- Write generated profiling outputs to `data/exports/profiling/`, which the existing `.gitignore` covers. A path such as `data/profiling/` has no dedicated ignore rule, so keep generated reports under the covered path.
- The [Phase 2 exit criteria](project_roadmap.md#phase-2--source-data-profiling) still require evidence on workbook content, quarterly coverage, revisions, grain, and keys.
