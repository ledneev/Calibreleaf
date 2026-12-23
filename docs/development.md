# Development and testing

[Quick start](../README.md#quick-start) · [Operations and safeguards](operations.md) · [Architecture decisions](adr/)

Run commands from the repository root in a trusted checkout. Read the [Codex runbook](codex-workflow.md) before trusting local hooks or starting an agent. The project grants the agent local filesystem and network access. Use disposable data and keep credentials out of prompts and logs.

## Toolchain

- Use Node.js 24 as pinned in `.nvmrc` and the pnpm version in [package.json](../package.json). Use `corepack pnpm` on Windows. Use `corepack enable` if you want to invoke pnpm directly.
- [uv](https://docs.astral.sh/uv/) selects Python 3.13 from `.python-version`. Install from the lockfiles with `corepack pnpm install --frozen-lockfile` and `uv sync --locked`. Update lockfiles only through their package managers.
- Start Docker with Compose. The API tests also use Docker through Testcontainers.

## Database isolation

The [local Compose file](../docker-compose.yml) runs PostgreSQL 18 on loopback. The first run uses database `benchpress`, port 5432, API port 8000 and Vite port 5173. Stop if a port belongs to another service. Use a clean shell without inherited database, Compose, worker, provider or dotenv overrides for the [local example](../README.md#quick-start).

1. Inspect the generated project name with `echo "$COMPOSE_PROJECT_NAME"` in Bash or `$env:COMPOSE_PROJECT_NAME` in PowerShell. Use `docker compose ls -a` to include stopped projects. Check containers, networks and volumes for that name before starting. If any exist, choose a new project name. Never attach a test to an existing data volume. [Role initialization](../docker/postgres/init/) runs only for an empty volume.
2. For a custom target, set `POSTGRES_DB` and `POSTGRES_PORT` for Compose first. With the chosen `COMPOSE_PROJECT_NAME`, run `docker compose up -d --wait --wait-timeout 120 postgres`. Verify `docker compose port postgres 5432` and the project labels on the container and volume. A different project name alone does not redirect database clients.
3. If you changed the target, set all three connection URLs below for the processes you start, including CLI and test processes. Use the same database and loopback port with the corresponding role in each URL. Never print the URLs. Do not use the bootstrap superuser for migrations or application work.

| Consumer | Setting | Role |
| --- | --- | --- |
| API and application CLI | `BENCHPRESS_DATABASE_URL` | `benchpress_app` |
| Alembic | `BENCHPRESS_MIGRATIONS_DATABASE_URL` | `benchpress_owner` |
| Worker | `BENCHPRESS_WORKER_DATABASE_URL` | `benchpress_worker` |

Before migrating a custom database or running browser tests, verify the resolved settings and run this query over each intended connection. Require the selected database and role. Both privilege flags must be false. Stop on any mismatch.

```sql
SELECT current_database(), current_user, rolsuper, rolbypassrls
FROM pg_roles
WHERE rolname = current_user
```

Set `BENCHPRESS_ENVIRONMENT=dev` separately in the API and worker terminals. Apply the [migrations](../apps/api/migrations/) to the selected database and verify the revision.

```sh
uv run --locked alembic -c apps/api/alembic.ini upgrade head
uv run --locked alembic -c apps/api/alembic.ini current
```

Create the first owner once and start the three processes as shown in [Quick start](../README.md#quick-start). Always launch the API through `benchpress serve`. The [operator guide](operations.md#startup-and-trust-boundaries) explains proxy handling, production secrets and password input.

## Read the first run

The local `fake` model returns the rendered prompt with an `echo: ` prefix. With the two cities in the README you should see **2 evaluated, 2 passed**. Change one reference in a second dataset to see **2 evaluated, 1 passed**. The answers are saved per row. To try **Stop** during a call, set `BENCHPRESS_RUN_FAKE_DELAY_SECONDS` to a few seconds in the worker terminal before starting it.

For a second example, upload this JSONL file. Use `{{question}}`, a limit of 16 output tokens and **Exact match** on `expected`.

```jsonl
{"question":"Blue","expected":"echo: blue"}
{"question":"Red","expected":"echo: green"}
```

Both calls succeed. Exact match trims and collapses whitespace, normalizes to Unicode NFC and folds case. The first answer passes. Open **Details** on the second row to see the mismatch.

| Metric | Calculation | Here |
| --- | --- | --- |
| Quality | Passed / planned | 50% |
| Coverage | Evaluated / planned | 100% |
| Pass rate | Passed / evaluated | 50% |

All configurations share the same set of up to four checks. Without checks these metrics show N/A. A missing, blank or non-string reference blocks launch. Keep expected columns out of every selected template. **Contains** checks a literal, case-sensitive substring. **Valid JSON** and **JSON Schema** evaluate the entire answer within the [check profile limits](adr/0008-experiments-and-runs.md#3-checks-deterministic).

To shut down, stop the worker, API and web app with Ctrl+C in their terminals. In the original Compose terminal, confirm the project name and use `docker compose stop postgres`. Keep the volume. To resume, restore the same project name, start PostgreSQL and the three processes again, and sign in with the existing owner.

## Compare configurations

Open a matrix from **Experiment History**. Set **Minimum quality** (default 85%) and sort by quality, nominal cost or p50 latency. **Best value** requires a settled comparison with at least two configurations. Eligible configurations have successful calls, complete evaluations and fully measured costs. All ties at the lowest qualifying cost win. The prompt version filter only changes which rows you see. **View rows** opens the answers and check outcomes. See [eligibility and sampling](adr/0008-experiments-and-runs.md#4-entities-statuses-and-job-granularity).

The local echo run is simulated and cannot win. The [comparison screenshot](assets/screenshots/comparison.png) comes from the separate offline financial suite with synthetic prices.

## Checks before a pull request

Use a running Docker engine for Python tests. Run both sets of hook tests when changing the adapter or Git exclusions. On Windows, make Git Bash available for the shell hooks.

```sh
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv run pytest .claude/hooks
uv run pytest .codex/hooks
```

Use `corepack pnpm turbo run lint typecheck test` for the workspace. The individual checks below include the web production build and its head validation.

```sh
corepack pnpm --filter web lint
corepack pnpm --filter web typecheck
corepack pnpm --filter web test
corepack pnpm --filter web build
corepack pnpm --filter api-client lint
corepack pnpm --filter api-client typecheck
```

Regenerate the [OpenAPI contract and client](adr/0002-openapi-contract.md) after API changes. Never edit generated output by hand. Verify the committed result in a clean checkout. The final command must produce no output.

```sh
corepack pnpm --filter api-client generate
git status --porcelain -- packages/api-client
```

See the [frontend rules](frontend-rules.md) and [CI workflow](../.github/workflows/ci.yml) for the corresponding checks.

## Offline browser tests

Use synthetic accounts and a fresh, migrated, [isolated database](#database-isolation) for each suite. Ensure no other worker consumes its queue. If the queue is in use, choose a fresh Compose project and port. Playwright starts its own servers and workers. Run the suites sequentially after resource-intensive checks. The default preview and API ports are 4173 and 8000. Override them with `BENCHPRESS_E2E_WEB_PORT` and `BENCHPRESS_WEB_API_PORT` if needed.

1. Install the pinned Chromium browser with `corepack pnpm --filter web exec playwright install chromium`. CI uses `--with-deps chromium` to install system libraries too.
2. Run `corepack pnpm --filter web e2e` on the disposable smoke database. This includes the provider key flow with a local substitute for the provider.
3. Switch to a separate Compose project and loopback port. Set `POSTGRES_DB=benchpress_financial_e2e` and point all three role URLs explicitly at that database on `127.0.0.1`. Verify and migrate the target before running `corepack pnpm --filter web e2e:financial`. Follow the [isolated CI setup](../.github/workflows/ci.yml). Keep provider activation off and never supply a real key.

The financial suite checks individual positions and ledger entries against fixed expectations, including a partial stop, a control without checks and a change of winner between 60% and 61%. Run `uv run pytest apps/api/tests/worker/test_financial_execution.py` for the worker scenario with encrypted disposable credentials and a synthetic tariff.

Treat traces and reports as sensitive. A smoke failure trace can contain a password or invitation link in plain text. Keep them out of source control and use only throwaway data. See the [Codex runbook](codex-workflow.md#independent-review) for browser and review boundaries.

## Optional PostgreSQL benchmark

Set `BENCHPRESS_TEST_MATRIX_PERF=1` for this command only.

```sh
uv run pytest -sv apps/api/tests/test_evaluation_performance.py -k checked_results_plan
```

The benchmark loads 4 × 5,000 and 12 × 1,666 results with four checks each. Each page has three warmups and twenty measured reads. The Results p95 target is below two seconds.
