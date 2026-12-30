# Plan

Agreed with Alok on 2026-12-30. Finish one step before starting the next. Do not add tools or services that are not listed here without asking Alok.

The claim to prove: "I built an AI agent on messy government data, and I can show how accurate it is."

- **Version 1 (steps 1 to 3):** FY2026 from Excel to a public demo.
- **Version 2 (step 4):** all ten years, employer matching and document search.

Do not start version 2 work until version 1 is published. The reasons for each tool are in [decisions.md](decisions.md).

## Design

1. A converter on the laptop turns raw DOL Excel files into Parquet. It drops contact columns and worksite street addresses.
2. Databricks Free Edition builds bronze, silver and gold. dbt builds silver and gold.
3. Every shared metric is calculated once, in gold. Nothing downstream recalculates it.
4. Gold is published two ways: summary CSV files for Tableau Public, and Parquet files read with DuckDB for the agent. Both work when Databricks is stopped.
5. Tableau Public holds the dashboards. Everything published there is public, so publish summary tables only.
6. One set of read-only Python tools answers questions from the Parquet files. The LangGraph agent and an MCP server use them.
7. Streamlit is the chat page for the agent, and nothing else.
8. A numbers check compares the Tableau files with the tool answers.
9. SQL supplies every number. The public agent never writes its own SQL.

No paid APIs. The model sits behind one small module: Gemini Flash-Lite on the free tier first, Ollama as the local backup. MLflow records traces and evaluation scores.

## Step 1: one trusted year and a dashboard

See [step-1.md](step-1.md).

## Step 2: an agent and its score

1. Write 30 questions with verified SQL answers, and hold out 10.
2. Build five tools with checked inputs (Pydantic): search employers, employer profile, pay statistics, filing trends, compare employers. Add the numbers check against the Tableau files.
3. Connect Gemini Flash-Lite through one small module.
4. Score a plain baseline, where the model writes SQL with no tools. Laptop only, DuckDB read-only, file and network access off.
5. Write a small agent loop by hand, then build the LangGraph agent on the five tools. Trace the runs in MLflow.
6. Build the Streamlit chat page, showing the filters and SQL behind each answer.
7. Offer the tools through an MCP server, and use it from Claude Code.

Alok writes: the questions and their SQL, the tool descriptions, the scoring function and both loops.

Done when: accuracy, latency and tokens per question are reported for the baseline and the agent, and the numbers check passes.

## Step 3: publish version 1

1. Run the tests and the numbers check in GitHub Actions on each pull request, and the 30 questions when the agent changes.
2. Attack the agent with at least 10 hostile prompts, and fix what breaks.
3. Deploy the chat page with a daily question limit, and link it to the dashboard.
4. Publish the README, the scores and a three-minute video.

Alok writes: the attack cases, the pass mark and the results write-up.

Done when: a stranger can use the dashboard and the chat, and a pull request that lowers accuracy fails.

## Step 4: version 2

1. Load FY2017 to FY2025. Skip FY2021 Q1, FY2021 Q2 and FY2023 Q1, because later files contain them in full. Turn FY2019's 10 side-by-side worksites into rows.
2. Add 30 yearly trend questions and one trend dashboard.
3. Match employer names with RapidFuzz, then with embeddings, and compare the two.
4. Add document search over the DOL field guides, for definitions only.
5. Update the demo and publish the new scores.

Alok writes: the mapping for older layouts, the rule that turns employer tax IDs (present from FY2024) into test labels, the matching threshold and 15 definition questions.

Done when: disclosure data reconciles to 5,936,566 events and 5,767,701 distinct cases, precision and recall are published for both matching methods, and the agent's score holds on all years.

## Left out on purpose

Docker, a guarded SQL tool, subagents, job title classification, Databricks Genie, FastAPI, React, Supabase, vector databases, extra model providers, Airflow, Kubernetes, Terraform, fine-tuning and any paid API. Appendix A files are also left out.

Certification study is separate from this project. Its exercises come after version 1.
