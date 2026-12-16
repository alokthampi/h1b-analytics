# Project status

## Milestones

| Phase | Status | Basis |
| --- | --- | --- |
| Phase 1 — Repository and local setup | Completed | User confirmation. Local inspection verified the scaffolding, Git remote, and Python virtual environment. |
| Phase 2 — Source Data Profiling | In progress | Source file inventory complete. Workbook content profiling and coverage validation are pending. |
| Phase 2.1 — Source File Inventory | Completed | 45 original workbooks, 3.685 GiB, and 45 distinct SHA-256 checksums. All scoped release keys reconciled. |

## Repository inspection

- The checkout is on `main` and tracks `origin/main`. The configured remote is `alokthampi/h1b-analytics`. The working tree was clean before the documentation update.
- The tracked baseline contains a short `README.md` and `.gitignore`. Local scaffolding includes `.github/workflows/`, `ai/`, `backend/`, `config/`, `data/`, `data_engineering/`, `dbt/`, `docs/`, `frontend/`, `infrastructure/`, and `tests/`. Git does not track empty directories, so a fresh checkout contains only directories with tracked files.
- The Windows environment has PowerShell and VS Code available. The `.venv` interpreter reports Python 3.13.0. Installed packages include `openpyxl`, `pandas`, `polars`, `pyarrow`, `duckdb`, and `pytest`.
- `data/raw/` contains 45 `.xlsx` files in FY2017–FY2026 directories. The [source inventory](source_inventory.md) reconciles 31 disclosure, 7 Worksites, and 7 Appendix A workbooks with the scoped OFLC release catalog. It generated a CSV manifest and JSON summary in `data/staging/` with zero exceptions. The local reference tree contains 24 record layout PDFs.
- Git ignore checks cover the raw workbooks, the generated inventory, reference and profiling paths, `.venv/`, `.env` variants, and Databricks credentials at `.databrickscfg` and under `.databricks/`.

## Phase 2 setup gaps and open checks

- Add a versioned dependency specification and document the profiling setup command so a fresh checkout can reproduce the local environment.
- Build read-only workbook and schema profiling from the inventory. Map each release to its applicable OFLC record layout and capture source URL lineage and evidence for any filename or revision differences. File hashes currently describe the local source files.
- Add automated validation for workbook profiling. Source inventory tests are already available under `tests/`.
- Write generated profiling outputs to `data/exports/profiling/`, which the existing `.gitignore` covers. A path such as `data/profiling/` has no dedicated ignore rule, so keep generated reports under the covered path.
- The [Phase 2 exit criteria](project_roadmap.md#phase-2--source-data-profiling) still require evidence on workbook content, quarterly coverage, revisions, grain, and keys.
