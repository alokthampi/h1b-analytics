# Project roadmap

Build a production-quality, non-commercial, public-facing H-1B LCA analytics and AI application based on official DOL OFLC disclosure data for FY2017–FY2026. Target zero recurring infrastructure cost. Follow the repository's [project instructions](../AGENTS.md) and consult the [current project status](project_status.md) before starting work.

## Phase 1 — Repository and local setup

**Completed, as confirmed by the user.** The local workspace has a Git remote, project directories, a Python virtual environment, and a source file inventory organized by fiscal year. Remaining setup items for profiling are tracked in the project status.

## Phase 2 — Source Data Profiling

**In progress.** Use the 45 expected original workbooks (31 disclosure, 7 Worksites, and 7 Appendix A) and the official data dictionaries to establish source coverage and record structure. Preserve the workbooks and filenames.

- Build and verify a source manifest with original filenames, fiscal year, release period, source family, provenance, and checksums. Reconcile it with the official releases.
- Profile sheets, headers, schemas, row counts, data types, nulls, and key quality with memory-conscious, read-only processing. Document schema changes across years and releases.
- Phase 2.3 registers and compares the normalized schemas using the Phase 2.2 metadata. The [registry](schema_registry.md) records source field availability, layout evidence, and historical mapping candidates for review.
- Phase 2.4 streams the original workbooks to measure row-level quality, release-local key multiplicity, and date coverage. The [profiling method](data_quality_profiling.md) describes the reports and local evidence for quarterly overlap and relationship analysis.
- Phase 2.4 profiles source rows within each release and records data quality, key multiplicities, and reporting dates. The [profiling guide](data_quality_profiling.md) describes how the scan captures evidence for the coverage and relationship milestones.
- Compare quarterly disclosure releases within each fiscal year. Determine whether releases are cumulative, identify overlap and revisions, and verify which periods each file covers. Establish release coverage independently for Worksites and Appendix A.
- Determine the row grain and candidate keys for each source family. Measure join cardinality and distinguish repeated records from revisions and valid one-to-many relationships before proposing deduplication rules.
- Keep generated outputs in the ignored `data/exports/profiling/` directory. Record reviewed findings, limitations, and decisions in `docs/`.

Phase 2 is complete when the inventory is reconciled, the profiles are repeatable and validated, and evidence for coverage, revisions, grain, and candidate keys is documented. Record any unresolved exceptions and their impact on downstream work. This phase produces evidence and proposed rules for later ingestion.

## Proposed later phases

| Phase | Planned scope |
| --- | --- |
| 3 — Data engineering | Use profiling evidence to design and implement auditable Bronze, Silver, and Gold pipelines, orchestration, data quality checks, and transformations. |
| 4 — Analytics serving and application | Publish curated analytics with Parquet and DuckDB, and build the public interface and API around clearly defined LCA measures. |
| 5 — AI features | Add grounded retrieval and constrained text-to-SQL over curated data, with evaluation and observability. |
| 6 — Deployment and operations | Validate public hosting and release automation against free-tier limits and the zero recurring cost target. |

These phases are planning placeholders. Begin each only when the user requests that milestone.
