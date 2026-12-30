# Step 1: one trusted year and a dashboard

Scope: FY2026 only. Four quarterly disclosure files and one worksite file.

## Done when

- [ ] 553,859 case events and 832,878 worksite rows
- [ ] Case number plus decision date is unique in the case events
- [ ] A test finds no contact columns and no worksite street addresses
- [ ] A second run changes nothing
- [ ] Load and test results are recorded in the audit tables
- [ ] The employer dashboard totals match gold, and it loads with Databricks stopped
- [ ] 10 metric definitions are written down

## Tasks

Take one task per conversation and per pull request.

### 0. Protect the raw files

Before Claude runs anything against the real files:

- back them up to another drive and compare checksums
- add a Claude Code `PreToolUse` hook that blocks `git clean` and any command or edit that would change the raw data folder; reading stays allowed

**Alok writes:** the hook's rule. Test it against a dummy folder, never the real one.

### 1. Convert FY2026 to Parquet

`ingest/convert_lca.py` already reads the workbooks, skips blank rows, drops contact columns by name pattern and writes profiles. It still needs to:

- drop worksite street addresses, which could be home addresses
- skip Appendix A files
- write a manifest with each file's checksum, fiscal year, quarter, type and row count
- read the column mapping from `config/columns.csv`, and stop on any name that is not in it
- skip files whose checksum has not changed

Known traps: some files have large blocks of blank rows, and some sheets carry the wrong year in their name. Use the file name and the decision dates.

When this works, add one skill, `.claude/skills/check-load/SKILL.md`, that compares a year's row counts with the manifest.

**Alok writes:** `config/columns.csv` (source column, target column, action: keep or drop) and the row-count and uniqueness tests.

### 2. Load bronze

Create the Databricks Free Edition workspace, upload the Parquet files to a Unity Catalog volume, and load them as text with `source_file` and `loaded_at`. Check that dbt Core connects before going further.

### 3. Build silver with dbt

Clean types, one spelling per status, annual pay, and a flag for wages that look like the wrong unit. Flag them; do not correct or delete them.

**Alok writes:** the annual pay rule. How many hours, weeks and months make a year?

### 4. Build gold with dbt

- `fact_case_event`: one row per case number and decision date
- `fact_worksite`: one row per worksite row in the source
- `case_current`: the latest event for each case
- `dim_employer`: employer names as filed; matching comes in version 2
- summary tables that hold the shared metrics

Keep E-3 and H-1B1 rows, with a visa class column to filter on.

**Alok writes:** 10 metric definitions, in plain English beside the SQL. The agent will read them in step 2.

### 5. Run it as one job

Run tasks 2 to 4 as one Lakeflow Job. Record each run in two audit tables: `audit_load` (file, checksum, row counts, time) and `audit_test` (test, result, time).

### 6. Publish and show

Export gold to Parquet for the agent and the summary tables to CSV for Tableau. Record the size of both. Alok builds one employer dashboard in Tableau Public by hand. Claude prepares the files and checks the totals.

Before publishing, confirm the CSV files hold summary rows only: no contact columns, street addresses or case numbers.
