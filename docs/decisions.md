# Why each tool was chosen

Most choices here follow one rule: use the simplest tool that is free, widely used, and teaches something you will need again. Where a choice breaks that rule, the entry says so.

The design and steps are in [plan.md](plan.md). Entries marked "version 2" can wait until version 1 is published.

## How to use this record

Each entry answers four questions: why this, what else was possible, what it costs, and when to choose differently.

When you finish a task, add one line to its entry: **what actually happened**.

## Working setup

### A virtual environment (venv)

**Why:** Python installs packages into one shared place by default, so two projects that need different versions of the same package break each other. A venv is a private package folder for one project. Think of it as a separate schema per application instead of everything in `dbo`. It also makes `requirements.txt` honest, because only what you installed for this project is there.

**Alternatives:** `uv` is faster and locks exact versions. Conda also manages non-Python libraries. Docker isolates the whole operating system.

**Trade-off:** you must activate it in each new terminal, and it doesn't pin the Python version itself. In return, it ships with Python and there is nothing to install.

**Choose differently when:** a team needs identical installs everywhere, where `uv` with a lock file is better.

### A second venv for dbt

**Why:** `dbt-databricks` pins its own range of dbt Core and shared libraries. Keeping it apart means an AI package upgrade can't break your pipeline, and the reverse.

**Alternatives:** one environment for everything, or running dbt only inside Databricks.

**Trade-off:** two environments to remember.

**Choose differently when:** both sets install together without conflicts and you prefer the simplicity. Merging them later is easy.

### Git branches and pull requests, even alone

**Why:** Claude writes some of the code, so you need a point where a person reads the change before it counts. A pull request is that point. It is also where the automatic checks run, and it leaves a visible history of how you work.

**Alternatives:** committing straight to `main`.

**Trade-off:** a few extra minutes per task.

**Choose differently when:** it's a throwaway experiment.

### pytest

**Why:** it checks the Python parts that dbt can't see: the converter, the tools and the agent's loop. The tests are plain functions with `assert`, and it's the usual choice in Python projects.

**Alternatives:** `unittest`, which ships with Python and needs more boilerplate.

**Trade-off:** ordinary tests expect one right answer. They can test your tools, but not whether the agent's answer is good. That needs evaluations, described below.

**Choose differently when:** the logic is SQL. Then use a dbt test.

### Secrets in a `.env` file

**Why:** the code reads keys from the environment, so no key is ever in git. `.env` is already ignored in the repository.

**Alternatives:** a cloud secrets manager, or your operating system's credential store.

**Trade-off:** the file is plain text on your laptop. Anyone with access to the laptop can read it, so use keys with no billing attached, and replace a key if it leaks.

**Choose differently when:** more than one person or a server needs the key. GitHub Actions and Streamlit each have their own secret store, and you'll use both.

### VS Code with Claude Code

**Why:** you see each change as a diff beside the code, and it runs on the laptop that holds the raw files.

**Alternatives:** the terminal, or the Claude desktop app.

**Trade-off:** it is easy to accept code you don't understand. That is why each step has parts marked for you to write.

**Choose differently when:** you want Claude to click through a running page and check it. The desktop app is handy for that.

### CLAUDE.md and plan mode

**Why:** `CLAUDE.md` holds the rules Claude reads at the start of every session, much like coding standards that are enforced by the reader. Plan mode makes Claude investigate and propose before it edits anything.

**Alternatives:** repeating the rules in every prompt, or letting Claude edit directly.

**Trade-off:** instructions are followed most of the time, not every time. A rule that must never break belongs in code, such as a test, a hook or a permission.

**Choose differently when:** the change is small and clear, like fixing one failing test. Skip plan mode there.

## Data platform

### Convert Excel to Parquet on the laptop

**Why:** the DOL files contain contact names, emails and phone numbers. Converting locally means those columns never leave your computer. Parquet is also columnar, compressed and typed, so everything downstream reads it faster than Excel.

**Alternatives:** upload the Excel files and clean them in Databricks, or convert to CSV.

**Trade-off:** one step runs outside the pipeline, so it needs its own checksums and tests.

**Choose differently when:** the source has no personal data. Then load it raw and do all the work on the platform.

### Databricks Free Edition

**Why:** it is widely used, and the free edition gives you Spark SQL, Delta tables, Unity Catalog and a job scheduler without a cloud account.

**Alternatives:** DuckDB on the laptop would handle this data comfortably, since about 6 million rows is small. MotherDuck and Snowflake trials were the hosted options.

**Trade-off:** this is more platform than the data needs. The daily compute allowance isn't published, and compute stops if you pass it. The reason for using it is to learn the platform, not data volume.

**Choose differently when:** the only goal is to ship this app. DuckDB alone would be simpler.

### Bronze, silver and gold layers

**Why:** each layer has one job. Bronze is what DOL filed, silver is cleaned, and gold is what people and the agent use. If a rule turns out wrong, you rebuild from bronze instead of from 45 workbooks.

**Alternatives:** a single cleaned table, or a Kimball staging-to-mart design, which is the same idea under older names.

**Trade-off:** more tables and more storage.

**Choose differently when:** the source is already clean and small.

### dbt

**Why:** the business logic stays in SQL, which you already know well, and dbt adds what stored procedures lack: version control, tests beside the model, dependency order and generated documentation. For this project there is a second reason. The column descriptions you write in dbt become the descriptions the agent reads, so one definition serves people and AI.

**Alternatives:** Databricks notebooks, Lakeflow Declarative Pipelines, stored procedures or SQLMesh.

**Trade-off:** another tool and a second Python environment. dbt only transforms data; it doesn't load or schedule it.

**Choose differently when:** you need streaming or are fully committed to Databricks. Its own declarative pipelines fit better there.

### One Lakeflow Job

**Why:** it runs load, dbt and tests in order, and stops when one fails. It's already part of Databricks, so there is nothing to host.

**Alternatives:** Airflow is the industry standard for scheduling across many systems. GitHub Actions could also trigger the runs.

**Trade-off:** it only orchestrates well inside Databricks.

**Choose differently when:** a pipeline spans several platforms. Running Airflow for one quarterly job would be over-engineering.

### Two audit tables

**Why:** they answer "what loaded, when, and did it pass?" with a query instead of a log search.

**Alternatives:** the job's own run history and dbt's result files.

**Trade-off:** a little extra code to maintain.

**Choose differently when:** a data observability tool already collects this.

### Metrics calculated once, in gold

**Why:** Tableau and the agent must never disagree about a median wage. If each calculates its own, they will. Both read the same stored number, and a test compares them.

**Alternatives:** calculated fields in Tableau, a semantic layer, or letting the model write the calculation.

**Trade-off:** a new way of slicing the data may need a new gold table.

**Choose differently when:** many teams need flexible slicing. That is what a semantic layer is for.

## Dashboards and the app

### Tableau Public

**Why:** anyone can open the dashboards from a link, and it's a widely used tool.

**Alternatives:** Power BI's free license can't publish to the web. Streamlit charts would work but show less BI skill.

**Trade-off:** everything you publish is public, so only summary tables go there. Refreshes are manual.

**Choose differently when:** the data is private or changes daily.

### DuckDB for the agent

**Why:** it's a database that runs inside your Python program and reads Parquet directly. The agent answers in milliseconds, for free, and keeps working when Databricks is stopped. It can also be opened with file and network access switched off, which limits the damage a bad query can do.

**Alternatives:** querying Databricks live, or loading into Postgres.

**Trade-off:** the data is a published copy, so it is only as fresh as the last export. For quarterly data that doesn't matter.

**Choose differently when:** many users write at the same time, or the data must be live.

### Streamlit for the chat page

**Why:** a chat page is a few dozen lines of Python, and free public hosting is available. The effort belongs in the data and the agent, not the page.

**Alternatives:** React with a FastAPI backend or Gradio.

**Trade-off:** limited control over the design, and the free host puts idle apps to sleep.

**Choose differently when:** you're building a product with accounts and many users.

## AI

### Gemini's free tier for the app

**Why:** you don't want paid plans, and the public chat page needs a hosted model. Gemini's free tier provides one with no billing set up. Flash-Lite is the everyday model, because one reading put its free limit at 500 requests a day against 20 for Flash.

**Alternatives:** the Claude API, which has [no free tier](https://platform.claude.com/docs/en/about-claude/pricing), or a local model through Ollama.

**Trade-off:** Google uses free-tier content to improve its products, and the limits can change.

**Choose differently when:** the evaluation scores show Flash-Lite is too weak, or users would type anything private.

### A hook to protect the raw files

**Why:** the raw DOL files have one known copy, and Claude can run commands. A hook is code that runs before every action and can refuse it, like a database trigger. A line in `CLAUDE.md` is only a request.

**Alternatives:** permission rules in Claude Code's settings, or making the folder read-only in Windows. Both work well alongside the hook.

**Trade-off:** you must think of the dangerous commands yourself, and it can miss one. Keep the backup.

**Choose differently when:** the data can be downloaded again easily.

### Ollama as the backup and practice model

**Why:** it runs open models on your laptop with no quota. It also accepts the [same request format as the Claude API](https://docs.ollama.com/api/anthropic-compatibility), including tool calls and stop reasons. You can therefore write a Claude-style agent loop for free.

**Alternatives:** waiting for the Gemini quota to reset.

**Trade-off:** answers are weaker, and speed depends on your laptop. It doesn't support forced tool choice or batches.

**Choose differently when:** your laptop is too slow. Write the practice loop against Gemini, and read the Claude format in the docs.

### A hand-written loop before a framework

**Why:** an agent is a loop. Send the question, run the tool the model asks for, send back the result, and stop when the model says it's finished. Writing it once, in about 50 lines, removes the mystery.

**Alternatives:** starting directly with a framework.

**Trade-off:** you write a small piece you won't ship.

**Choose differently when:** you have already built one.

### LangGraph for the app's agent

**Why:** it handles state, turn limits and tracing around the same loop, and it works with any model. LangChain, its parent project, appears in about 25% of the AI engineer postings I checked.

**Alternatives:** shipping your hand-written loop, or the Claude Agent SDK, which needs Claude.

**Trade-off:** a framework hides details, which makes failures harder to trace.

**Choose differently when:** your small loop scores just as well and you prefer less code. That is a respectable result.

### Tools instead of letting the model write SQL

**Why:** a tool is like a stored procedure with a good description. The model chooses which one to call and with what inputs, but your tested SQL produces the number. It can't invent a wage or join the wrong tables.

**Alternatives:** text-to-SQL, where the model writes each query.

**Trade-off:** questions outside the five tools can't be answered. The agent must say so.

**Choose differently when:** questions are too varied for a fixed set. You will measure a plain text-to-SQL version as the baseline, so you'll have evidence for this choice.

### Pydantic

**Why:** it checks each input before any SQL runs, such as a fiscal year that exists or a state code that is valid. It's a table constraint for function inputs. It also checks the model's structured output and gives a precise error to send back for a retry.

**Alternatives:** hand-written `if` checks, or JSON Schema alone.

**Trade-off:** it proves the shape is right, not that the content is true.

**Choose differently when:** a function has one simple input.

### One MCP server for the tools

**Why:** MCP is a standard way to offer tools to any AI client, much as ODBC lets any client reach a database. Write the tools once, and any MCP client can use them. Claude Code is the first.

**Alternatives:** passing Python functions straight to the agent, which the app also does.

**Trade-off:** one more process to run. The public chat page imports the same functions directly, because it doesn't need the extra layer.

**Choose differently when:** only one program will ever use the tools.

### Document search (RAG) in DuckDB, not a vector database (version 2)

**Why:** retrieval-augmented generation (RAG) is a lookup before the answer. It finds the few passages that matter and gives only those to the model. DOL's field guides make a few hundred passages, which DuckDB can search without another service.

**Alternatives:** a vector database such as pgvector, or putting all the text in the prompt.

**Trade-off:** at this size, pasting the whole guide into the prompt might work just as well. RAG is built here to learn it, and to measure whether it finds the right passage.

**Choose differently when:** you have many thousands of passages, or you need to update them constantly.

### Evaluations with verified answers

**Why:** evaluations are data quality tests for answers that can vary between runs. You write the questions and the correct SQL answers first, then score every version of the agent. Without them you'd judge changes by feel.

**Alternatives:** trying a few questions by hand, or asking another model to grade.

**Trade-off:** writing 30 good questions is slow work, and they go stale when definitions change.

**Choose differently when:** never skip this. Use a model as grader only for wording, and check a sample of its grades yourself.

### MLflow

**Why:** it records each step the agent took, with time and tokens, and keeps the scores of each version side by side. It's the query plan and run history for your agent. It's free, runs locally, and Databricks uses it too.

**Alternatives:** Langfuse, LangSmith or plain log files.

**Trade-off:** another local service, and traces can contain what users typed.

**Choose differently when:** a team already uses another tracing tool.

### RapidFuzz first, then embeddings, for employer names (version 2)

**Why:** "Google LLC" and "Google Inc." should count as one employer. RapidFuzz compares spelling and is fast, free and easy to explain. Embeddings turn a name into numbers so that similar meanings sit close together, which can catch what spelling misses. Employer tax IDs, present from FY2024, give you test labels.

**Alternatives:** asking Claude about each pair, or a record linkage library such as Splink.

**Trade-off:** any threshold makes both kinds of mistake. Wrongly merging two employers is worse than leaving them apart.

**Choose differently when:** RapidFuzz alone scores well enough. Then stop there and say so.

## Delivery

### GitHub Actions

**Why:** it runs your tests and evaluations on every pull request, and it's free for public repositories. A change that lowers the agent's score fails, the same way a broken build does.

**Alternatives:** GitLab CI, Jenkins, or running checks by hand.

**Trade-off:** each evaluation run uses the free Gemini quota, so the 30 questions run only when agent, prompt or tool files change.

**Choose differently when:** your code lives on another platform.

## What we left out

| Left out | Why | Add it when |
| --- | --- | --- |
| The paid Claude API | You don't want paid plans, and Gemini's free tier is enough | The scores show the free model is too weak |
| AWS, Azure or Google Cloud | Nothing here needs an account | A target job asks for one; deploy the finished app there |
| Docker | The free host doesn't need it | A target job asks for it, or you move to a host that needs a container |
| A guarded SQL tool | Five tested tools answer the main questions | Users keep asking what the tools can't answer |
| Subagents | One agent is enough for this app | As an exercise after version 1 |
| Job titles sorted by AI | DOL's occupation codes cover much of it | The codes prove too coarse |
| React and FastAPI | The chat page doesn't need them | You build a product with user accounts |
| Airflow and Kubernetes | One quarterly job and one small app | Pipelines span systems, or traffic grows |
| A vector database | A few hundred passages fit in DuckDB | You search many thousands |
| Fine-tuning | Tools and prompts come first | Evaluations show a problem they can't fix |
