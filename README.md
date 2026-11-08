# BenchPress

A multi-tenant platform for evaluating LLM features: upload datasets and quality criteria,
run N models x M prompts in the background, and compare quality, cost and latency to pick
the cheapest model that passes your tests.

## Requirements
- Node 24 (see `.nvmrc`) with corepack (`corepack enable`) for pnpm
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 from `.python-version`)
- Docker with Compose

## Quick start
```sh
pnpm install
uv sync
docker compose up -d
uv run uvicorn benchpress_api.main:app --reload   # http://localhost:8000/health
pnpm --filter web dev                              # http://localhost:5173
```

## Checks
```sh
uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest
pnpm turbo run lint typecheck test
```

## Layout
- `apps/web` — React + Vite + TypeScript
- `apps/api` — FastAPI
- `docs/adr` — architecture decision records
- `docs/journal.md` — AI-assisted development log
