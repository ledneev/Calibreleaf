# BenchPress

A multi-tenant platform for evaluating LLM features: upload datasets and quality criteria,
run N models x M prompts in the background, and compare quality, cost and latency to pick
the cheapest model that passes your tests.

## Requirements
- Node 24 (see `.nvmrc`) with corepack (`corepack enable`) for pnpm
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 from `.python-version`)
- Docker with Compose (also needed for backend tests: Testcontainers)

## Quick start
```sh
pnpm install
uv sync
docker compose up -d
uv run alembic -c apps/api/alembic.ini upgrade head
export BENCHPRESS_ENVIRONMENT=dev   # required; PowerShell: $env:BENCHPRESS_ENVIRONMENT="dev"
uv run benchpress create-owner --email you@example.com --org-name Acme
                                    # first organization and its owner; prompts for a password
uv run benchpress serve --reload    # http://localhost:8000/health
pnpm --filter web dev               # http://localhost:5173
```

Run the dev worker in a separate terminal after applying migrations:

```sh
export BENCHPRESS_ENVIRONMENT=dev
uv run --locked --package benchpress-worker benchpress-worker
```

Open a dataset, enter a prompt such as `{{question}}` for a column named `question`,
and select **Run**. The `fake` model echoes the rendered prompt and saves each result.
Set `BENCHPRESS_RUN_FAKE_DELAY_SECONDS` before starting the worker to try Stop during
a call. The worker uses `BENCHPRESS_WORKER_DATABASE_URL` and the `benchpress_worker`
database role. The default local password and the fake model are restricted to development.
Playwright starts its own workers for the smoke test. Use a disposable database without
other workers consuming its queue.

`BENCHPRESS_ENVIRONMENT=prod` additionally requires `BENCHPRESS_CSRF_SECRET`,
`BENCHPRESS_RATE_LIMIT_KEY_SECRET` (random, 32+ chars) and an `https://`
`BENCHPRESS_ALLOWED_ORIGIN`, and the KEK settings described below. The app refuses to start
if required settings are missing. Run the API with
`benchpress serve` in every environment, never plain `uvicorn`: it turns off uvicorn's own
proxy-header handling, and the app applies `X-Forwarded-For` itself from
`BENCHPRESS_FORWARDED_ALLOW_IPS` (ADR-0004).

Dataset uploads (product limit): at most `BENCHPRESS_DATASET_MAX_CONCURRENT_UPLOADS`
per API process (default 2), one at a time per user, and per organization at most
max(1, slots - 1), configurable with `BENCHPRESS_DATASET_MAX_CONCURRENT_UPLOADS_PER_ORG`.
With the defaults, while one member of an organization uploads, a second member of the
same organization gets 503 `uploads_busy` and retries; other organizations are not
affected. An upload body must arrive within 60 s.

Memory: give each API process a limit of 1.5 GiB (two concurrent worst-case dataset
uploads plus password hashing; measured in ADR-0005).

There is no sign-up: the first account is created on the server with `create-owner`
(the password is never accepted in argv; `--password-stdin` reads it from stdin for
scripts). An e-mail that already has an account is an error and nothing is changed.

## Groq keys and KEK rotation

In the organization navigation, open **Provider keys**. Owners and admins can add,
replace, and remove the organization's Groq key after confirming their password when
required. Members can see its status and when it was last used. A save checks Groq's
models endpoint. A temporary provider failure stores the key as **Unverified**. A refusal
leaves any existing key in place. The dev-only fake model works independently of these keys.

In production, set `BENCHPRESS_KEK_CURRENT_VERSION` to a positive integer and provide
`BENCHPRESS_KEK_<version>` for that version. Each KEK is an independent 32-byte random
value in standard base64. Inject KEKs through the operating environment's secret mechanism.
Development uses a local-only fallback when no KEK settings are supplied. Keep KEK values
out of shell history, logs, source control, and CI artifacts.

To rotate a KEK:

1. Generate a new value with a new, higher version. Load both versions into all readers
   before making the new version current. Drain writers and CLI processes still using a
   previous current version. Keep old database restores offline while validating rotation.
2. On the target database, obtain the full inventory of organization IDs with
   `SELECT id FROM organizations ORDER BY id` in a read-only session under an existing
   authorized DBA role with full visibility. Use the same database for the CLI. The CLI
   connects as `benchpress_app` and acts in one named tenant at a time.
3. For each organization run `uv run benchpress rewrap-keys --org-id <uuid>` with the
   new version current and the historical versions still loaded. Re-running after interruption
   skips rows already at the target. Require the expected target, exit zero, and zero
   `remaining_non_current`, `unreadable`, and `failed` for every organization.
4. Re-read the organization inventory. Process new IDs and confirm that disappearing IDs
   were deleted with their keys. Verify backup restore with the corresponding KEKs.
   Removing a historical KEK from active processes is a separate operator decision
   after the complete reconciliation. Retain the versions needed by backups.

A binary rollback can keep migration `0011` in place. Downgrading it deletes provider keys
and their audit history. Use the owner's authorization and a verified recovery path before
a downgrade with BYOK data.

### Price snapshots

The Groq adapter and pricing tools are available for offline verification. Groq remains
unavailable in the run catalog. The packaged snapshot has no live price entries. The
test fixture in `apps/api/tests/fixtures/prices-synthetic.json` contains synthetic prices.

With an approved provider session and a snapshot listing the models to compare, run
`uv run benchpress prices check groq --snapshot <path>` to compare token rates. The command
exits with status 1 when a selected model is missing or its price differs.
`uv run benchpress prices pull groq --snapshot <path>` prints a candidate JSON snapshot to
stdout. Updated rates include the models endpoint and the UTC date they were fetched.
Verify them against the provider's model documentation before committing the candidate
as a new snapshot. Model metadata and activation are maintained separately from this
comparison. These are manual commands that use the models endpoint. Supply a key via
`GROQ_API_KEY` in a temporary process environment or enter it at the no-echo prompt.

## Checks
```sh
uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest
pnpm turbo run lint typecheck test
pnpm --filter api-client generate && git status --porcelain -- packages/api-client  # must be empty
```

## Layout
- `apps/web` — React + Vite + TypeScript
- `apps/api` — FastAPI, SQLAlchemy (async), Alembic migrations in `apps/api/migrations`
- `apps/worker` — PostgreSQL queue worker and dev-only fake model
- `packages/api-client` — TS client generated from the OpenAPI schema (never edit by hand)
- `docker/postgres/init` — owner, app and worker database roles
- `docs/adr` — architecture decision records
- `docs/journal.md` — AI-assisted development log

### Deterministic answer checks

On a dataset, select saved prompt versions and models. The same optional checks apply to
every configuration. For a local example upload these two JSONL rows, use `{{question}}`
with the fake echo model and add **Exact match** on `expected`.

```jsonl
{"question":"Blue","expected":"echo: blue"}
{"question":"Red","expected":"echo: green"}
```

With the output limit set to 16 both calls succeed. One row passes, so quality is 50%,
coverage is 100% and pass rate is 50%. Open **Details** for the second row to see the
mismatch. Without checks these metrics show N/A. A missing, blank or non-string reference
blocks the run. Keep expected columns out of every selected template. **Contains** checks
a literal, case-sensitive substring. JSON checks use the complete response, subject to the
[profile limits](docs/adr/0008-experiments-and-runs.md#3-checks-deterministic).

Deploy the 0015 migration with compatible API, worker and web builds after draining the
old processes. Disable new launches while switching versions. Downgrade refuses to discard
checked runs. Keep 0015 and roll forward if any exist. The offline Chromium scenario uses
a dedicated loopback `benchpress_financial_e2e` database and synthetic credentials only.
Use the isolated setup in [CI](.github/workflows/ci.yml) and run
`pnpm --filter web e2e:financial`. It checks every position and ledger entry against
fixed expectations, including a partial Stop and a control without checks.

### Compare configurations

Open a matrix from Experiment History. Set Minimum quality (default 85%) and sort by
quality, nominal cost or p50. Best value marks every lowest measured nominal cost among
fully evaluated configurations meeting the threshold in this experiment. A prompt
version filter only changes which rows are visible. Use View rows to inspect individual
answers and check outcomes. See [eligibility and sampling](docs/adr/0008-experiments-and-runs.md#4-entities-statuses-and-job-granularity).

The offline financial suite also checks a change of winner between 60% and 61%.
For the separate PostgreSQL read benchmark, set `BENCHPRESS_TEST_MATRIX_PERF=1` for
`uv run pytest -sv apps/api/tests/test_evaluation_performance.py -k checked_results_plan`
only. This loads 4 × 5,000 and 12 × 1,666 results with four checks each. Each page has
three warmups and twenty measured reads. The Results p95 target is below two seconds.

### Nominal experiment budgets

Members can preview the entire priced matrix at the project's `experiments/estimate` endpoint
and read the organization's `budget` endpoint. An owner or admin sets an absolute USD pool
with a recently authenticated session and a unique operation UUID. Monetary amounts travel
as decimal strings. The results API distinguishes observed usage, estimated cost for a
possibly processed call, and a confirmed zero-cost outcome. Deleting a closed project keeps
its accounting history.

Groq launch defaults to disabled. The packaged price table has no active models. A deployment
also requires an explicitly approved Free organization, key ID and revision. A key replacement
requires a new approval. Keep activation off during binary rollback, drain with a compatible
worker, reconcile outstanding reservations and retain migration 0012 wherever financial data
exists. The offline demo runs with disposable encrypted credentials and a synthetic tariff:

```sh
uv run pytest apps/api/tests/worker/test_financial_execution.py
```
