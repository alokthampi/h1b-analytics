# Working rules

- `data/` holds the only working copy of the raw DOL files. Never modify, move or delete anything in `data/raw`, never commit anything under `data/`, and never run `git clean -x`.
- LCA records are not visa approvals. Never label a metric as an approval rate or a sponsor grade.
- Remove personal contact columns before data leaves the laptop.
- Bronze keeps values as text. Types and business rules belong in silver, with a dbt test for each rule.
- Alok is learning AI. Leave the parts marked "You decide" or "You write" for them, and explain AI ideas in data engineering terms.
- Every agent change is judged by the evaluation score, not by a few good answers.
- Run `python -m pytest` before proposing a change. Ask before merging to `main`.
