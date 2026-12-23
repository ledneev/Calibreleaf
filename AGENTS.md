# Calibreleaf

Calibreleaf (formerly BenchPress) is a multi-tenant platform for comparing LLM quality, cost, and latency. React and Vite live in `apps/web`, FastAPI and Alembic in `apps/api`, and the OpenAPI client in `packages/api-client`.

## Working agreement

- Reply in Russian. Write code, comments, commit messages, and repository docs in English. Write development journal entries and handoff reports in Russian.
- Before multi-file implementation, give the user a short plan with a user-visible outcome, evidence, and any material tradeoffs. Run the relevant independent plan review before approval. An approved plan authorizes routine edits, migrations, dependency updates, generation, Docker, tests, commits, branch pushes, and PR publication. Obtain the owner's explicit approval for merge, destructive operations, changes to product security policy, and any new dependency outside the approved plan. Name new dependencies in the plan.
- Keep commits focused and stage explicit paths. Work in a dedicated checkout when other sessions are active. Keep local reports in `.codex-reports/YYYY-MM-DD-<topic>.md` and link them in the chat. Log significant decisions in `docs/journal/`.
- Load `ship-gate` before planning and review. Use `plan-reviewer` for implementation plans, `docs-fact-checker` for material third-party claims, `security-reviewer` for security-sensitive PRs, `rls-migration-reviewer` for schema and privilege changes, and `ui-reviewer` for frontend PRs. Run them as independent subagents with the evidence and read-only instructions in [the Codex runbook](docs/codex-workflow.md).
- Read `docs/adr/0006-frontend-architecture.md` and `docs/frontend-rules.md` before editing web. Read the relevant ADRs before changing backend behavior. Validate external inputs and keep secrets, full prompts, and datasets out of logs.
- Protect `.env` files, tool configuration, and credentials. Change lockfiles through their package manager. Add a new migration when the old migration is on `origin/main`. Regenerate OpenAPI and the client after API changes.
- Every new tenant table ships with `ENABLE` and `FORCE ROW LEVEL SECURITY`. Filter tenant queries by organization. Test endpoints against PostgreSQL as the app role; use the worker role for its own access checks.

## Verification

- Use Node 24, `corepack pnpm` on Windows, and `uv sync --locked` from the root. Run `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, and `uv run pytest` for Python.
- Run web lint, typecheck, test, and build. Run the matching api-client lint and typecheck. Generate the contract with `pnpm --filter api-client generate` and verify that the committed output matches.
- Use `benchpress serve` for the API and apply Alembic migrations to a selected database. Use the existing Playwright e2e smoke with test data. See [Quick start](README.md#quick-start), [development](docs/development.md), [operations](docs/operations.md) and the [runbook](docs/codex-workflow.md) for local service setup.
- Show the actual demo or checks for the requested outcome. State the result, affected files, and limits of verification. Keep `docs/journal/` entries separate for parallel work.
