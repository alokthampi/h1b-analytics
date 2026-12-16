# H1B Analytics Platform

## Objective

Build a production-quality, non-commercial, public-facing H-1B LCA analytics and AI application. Target zero recurring infrastructure cost.

## Data scope and source handling

- Use only official U.S. Department of Labor Office of Foreign Labor Certification (DOL OFLC) LCA disclosure data for FY2017–FY2026.
- Expect 45 original Excel workbooks across the three source families (31 disclosure, 7 Worksites, and 7 Appendix A).
- Preserve original source files and filenames. Treat `data/raw/` as read-only during processing. Never modify, rename, overwrite, or delete the originals.
- Treat LCA records as labor condition applications. Never interpret them as USCIS H-1B petition approvals or present LCA counts as approval counts.
- Validate quarterly cumulative coverage, revisions, and record grain before deduplicating. Establish keys and relationships for each source family using the files and official data dictionaries. Document the evidence and any unresolved cases.

## Target technology stack

| Area | Target technologies |
| --- | --- |
| Data engineering | Databricks Free Edition, Python, PySpark, SQL, Delta Lake, Unity Catalog, medallion architecture, Lakeflow Jobs, dbt Core |
| Analytics serving | Parquet, DuckDB, DuckDB-Wasm |
| Frontend | React, TypeScript, Tailwind CSS, shadcn/ui, Plotly |
| Backend | FastAPI, Pydantic |
| AI | LangChain, LangGraph, MCP, RAG, text-to-SQL, Supabase PostgreSQL, pgvector, Gemini, Groq, Ollama, MLflow, OpenTelemetry |
| Deployment | GitHub Pages, GitHub Actions, Docker, Render, subject to free-tier feasibility |

## Engineering standards

- Use a metadata-driven, modular, configuration-driven, and reusable design.
- Write production-quality code with type hints, docstrings, logging, error handling, and automated tests.
- Design ingestion for idempotency, restartability, auditability, and source lineage.
- Optimize memory consumption for large datasets. Prefer streaming, batching, or out-of-core processing where appropriate.
- Use UTC timestamps and consistent naming conventions.
- Keep secrets, credentials, and machine-specific absolute paths out of source code. Use configuration or environment variables for machine-specific settings and secrets.
- Never commit raw datasets, generated profiling outputs, API keys, or virtual environments. Keep generated profiling outputs under the ignored `data/exports/profiling/` path by default.
- Do not install paid services or introduce recurring costs without explicit user approval. Verify free-tier feasibility before selecting or provisioning hosted services.
- Maintain documentation, architecture decisions, and project progress under `docs/`. Explain assumptions, limitations, and important architecture decisions.
- Implement only the currently requested milestone. Run applicable tests and validate actual results before declaring a task complete. Report any checks that could not run and why.
- Do not commit or push changes without the user's approval.

## Working environment and milestone

- The local environment is Windows with PowerShell, VS Code, and the Python `.venv` virtual environment. The GitHub repository is `alokthampi/h1b-analytics`.
- Phase 1 is complete based on user confirmation. Phase 2, Source Data Profiling, is in progress. Refer to the [roadmap](docs/project_roadmap.md) and [project status](docs/project_status.md) for phase boundaries, evidence, and open setup items.
