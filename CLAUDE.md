# <BenchPress>

A multi-tenant platform for evaluating LLM features: users upload datasets and quality criteria,
the platform runs N models x M prompts in the background and reports quality / cost / latency,
so they can pick the cheapest model that passes their tests.

## Working agreement
- Reply to the user in Russian. Code, comments, commit messages, docs in the repo: English.
- Plan first, then code. For any task larger than ~1 file, write a short plan and wait for approval.
- Work in small steps. One logical change per commit. Never mix refactoring with features.
- Never mark a task done while tests, lint or type checks fail.
- If a requirement is ambiguous, ask. Do not invent product behaviour.
- Do not add dependencies without asking. Prefer what is already in the stack below.
- Do not touch: `.env*`, existing migrations (add new ones), CI secrets, lockfiles by hand.

## Stack (fixed, see docs/adr/)
- Monorepo: pnpm workspaces + Turborepo (JS/TS), uv (Python)
- Frontend (`apps/web`): React + Vite + TypeScript (strict), TanStack Query, Tailwind + shadcn/ui
- Backend (`apps/api`): FastAPI + Pydantic v2, SQLAlchemy 2 (async) + Alembic, PostgreSQL
- Workers (`apps/worker`): arq + Redis (decision to be re-checked against docs in ADR-0003)
- Contract: OpenAPI from FastAPI -> generated TS client in `packages/api-client`
- Tests: pytest + Testcontainers (backend), Vitest (frontend), Playwright (e2e)
- Lint/types: Ruff + pyright (Python), ESLint + Prettier + tsc (TS)
- Infra: Docker Compose locally, GitHub Actions CI, deploy target decided in a later ADR

## Repository layout
```
apps/web        React app
apps/api        FastAPI app
apps/worker     background workers
packages/api-client   generated TS client (never edit by hand)
docs/adr        architecture decision records
docs/journal.md AI-assisted development log
```

## Commands (fill in as the scaffolding is created)
- Install: `pnpm install` and `uv sync`
- Dev stack: `docker compose up -d` (Postgres 18, Redis 8), then:
  - API: `uv run uvicorn benchpress_api.main:app --reload` (health: `GET /health`)
  - Web: `pnpm --filter web dev`
- Backend tests: `uv run pytest`
- Backend lint/types: `uv run ruff check . && uv run ruff format --check . && uv run pyright`
- Frontend tests: `pnpm --filter web test`
- Frontend lint/types: `pnpm --filter web lint && pnpm --filter web typecheck`
- All TS checks at once (same as CI): `pnpm turbo run lint typecheck test`
- Regenerate API client: `pnpm --filter api-client generate` (package not created yet, see ADR-0002)
- All Python commands run from the repo root (uv workspace); `apps/api` is a workspace member.

## Conventions
- API changes: update Pydantic schemas first, regenerate the client, then the UI.
- Every endpoint has an integration test against a real Postgres (Testcontainers), no DB mocks.
- Every tenant-scoped query filters by organization id. Missing filter = bug.
- Every new tenant-scoped table ships in the same migration as its RLS policy
  (`ENABLE` + `FORCE ROW LEVEL SECURITY`), see ADR-0004.
- Tests connect to the database as the `benchpress_app` role, never as a superuser
  or table owner: those bypass RLS and would hide isolation bugs.
- User-provided provider API keys are encrypted at rest and never logged or returned by the API.
- All external input is validated with Pydantic / Zod. No raw SQL string building.
- Errors: typed domain errors in the service layer, mapped to HTTP in one place.
- Log with structured logging, no secrets, no full prompts/datasets in logs.

## Definition of done
1. Tests for the new behaviour exist and pass.
2. Lint and type checks pass in every touched app.
3. The author can explain every changed part. If not, simplify it.
4. A 3-5 line entry in `docs/journal.md` when something non-obvious happened with the AI agent.
