# Working rules

Read `docs/plan.md` for the design and `docs/step-1.md` for the current step. `docs/decisions.md` explains why each tool was chosen.

## Data

- The raw DOL files are outside this folder and are the only copy. Never modify, move or delete them. Never run `git clean -x` in any checkout that holds them.
- Never commit anything under `data/`.
- Drop personal contact columns and worksite street addresses while reading. They must not reach a table, a log or a cloud service.
- Bronze keeps values as text. Types and business rules belong in silver, each with a dbt test.
- Calculate each shared metric once, in gold. Tableau and the agent only read it.
- Tableau Public is public. Send it summary tables only, never row-level data.
- An LCA is not a visa approval. Never label a metric as an approval rate or a sponsor grade.

## Working with Alok

- Alok is an experienced data engineer who is learning AI. Explain AI ideas in data engineering terms, briefly.
- Parts marked "Alok writes" are for Alok. Offer hints and review them, but do not write them unless asked.
- Propose a short plan before changing code. Do one task at a time.
- Prefer the simplest thing that meets the "Done when" list. Ask before adding a tool, service or dependency that is not in the plan, and never one that needs a paid plan or API.
- Build version 1 first. Do not start or prepare for version 2 work until version 1 is published.
- When a task is finished, add one line to its entry in `docs/decisions.md` saying what actually happened.
- If a real file contradicts the docs, stop and say so.

## Code

- Dashboards are built in Tableau Public. Streamlit is only for the agent's chat page.
- The laptop runs Windows and PowerShell. Run tests with `python -m pytest`, and report real row counts, not only passing tests.
- Read workbooks row by row; they are large.
- From step 2, judge agent changes by the evaluation score, not by a few good answers.
- Work on a branch, open a pull request, and ask before merging to `main`.
