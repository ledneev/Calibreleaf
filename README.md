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
`BENCHPRESS_ALLOWED_ORIGIN`; the app refuses to start otherwise. Run the API with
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
