# Plan

Agreed with Alok on 2026-12-30. Finish one step before starting the next. Do not add tools or services that are not listed here without asking Alok.

## Design

1. A converter on the laptop turns raw DOL Excel files into Parquet. It drops contact columns and worksite street addresses.
2. Databricks Free Edition builds bronze, silver and gold. dbt builds gold.
3. Every shared metric is calculated once, in gold. Nothing downstream recalculates it.
4. Gold is published two ways: summary CSV files for Tableau Public, and Parquet files read with DuckDB for the agent. Both work when Databricks is stopped.
5. Tableau Public holds all dashboards. Everything published there is public, so publish summary tables only.
6. One set of read-only Python tools answers questions from the Parquet files. The LangGraph agent and an MCP server use them.
7. Streamlit is the chat page for the agent, and nothing else.
8. A numbers check compares the Tableau files with the tool answers.
9. SQL supplies every number. Documents supply definitions only.

The model sits behind a thin interface: Gemini Flash first, Ollama as the local backup. MLflow records traces and evaluation scores.

## Step 1: one trusted year and a first dashboard

See [step-1.md](step-1.md).

## Step 2: a first agent and its evaluations

1. Write 30 questions with verified SQL answers.
2. Build five tools with checked inputs: search employers, employer profile, pay statistics, filing trends, compare employers. Check inputs with Pydantic.
3. Add the numbers check: the tools and the Tableau files must return the same totals.
4. Measure a plain baseline, where the model writes SQL with no tools.
5. Build the LangGraph agent on the five tools, and trace both versions in MLflow.
6. Build the Streamlit chat page, showing the filters and SQL behind each answer.

Alok writes: the agent loop and the scoring function.

Done when: accuracy, latency and tokens per question are reported for the baseline and the agent, and the numbers check passes.

## Step 3: all years, employer matching and document search

1. Load FY2020 to FY2025. Skip FY2021 Q1, FY2021 Q2 and FY2023 Q1, because later files contain them in full.
2. Load FY2017 to FY2019, turning FY2019's 10 side-by-side worksites into rows.
3. Grow the question set to 60 with yearly trend questions.
4. Match employer names with RapidFuzz, then with embeddings, and compare the two.
5. Add document search over the DOL field guides.
6. Add one guarded SQL tool, with each query checked by SQLGlot.
7. Add pay, occupation and location dashboards in Tableau, and extend the numbers check to them.
8. If Databricks Genie passes a 10-minute test in the workspace, run the same 60 questions through it and report its score beside the agent's.

Alok writes: the matching threshold, and the rule that turns employer tax IDs (present from FY2024) into test labels.

Done when: disclosure data reconciles to 5,936,566 events and 5,767,701 distinct cases, precision and recall are published for both matching methods, and the agent's score holds on all years.

## Step 4: hardening and portfolio

1. Expose the tools through an MCP server, and use it from Claude Code.
2. Run the evaluations and the numbers check in GitHub Actions on each pull request.
3. Attack the agent with hostile prompts, and fix what breaks.
4. Package the agent in Docker. A FastAPI service around it is optional, for local demonstration.
5. Add a daily limit on public chat questions, then deploy the chat page and link it from the dashboards.
6. Publish the architecture, the scores and a short video.

Alok writes: the attack cases and the results write-up.

Done when: a stranger can use the dashboards and the chat, and a pull request that lowers accuracy fails.

## Left out on purpose

React, Supabase, pgvector, extra model providers, Airflow, Kubernetes, Terraform, multi-agent designs and fine-tuning. Appendix A files are also left out.
