# Plan

Approved 2026-12-30. Finish one step before starting the next. Do not add tools or services that are not listed here without asking Alok.

## Design

1. A converter on the laptop turns raw DOL Excel files into Parquet. It drops contact columns and worksite street addresses.
2. Databricks Free Edition builds bronze, silver and gold. dbt builds gold.
3. Gold is published as Parquet and read with DuckDB, so the app works when Databricks is stopped.
4. One set of read-only Python tools answers questions from those files.
5. The Streamlit app, the LangGraph agent and an MCP server all use the same tools.
6. SQL supplies every number. Documents supply definitions only.

The model sits behind a thin interface: Gemini Flash first, Ollama as the local backup. MLflow records traces and evaluation scores.

## Step 1: one trusted year and a first dashboard

See [step-1.md](step-1.md).

## Step 2: a first agent and its evaluations

1. Write 30 questions with verified SQL answers.
2. Build five tools with checked inputs: search employers, employer profile, pay statistics, filing trends, compare employers.
3. Measure a plain baseline, where the model writes SQL with no tools.
4. Build the LangGraph agent on the five tools, and trace both versions in MLflow.
5. Add a chat page that shows the filters and SQL behind each answer.

Alok writes: the agent loop and the scoring function.

Done when: accuracy, latency and tokens per question are reported for the baseline and the agent.

## Step 3: all years, employer matching and document search

1. Load FY2020 to FY2025. Skip FY2021 Q1, FY2021 Q2 and FY2023 Q1, because later files contain them in full.
2. Load FY2017 to FY2019, turning FY2019's 10 side-by-side worksites into rows.
3. Grow the question set to 60 with yearly trend questions.
4. Match employer names with RapidFuzz, then with embeddings, and compare the two.
5. Add document search over the DOL field guides.
6. Add one guarded SQL tool, with each query checked by SQLGlot.
7. Add pay, occupation and location pages.

Alok writes: the matching threshold, and the rule that turns employer tax IDs (present from FY2024) into test labels.

Done when: disclosure data reconciles to 5,936,566 events and 5,767,701 distinct cases, precision and recall are published for both matching methods, and the agent's score holds on all years.

## Step 4: hardening and portfolio

1. Expose the tools through an MCP server, and use it from Claude Code.
2. Run the evaluations in GitHub Actions on each pull request.
3. Attack the agent with hostile prompts, and fix what breaks.
4. Add a daily limit on public chat questions, then deploy the app.
5. Publish the architecture, the scores and a short video.

Alok writes: the attack cases and the results write-up.

Done when: a stranger can use the app, and a pull request that lowers accuracy fails.

## Left out on purpose

React, FastAPI, Supabase, pgvector, extra model providers, Airflow, Kubernetes, Terraform, multi-agent designs and fine-tuning. Appendix A files are also left out.
