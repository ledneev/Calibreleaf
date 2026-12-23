# <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/calibreleaf-logo-dark.svg"><img src="docs/assets/brand/calibreleaf-logo-light.svg" alt="Calibreleaf" width="260"></picture>

Compare models and prompt versions on the same dataset. See which configurations meet your quality threshold, what they cost at the configured rates, and how long successful calls took.

A cheaper model may fail more examples. A change to a prompt may fix one case and break another. Calibreleaf applies the same checks to every configuration and lets you inspect the answers behind each score.

The default setup offers only the local `fake` echo model. The comparison below uses two simulated models and synthetic prices.

[Quick start](#quick-start) · [Development](docs/development.md) · [Operations](docs/operations.md) · [Architecture decisions](docs/adr/)

## Compare results

![Four configurations sorted by quality. One clears the selected threshold and earns Best value.](docs/assets/screenshots/comparison.png)

*Both models ran two prompt versions on the same 50 examples. Only `offline-1` with prompt v1 cleared the 55% minimum, passing 30 of 50.*

Set **Minimum quality** and compare coverage, nominal cost and p50 latency. **Best value** marks every eligible configuration tied for the lowest measured nominal cost at or above the threshold. Incomplete evaluations cannot win. Use **View rows** to investigate failures.

## Prepare an experiment

1. Upload a JSON array or a JSON Lines file to a project. Each object represents one example.
2. Select models and saved prompt versions. Review which dataset fields each version uses. If a version needs verification, use **Open**. Confirm intentional literal double braces before launching.
3. Choose up to four checks. **Exact match**, **Contains**, **Valid JSON** and **JSON Schema** apply across the experiment. Without checks, quality is shown as N/A.
4. Start the run. Work continues in the background. Stop a run in progress or revisit it through experiment history.

![Prompt inputs for two saved versions. Only version two needs confirmation to send literal braces.](docs/assets/screenshots/prompt-inputs.png)

## How it works

The web app calls FastAPI through a generated TypeScript client. PostgreSQL stores project data and queues jobs. A Python worker runs each configuration, checks answers and records results. Application checks and PostgreSQL row-level security enforce organization boundaries.

| Component | Technology |
| --- | --- |
| [Web](apps/web/) | React, TypeScript, Vite, TanStack Query, Tailwind CSS |
| [API](apps/api/) and [worker](apps/worker/) | Python 3.13, FastAPI, SQLAlchemy, asyncpg, Alembic |
| [Database](docker/postgres/init/) and [client](packages/api-client/) | PostgreSQL 18, OpenAPI, Orval |
| Development and testing | uv, Node.js 24, pnpm, Turborepo, Docker Compose, pytest, Testcontainers, Vitest, Playwright |

## Quick start

Run a two-row experiment with the local echo model. You do not need a provider key. The CLI is still called `benchpress`, and some interface labels and settings retain the earlier BenchPress name.

Use a clean, trusted checkout with **Node.js 24 and Corepack**, [uv](https://docs.astral.sh/uv/) and **Docker Compose** with Docker running. uv selects Python 3.13. Start in the repository root with ports 5432, 8000 and 5173 free. Use a fresh project name and the local defaults. If you have existing database settings or services, follow [database isolation](docs/development.md#database-isolation) first.

### 1. Start PostgreSQL and the API

There is no public sign-up. The first owner is created once per database. Run one line at a time. Before starting PostgreSQL, [check that the generated project name is unused](docs/development.md#database-isolation) and keep it for later. Enter a new local password when prompted. Stop if a command fails.

<details open>
<summary>Bash</summary>

```bash
corepack pnpm install --frozen-lockfile
uv sync --locked
export COMPOSE_PROJECT_NAME="calibreleaf-demo-$RANDOM"
docker compose up -d --wait --wait-timeout 120 postgres
export BENCHPRESS_ENVIRONMENT=dev
uv run --locked alembic -c apps/api/alembic.ini upgrade head
uv run --locked benchpress create-owner --email owner@example.com --org-name Demo
uv run --locked benchpress serve --reload
```

</details>

<details>
<summary>PowerShell</summary>

```powershell
corepack pnpm install --frozen-lockfile
uv sync --locked
$env:COMPOSE_PROJECT_NAME = "calibreleaf-demo-$(Get-Random)"
docker compose up -d --wait --wait-timeout 120 postgres
$env:BENCHPRESS_ENVIRONMENT = "dev"
uv run --locked alembic -c apps/api/alembic.ini upgrade head
uv run --locked benchpress create-owner --email owner@example.com --org-name Demo
uv run --locked benchpress serve --reload
```

</details>

Keep this terminal open. Check [API health](http://127.0.0.1:8000/health) for `{"status":"ok"}`.

### 2. Start the worker

In a second terminal at the repository root, choose the block for your shell.

<details open>
<summary>Bash</summary>

```bash
export BENCHPRESS_ENVIRONMENT=dev
uv run --locked --package benchpress-worker benchpress-worker
```

</details>

<details>
<summary>PowerShell</summary>

```powershell
$env:BENCHPRESS_ENVIRONMENT = "dev"
uv run --locked --package benchpress-worker benchpress-worker
```

</details>

### 3. Start the web app

In a third terminal at the repository root, run the same command in either shell.

```sh
corepack pnpm --filter web dev
```

Sign in at [localhost:5173](http://localhost:5173) with `owner@example.com` and the password you just set.

### 4. Check two answers

Create a project. Save these two lines as `cities.jsonl` in UTF-8 and upload the file as a dataset.

```jsonl
{"question":"Oslo","expected":"echo: Oslo"}
{"question":"Lima","expected":"echo: Lima"}
```

Open the dataset. With **fake** selected, enter `{{question}}` as the prompt, set **Max output tokens** to 16, then choose **Add check** → **Exact match** and select `expected` as the expected column. Select **Run**.

Both rows should pass. To see a mismatch, change only the second expected answer in a new file, upload it as a second dataset and repeat the run. [Read the results and stop the local services](docs/development.md#read-the-first-run).

## Current status

- **Implemented.** Project datasets, immutable prompt versions, background runs, deterministic checks, comparison, experiment history, organization keys and nominal budgets.
- **Offline verification.** The [financial browser suite](docs/development.md#offline-browser-tests) runs against simulated provider responses. Internal nominal amounts can differ from provider invoices.
- **Future work.** Availability of live models requires separate catalog review and deployment approval. The Groq adapter is implemented. Launches are disabled by default, and the [bundled price snapshot](apps/api/src/benchpress_api/providers/prices.json) has no active models.

## Documentation

- [Development and testing](docs/development.md) · [Operations and safeguards](docs/operations.md)
- [OpenAPI contract](docs/adr/0002-openapi-contract.md) · [Job queue](docs/adr/0003-background-jobs.md) · [Authentication and tenant isolation](docs/adr/0004-authentication.md)
- [Frontend architecture](docs/adr/0006-frontend-architecture.md) · [Experiments and runs](docs/adr/0008-experiments-and-runs.md) · [Frontend rules](docs/frontend-rules.md)
- [Working with Codex](docs/codex-workflow.md) · [Engineering journal in Russian](docs/journal/) · [Journal archive](docs/journal.md)
