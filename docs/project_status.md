# Project status

## Milestones

| Phase | Status | Basis |
| --- | --- | --- |
| Phase 1 — Repository and local setup | Completed | User confirmation. Local inspection verified the scaffolding, Git remote, and Python virtual environment. |
| Phase 2 — Source Data Profiling | In progress | Source file inventory and workbook structure are complete. Schema evolution, quarterly coverage, revisions, and key validation are pending. |
| Phase 2.1 — Source File Inventory | Completed | 45 original workbooks, 3.685 GiB, and 45 distinct SHA-256 checksums. All scoped release keys reconciled. |
| Phase 2.2 — Excel Workbook Metadata Profiling | Completed | 45 workbooks, 45 worksheets, 3,260 column positions, and 12,116,937 raw release observations. All 41 tests passed. Layout and worksheet-label exceptions remain documented for follow-up. |

## Repository inspection

- The checkout is on `main` and tracks `origin/main`. The configured remote is `alokthampi/h1b-analytics`.
- Local scaffolding includes `.github/workflows/`, `ai/`, `backend/`, `config/`, `data/`, `data_engineering/`, `dbt/`, `docs/`, `frontend/`, `infrastructure/`, and `tests/`. Git tracks repository files and omits empty directories.
- The Windows environment has PowerShell and VS Code available. The `.venv` interpreter reports Python 3.13.0. Installed packages include `openpyxl`, `pandas`, `polars`, `pyarrow`, `duckdb`, and `pytest`.
- `data/raw/` contains 45 `.xlsx` files in FY2017–FY2026 directories. The [source inventory](source_inventory.md) reconciles 31 disclosure, 7 Worksites, and 7 Appendix A workbooks with the scoped OFLC release catalog. It generated a CSV manifest and JSON summary in `data/staging/` with zero exceptions. The local reference tree contains 24 record layout PDFs.
- [Workbook profiling](workbook_profiling.md) produced six reports under `data/staging/`. Independent validation matched all 45 SHA-256 hashes and per-sheet physical row counts. The source run found 9 distinct observed schemas, 12 declared-dimension differences, and 6 worksheet-name conflicts with manifest release labels. Every worksheet was profiled and its header located.
- The Phase 2.2 review reconciled 18,562,059 physical XML rows as 6,445,077 blank physical rows, 45 headers, and 12,116,937 nonempty data rows. The 16 omitted coordinates in FY2023 Q3 and Q4 produce the 29-row residual when the all-position blank total is used. The JSON summary now publishes both blank-row components, and the sparse-row test covers the aggregate identities. The reports were refreshed from validated checkpoints.
- Git ignore checks cover the raw workbooks, the generated inventory, reference and profiling paths, `.venv/`, `.env` variants, and Databricks credentials at `.databrickscfg` and under `.databricks/`.

## Phase 2 setup gaps and open checks

- Add a versioned dependency specification and document the profiling setup command so a fresh checkout can reproduce the local environment.
- Build a release-by-release schema comparison from the workbook metadata. Reconcile the 6 conflicting sheet labels with OFLC releases and verify layout applicability. Of 45 releases, 23 have supported local layout mappings, 5 have identified official layouts missing locally, and 17 have unresolved applicability.
- Verify date coverage for quarterly disclosures, Worksites, and Appendix A independently. Measure overlap, revisions, grain and candidate key quality in the next profiling milestones. File hashes currently describe the local source files.
- Write generated profiling outputs to `data/exports/profiling/`, which the existing `.gitignore` covers. A path such as `data/profiling/` has no dedicated ignore rule, so keep generated reports under the covered path.
- The [Phase 2 exit criteria](project_roadmap.md#phase-2--source-data-profiling) still require evidence on workbook content, quarterly coverage, revisions, grain, and keys.
