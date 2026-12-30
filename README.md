# H-1B explorer

An app for exploring ten years of U.S. Department of Labor H-1B filings, with an AI agent whose answers are measured against verified SQL.

The data is labor condition applications (LCAs). An LCA is an employer's request to hire at a stated wage. It is not a visa approval, so this project reports filing activity and offered pay, never approval rates.

## Build order

1. Two trusted years and a first dashboard (in progress)
2. A first agent and its evaluations
3. All years, employer matching and document search
4. Hardening and portfolio

## Convert the raw files

Run on your own machine, from the repository root, in PowerShell:

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    python -m ingest.convert_lca data\raw data\converted --only FY2019 FY2024

The converter only reads the originals. It removes personal contact columns, keeps every other value as text, and writes three reports to `data\converted`:

- `files.csv`: rows, columns and repeated case numbers per file
- `columns.csv`: which files have each column, and how full it is
- `values.csv`: value counts for statuses, visa classes, pay units and wage levels

Leave out `--only` to convert every year. Files are read row by row, so large ones are slow but use little memory.

## Decisions to make next

See [docs/step-1-decisions.md](docs/step-1-decisions.md).

The first version of this project is kept on the `codex-archive` branch.
