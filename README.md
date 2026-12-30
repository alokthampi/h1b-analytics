# H-1B explorer

An app for exploring ten years of U.S. Department of Labor H-1B filings, with an AI agent whose answers are measured against verified SQL.

The data is labor condition applications (LCAs). An LCA is an employer's request to hire at a stated wage. It is not a visa approval, so this project reports filing activity and offered pay, never approval rates.

- [Plan](docs/plan.md)
- [Current step](docs/step-1.md)
- [Why each tool was chosen](docs/decisions.md)

## Set up

On Windows, in PowerShell, from this folder:

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    python -m pytest

## Convert raw files

    python -m ingest.convert_lca <raw folder> data\converted --only FY2026

The converter only reads the raw files. The output folder must be outside the raw folder.

The first version of this project is kept on the `codex-archive` branch.
