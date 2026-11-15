---
name: "add-entity"
description: "Add a new tenant-scoped entity (table, RLS, repository, service, router, tests, API client) to the FastAPI backend. Use when adding projects, datasets or any org-owned data."
---

# Add a tenant-scoped entity

Status: v1, checked against the first real entities (projects, datasets, dataset_items in
migrations 0005-0006) on 2026-11-10. The real code wins: copy from `models/project.py`,
`models/dataset.py`, `0005_projects.py`, `0006_datasets.py` and their tests.

Read first: CLAUDE.md, docs/adr/0004-authentication.md ("Тенанты"), docs/journal.md and docs/journal/
(backend rules and lessons). Code lives in `apps/api/src/benchpress_api/`.

## 0. Plan before code
Write a short plan: table columns, parent entity, who may read/create/delete (roles),
endpoints. Wait for approval if anything about permissions is ambiguous.

## 1. Migration (hand-written, self-contained)
- Model first (`models/<entity>.py`, export it from `models/__init__.py`), then
  `uv run alembic -c apps/api/alembic.ini revision --autogenerate -m "<msg>"`; never edit
  existing migrations (`apps/api/migrations/versions/`). `test_models_match_migrations`
  (in pytest) fails if model and migration diverge.
- Table has its OWN `org_id` column, even if a parent has one.
- `UNIQUE (org_id, id)` on every table that can be a parent.
- Child -> parent foreign keys are composite: `(org_id, parent_id) -> parent(org_id, id)`.
- Include `created_by` when ownership matters for permissions
  (`ForeignKey("users.id", ondelete="SET NULL")`, nullable).
- Declare composite FKs as `ForeignKeyConstraint` in `__table_args__`; the naming
  convention makes them `fk_<table>_<first column>_<referred table>`.
- Case-insensitive unique names: `Index("uq_<table>_..._name", ..., text("lower(name)"),
  unique=True)` in the model and `sa.literal_column("lower(name)")` in the migration;
  `alembic check` accepts the pair. Map the violation with `db.violated_constraint(exc)`
  to `NameTaken` (409 `name_taken`).
- In the same migration: `ENABLE` and `FORCE ROW LEVEL SECURITY`, and a policy with
  `USING` and `WITH CHECK` on `org_id = nullif(current_setting('app.org_id', true), '')::uuid`.
  Example to copy: `memberships_tenant` in `0002_tenancy_core.py`. Downgrade drops the
  policies before the table.
- Write the SQL inline in the migration, one explicit statement per table: no shared
  helper and no loop with f-strings. Helpers change and old migrations would change meaning.
- Migrations can be written by hand when the dev stack is down (copy the style of 0005);
  `test_models_match_migrations` then proves they match the models.
- Grants: do NOT add GRANTs. Default privileges from `docker/postgres/init/` already give
  `benchpress_app` SELECT/INSERT/UPDATE/DELETE on every table `benchpress_owner` creates.
  REVOKE what the app must not do (as 0002 does for `alembic_version`). Never grant to PUBLIC.
- Roundtrip upgrade -> downgrade -> upgrade is covered by
  `test_migrations_upgrade_downgrade_roundtrip`; when running migrations by hand, never
  silence their output.

## 2. Code layout (benchpress_api)
- `models/<entity>.py`, `repositories/<entity>.py`, `services/<entity>.py`, `routers/<entity>.py`;
  include the router in `main.py` `create_app`.
- Repository functions take `(session, ctx: OrgContext, ...)` and filter by `ctx.org_id`
  explicitly (see `repositories/organizations.py`); RLS is the second layer, not the only one.
- Handlers use `DbSession` (`db.py`): one transaction per request, committed once on exit.
  Services never call `commit()` (a mid-request commit drops `app.org_id` and hides tenant rows).
- One request holds at most one pooled connection: short auxiliary transactions via
  `SessionFactoryDep` run only before the request transaction touches the DB.
- Domain errors from `errors.py` (mapping to HTTP only in `http_errors.py`); no
  HTTPException in services.
- Input validated with Pydantic; reuse `validation.py`: `DisplayName` (names, no line
  breaks), `Description` (free text with line breaks), `Email`, `ColumnName`.
- Large request bodies (pattern: `routers/datasets.py` `upload_dataset`): take the raw
  `Request` (no pydantic body parameter, or FastAPI reads the body before the deps; a test
  checks `dependant.body_params == []`). Let session, CSRF, `MemberPrecheck` (membership
  in its own short transaction, so no pooled connection is held while the body arrives)
  and the slots (per user `InFlight` + per process `Slots`) run first; then read with a
  size cap and a deadline, parse in a worker thread, check large collections by hand
  stopping at the first problem (never let pydantic collect one error per element), and
  call `org_access.enter_checked` with the same role on the request session before writing
  (membership and role again; tests/test_org_access.py checks every prechecked route).
  Measure peak memory at the limits (ADR-0005) before choosing the slot count. Describe
  the body in OpenAPI with `openapi_extra`.
- Writing test or source files: the tools that write files here turn a typed
  backslash-u escape into the character itself. Build such characters with `chr()` in
  tests, and scan for invisible characters before committing.
- Routes live under `/api/orgs/{org_id}/...` and take `MemberContext` / `AdminContext` /
  `OwnerContext` from `org_access.py` (built on `require_member(Role.X)`); non-members get 404.
  Unsafe methods take `CsrfProtectedSession` (`auth.py`). `tests/test_routes.py` enforces
  both over the route table; an exemption goes in its `CSRF_EXEMPT` with a reason.
- Dangerous actions take `RecentlyAuthenticatedSession`.
- Ownership rule (decision R13): members may delete only rows they created (`created_by`);
  admin/owner may delete any (`services/projects.can_modify`). Confirm the rule for this
  entity, and check cascades: deleting a parent must not let a member delete children
  created by others (projects: 409 `project_has_foreign_datasets`).

## 3. Tests (all run as the app role, never a superuser)
- Use the fixtures in `tests/conftest.py` (`app_sessions`, `client`, `other_client`,
  `world`, ...) and helpers in `tests/world.py` (`World`, `sign_in`, `login`).
- RLS level (pattern: `tests/test_rls_core.py`): no context -> 0 rows; context A sees only A;
  insert/update/delete of B rows with context A fails or affects 0 rows; context does not
  leak between transactions.
- Composite FK: a child with org A and parent in org B cannot be inserted.
- API level: user of org A gets 404 for org B ids; role matrix (member/admin/owner:
  read, create, delete own, delete others -> 200/204/403 as designed).
- `tests/test_rls_coverage.py` must pass without adding the table to `NON_TENANT` (that
  list is only for non-tenant tables). If it fails, fix the migration, not the test.
- Concurrency or counters involved? Test with parallel requests on a tiny pool
  (pattern: `tests/test_concurrency.py`).
- Break-test every guard: break it on a copy, see the test fail, restore from the copy.
  Name the copies uniquely (`/tmp/bk/router_datasets.py`, not `/tmp/datasets.py.bak`):
  `routers/x.py` and `services/x.py` share a basename and once overwrote each other.
- The explicit `org_id` filter in repositories cannot be caught by API tests while RLS
  works (removing it keeps them green); it is checked by review, RLS by its own tests.

## 4. API client
- Regenerate: `pnpm --filter api-client generate` (on this machine `corepack pnpm ...`),
  commit `packages/api-client` in the same commit as the API change. Never edit generated
  files by hand. CI `contract` job fails otherwise.

## 5. Done
Run the backend gate from CLAUDE.md:
`uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest`.
One logical change per commit. Add a short entry to docs/journal/ (one file) if anything
non-obvious happened. Do not merge; the human reviews.
