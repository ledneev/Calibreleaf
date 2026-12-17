# ADR-0003: Background jobs

Status: accepted 2026-11-23, revision 7 (replaces the provisional choice of arq + Redis;
the human chose option D on 2026-11-19)
Date: 2026-11-08; revision 2026-11-19 (facts checked on this date, sources in brackets)

## Context
An experiment run (N models x M prompts over a dataset) is long, I/O-bound work against
external APIs (ADR-0008). It needs a queue, retries with our own policy, cancellation, a limit
on concurrency per organization and run statuses. The original version of this ADR chose arq +
Redis provisionally and asked to re-check it before implementing; this revision does that.

What the project already has (from `pyproject.toml` and `uv.lock`, 2026-11-19): Python 3.13
(3.13.18 locally), SQLAlchemy 2.1.8 (async), asyncpg 0.32.0 (the only database driver),
Pydantic 2.14.3, Alembic 1.20.1, anyio 4.16.0. Every tenant-scoped table has `ENABLE` and
`FORCE ROW LEVEL SECURITY`; the application connects as `benchpress_app` (no `BYPASSRLS`), the
tables are owned by `benchpress_owner`, and Alembic owns the schema (ADR-0004). Redis is in
`docker-compose.yml` but nothing uses it: no Python code, test, CI job or locked dependency
refers to it; the sign-in rate limit is in Postgres (`login_attempts`, ADR-0004).

## Criteria (applied to every candidate)
1. Works under `FORCE ROW LEVEL SECURITY` without `BYPASSRLS` (ADR-0004).
2. Transactional enqueue: the job is created in the same transaction as the experiment, so
   there is never an experiment without its job or a job without its experiment.
3. Native asyncio. A synchronous worker means a second driver or a thread pool next to
   asyncpg; its cost is counted.
4. Idempotency and retries under our control (ADR-0008: a blind retry of a provider call can
   be paid twice).
5. Cancellation of a running experiment.
6. A concurrency limit per organization (one organization must not take all workers).
7. Dependency weight and supply chain.
8. Development on Windows (the maintainer's machine).
9. Schema ownership: Alembic owns the schema; the RLS coverage test checks every table.

## What was verified
- **arq 0.28.0** (2026-04-16) [1]: the maintainers put it in "Maintenance only mode" on
  2025-10-18: "the pydantic team and I don't have time right now to put significant effort into
  arq"; critical security fixes only, "don't expect work on new fixes" [2]. It requires
  `redis[hiredis]<6,>=4.2.0` [1].
- **procrastinate 3.12.0** (2026-11-19) [3][4], a Postgres-backed queue, active (releases every
  1-2 months in 2026 [4]). It requires psycopg (`psycopg[pool]`) and offers psycopg 3, aiopg
  and psycopg2 connectors; asyncpg is not among them [3][5]. Its schema is shipped as pure-SQL
  migration scripts, also wrapped as Alembic revisions prefixed `procrastinate_`; each runs in
  its own transaction because some migrations add enum values [6]. The SQLAlchemy connector is
  synchronous (psycopg2) and for deferring only [5]. Its 3.12.0 schema creates four tables
  (`procrastinate_jobs`, `_workers`, `_periodic_defers`, `_events`), four types, about 18
  functions and 7 triggers, and no `SECURITY DEFINER` function [12] (read through a summarizing
  tool; to re-grep before relying on it).
- **Dramatiq 2.2.1** (2026-09-02) [7], mature (5.3k stars, 45 open issues on 2026-11-19 [8]).
  Its extras are RabbitMQ (`pika`) and Redis (`redis<9.0,>=4.0`) [7]; no Postgres broker is
  listed. Async actors exist since 1.15.0 through `dramatiq.middleware.AsyncIO()`: one thread
  per worker process runs an event loop for async actors, and each worker thread waits for its
  actor's result, so concurrency is capped by the thread count (8 by default) [13].
- **Taskiq 0.13.0** (2026-09-26) [9], asyncio-native, classifier "Development Status :: 3 -
  Alpha" [9]. The project maintains Redis, RabbitMQ, NATS, SQS and Kafka brokers [14]. Postgres
  brokers are third-party: `taskiq-postgres` 0.9.1 (2026-09-28, compatible with taskiq 0.13,
  asyncpg among its drivers) [15]; `taskiq-postgresql` 0.4.1 pins taskiq <= 0.12.6 [16]. The
  asyncpg broker of `taskiq-postgres` sends a job from its own connection pool, so it cannot
  enqueue in the caller's transaction [17].
- **Postgres RLS** [10]: superusers and `BYPASSRLS` roles always bypass policies; the owner
  bypasses them unless `FORCE ROW LEVEL SECURITY` is set; policies can be restricted to roles
  (`TO role`); "security-definer functions can be used to access data not available to the
  calling user". A new function grants `EXECUTE` to `PUBLIC` by default; a `SECURITY DEFINER`
  function must set a `search_path` that ends with `pg_temp` [11]. Permissive policies that
  apply to a query combine with `OR`; rows locked with `SELECT ... FOR UPDATE` must pass both
  the `SELECT` and the `UPDATE` policies' `USING`, so `FOR UPDATE SKIP LOCKED` on an RLS table
  needs both [18].
- Referential integrity and RLS: "Referential integrity checks, such as unique or primary key
  constraints and foreign key references, always bypass row security to ensure that data
  integrity is maintained. Care must be taken when developing schemas and row level policies
  to avoid 'covert channel' leaks of information through such referential integrity checks"
  [10]. So a foreign key from `job_queue` to a tenant table works under the restricted grants;
  the covert channel is that an insert failing on a foreign key or a unique key tells the
  inserter that a row exists in another organization — harmless for `job_queue` because its
  ids are random UUIDs generated by the application, and the same rule as ADR-0004's
  composite keys.
- **Experiment, 2026-11-19**, `postgres:18-alpine` (18.6) in a container limited to 256 MiB
  (it used 41 MiB), roles shaped like ours: `owner_r` owns the tables, `app_r` and `worker_r`
  are `NOSUPERUSER NOBYPASSRLS`; a `jobs` table with `ENABLE` + `FORCE` and the tenant policy;
  one job in each of two organizations. Script: kept with the research report.
  - A `SECURITY DEFINER` claim function owned by the table owner returns **no rows**: under
    `FORCE` the owner is filtered like everyone else, and without `app.org_id` the policy
    shows nothing.
  - The same function claims a job once a policy `TO owner_r USING (true)` is added. That
    policy removes isolation on this table for the migrations role.
  - With `search_path = public, pg_temp`, a temporary table named `jobs` created by the caller
    does not hijack the function (the real job was claimed). `worker_r` could create the temp
    table: by default `TEMP` on the database is granted to `PUBLIC`.
  - A role-specific policy `FOR SELECT TO worker_r USING (true)` (plus one for `UPDATE`) lets
    the worker see every organization's jobs while `app_r` still sees none without a context.
    Permissive policies combine with `OR`, so the worker sees other organizations' rows of
    that table even with `app.org_id` set.
  - A table without RLS that holds only `(id, org_id, state)` lets the worker claim across
    organizations with `FOR UPDATE SKIP LOCKED`; with the grants used in the experiment
    `app_r` also saw every organization's rows of it.

## Options
A. **arq + Redis** (the provisional choice). Rejected: maintenance only [2], `redis<6` pin [1],
   no transactional enqueue (the job goes to Redis, the experiment to Postgres: a crash
   between the two leaves one without the other, so an outbox table would be needed anyway).

B. **procrastinate.** Rejected for now, at this cost:
   - a second driver: psycopg 3 next to asyncpg [3][5]. Enqueueing in the experiment's
     transaction needs the same connection, so either the whole application moves to psycopg
     (asyncpg is assumed in `db.py` and the tests) or the enqueue is not transactional;
   - its own schema (tables, functions, enums, triggers) from its migration scripts [6]:
     Alembic can apply them through its revisions, but our autogenerate and the
     `test_models_match_migrations` check must exclude them, and the RLS coverage test must
     list its tables as exceptions; its functions are not reviewed by us under ADR-0004's rule
     for `SECURITY DEFINER` (needs docs check whether it has any);
   - RLS: its tables are not tenant-scoped, so the same design question as option D remains,
     with less control over the SQL.
   Worth revisiting if the application ever moves to psycopg 3.

C. **Dramatiq or Taskiq.** Rejected: Dramatiq needs Redis or RabbitMQ and an outbox table for
   transactional enqueue; its async actors work, but bound to worker threads [13]. Taskiq is
   alpha [9]; its Postgres broker (`taskiq-postgres`) avoids Redis but enqueues from its own
   pool, so an outbox is needed there too [17].

D. **Our own queue table in Postgres, claimed with `FOR UPDATE SKIP LOCKED`** (recommended).
   No new dependency; the job row is inserted in the experiment's transaction through the
   same asyncpg session; Alembic owns the table; the SQL is ours and reviewed like the rest.
   Cost: we write and test the queue (claim, lease and heartbeat, retry with backoff,
   cancellation, the per-organization limit, cleanup), estimated at a few hundred lines plus
   tests; no ready dashboard.

### How the worker claims jobs under RLS (option D)
| | Variant | Verdict |
|---|---|---|
| 1 | A tenant-scoped `jobs` table under `FORCE`, the worker as `benchpress_app` | Impossible: without `app.org_id` the worker sees nothing (experiment) |
| 2 | A tenant-scoped table holding job data plus policies `TO benchpress_worker USING (true)` | Works, but the worker sees every organization's rows of that table even inside a tenant context (permissive `OR`), and it breaks the rule that policies filter by organization; acceptable only for a table without tenant data, which is variant 5 |
| 3 | A queue table without RLS, grants per role | The API (or a bug or an injection in it) can insert a job for any `org_id` and use up another organization's slots (rls-migration-reviewer, MEDIUM-3) |
| 4 | `SECURITY DEFINER claim_next_job()` owned by `benchpress_owner` | Needs a policy `TO benchpress_owner USING (true)` on the queue (experiment), the same rule break, plus the function rules of ADR-0004; more moving parts than 5 |
| 5 | A `job_queue` table with no tenant data, `ENABLE` + `FORCE` RLS: the app may only insert rows of its own `app.org_id`; worker policies `TO benchpress_worker` | **Recommended** |

Variant 5 in detail:
- **Minimal scope** (the human, 2026-11-19): one job kind (run one experiment cell,
  ADR-0008), one worker process, no general-purpose queue. `job_queue` holds only what that
  needs: `id` (a UUID generated by the application), `org_id`, `cell_id`, `state`
  (`queued`, `running`, `done`, `failed`),
  `run_after`, `lease_until`, `attempts` (claims that took over an expired lease, the poison
  count), `claim_token` (bigint, incremented by every claim, the ownership fence of ADR-0008
  section 5), `created_at`, `error_code` (nullable, `target_missing` on failed jobs only).
  A second job kind, if ever needed, is
  a new decision. No payload, no prompts, no dataset values, no keys:
  tenant data stays in tenant tables under their policies.
- Policies: `job_queue_enqueue` `FOR INSERT TO benchpress_app WITH CHECK (org_id =
  nullif(current_setting('app.org_id', true), '')::uuid)`; `job_queue_worker_select` and
  `job_queue_worker_update` / `_delete` `TO benchpress_worker USING (true)`. The `USING (true)`
  is a documented exception to "policies filter by organization": the table holds no tenant
  data, and the worker must see all organizations' jobs to schedule them. The RLS coverage
  test then sees `ENABLE` + `FORCE` + policies, and a separate test pins exactly these
  policies on `job_queue`.
- A third database role `benchpress_worker` (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
  NOBYPASSRLS`, its own password variable), created by `docker/postgres/init/` with `CONNECT`
  and schema `USAGE` like the other two.
- Grants (rls-migration-reviewer, MEDIUM-1 and MEDIUM-2):
  - the default privileges of `01-roles.sh` give `benchpress_app` full DML on every new table,
    so the migration that creates `job_queue` runs `REVOKE ALL ON job_queue FROM
    benchpress_app; GRANT INSERT (id, org_id, cell_id) ON job_queue TO benchpress_app;` (the
    REVOKE as 0002 does for `alembic_version`; INSERT on the key columns only, so a job
    always starts queued, without a lease or claims), with a symmetric downgrade. The same migration narrows the app
    on the other run tables to what the API does (PR-2a): `results` `SELECT` only (rows and
    their outcomes are written by the worker under its fence); `experiments` and
    `experiment_cells` `SELECT`, `INSERT` and `UPDATE (status, finished_at)` (a cancel);
    `prompts` and `prompt_versions` `SELECT`, `INSERT` (a version is immutable); no `DELETE`
    on any of them, since rows go only by the cascade from `projects`, which runs as the
    table owner (tested);
  - (revision 2026-12-17, PR-5b) The application can SELECT and INSERT experiment_checks
    and SELECT check_results. It cannot change or append rules after commit. The worker
    reads the former and appends the latter only for the matching succeeded generation
    under its live claim. Deferred constraint triggers check completeness for definitions
    and successful responses. Keep the existing guarded terminal experiment DELETE from
    0012, cascading to both tables. There is still just one job per cell.
  - the application inserts with a client-generated UUID and a Core `INSERT` without
    `RETURNING` (`RETURNING` needs `SELECT`); deduplication by a **partial** unique index on
    `cell_id` `WHERE state IN ('queued', 'running')`, so a finished job row does not block a
    manual retry of the same cell from enqueuing it again; its violation needs no `SELECT`,
    and neither does `ON CONFLICT DO NOTHING` (tested with the real grants in PR-2a; the
    enqueue does not use it, since every create makes a new cell);
  - `benchpress_worker` gets only what the cell job needs, granted explicitly in the
    migration that creates each table, never through default privileges, and **nothing on
    `users`, `sessions`, `login_attempts`, `alembic_version`** (no RLS there; a worker with
    "the app's rights" would read every password hash and session token) **nor on
    `memberships`, `invitations`, `organizations`, `projects`, `budget_pools`**:

    | Table (ADR-0007/0008) | Worker rights |
    |---|---|
    | `job_queue` | `SELECT`, `DELETE`; `UPDATE (state, run_after, lease_until, attempts, claim_token, error_code)` (claim, lease, re-queue on shutdown, cleanup; the key columns stay fixed) |
    | `experiments` | `SELECT`; `UPDATE (status, finished_at)` |
    | `experiment_cells` | `SELECT`; `UPDATE (status, finished_at, error_code)` |
    | `results` | `SELECT`, `INSERT`; `UPDATE` of every column except `id`, `org_id`, `cell_id`, `dataset_id`, `item_idx` (rows are created per item by the worker) |
    | `check_results` | `SELECT`, `INSERT` |
    | `experiment_checks`, `prompt_versions` | `SELECT` |
    | `datasets` | none (PR-2a): items are addressed through `experiments.dataset_id` and `dataset_items`, and foreign-key checks run as the table owner |
    | `dataset_items` | `SELECT` |
    | `budget_ledger` | `SELECT`, `INSERT` (append-only) |
    | `provider_keys` | `SELECT (id, org_id, provider, revision, status, ciphertext, nonce, wrapped_dek, dek_nonce, kek_version)` (`revision` because the worker's `UPDATE ... WHERE revision = :r` reads it); `UPDATE (status, last_used_at, last_error_code)`; no `INSERT`, no `DELETE` |
    | `provider_key_events` | `SELECT`, `INSERT` |

    Column-level grants on tables with RLS: whether a policy that reads `org_id` needs the
    worker to hold `SELECT` on `org_id` is settled by the grants test (it is in the list
    anyway). A table added later gets the worker's rights only by a line in this table and
    its migration.
- The worker claims in a short transaction **without** `app.org_id` (revision 2026-12-06,
  PR-2b). Claim and heartbeat acquire the organization advisory lock before the queue row.
  Claim picks the oldest due row in that organization with `FOR UPDATE SKIP LOCKED`, then
  reads `clock_timestamp()` in a separate statement. That time is used for the live-job
  count, the final due check, and the new lease. Heartbeat reads its clock after both locks
  and only extends a live lease. Claim increments `claim_token` every time and `attempts`
  on takeover of an expired lease. After committing, the worker uses a transaction-local
  `app.org_id` in each tenant transaction. **Which counter, and why this one** (the simpler of the two
  options): a graceful re-queue does not touch `attempts`, because the claim already knows
  whether it takes over an expired lease; the other option, decrementing `attempts` on
  re-queue, puts correctness into the shutdown path that may never run and makes the same
  value repeat across owners. Every worker write transaction and the heartbeat check
  `claim_token` (ADR-0008 section 5); this uses the worker's existing `SELECT` and `UPDATE`
  on `job_queue`, no new grant.
- **Rule: `job_queue.org_id` never authorizes anything by itself.** In the tenant transaction
  the worker first re-reads the target row by `cell_id` under the tenant policy; if it is not
  found, the job ends as `failed` with `target_missing` and is not retried. A test: a job with
  org B's `org_id` and a `cell_id` of org A finds nothing and changes nothing.
- Cancellation is a state on the experiment (a tenant table) that the worker reads between
  calls; the API does not touch `job_queue` after the insert.
- **Residual risk: the worker sets `app.org_id` itself.** RLS bounds the worker to one
  organization per transaction and protects against mistakes (an API bug cannot enqueue for
  another organization; a worker bug that uses the wrong `org_id` finds no target row). It
  does not protect against a compromised worker process: holding the worker role's
  credentials, an attacker can set any `app.org_id` and act in any organization within the
  worker's grants, and with the KEK in the same environment (ADR-0007) decrypt provider keys.
  Mitigations are narrow grants (above), separate credentials per role, and the deployment
  ADR (isolation of the worker, the KEK in a KMS).
- The per-organization limit: the claim skips organizations that already have
  `max_running_per_org` (a setting, ADR-0008 section 14) jobs in state `running` with
  `lease_until > now()` (an expired lease
  must not block the organization). `SKIP LOCKED` alone does not make the count exact; the
  check is serialized per organization with
  `pg_advisory_xact_lock(hashtextextended(org_id::text, 0))` in the claim and heartbeat
  transactions (revision 2026-12-06, PR-2b).
- `REVOKE TEMP ON DATABASE ... FROM PUBLIC` (none of our roles needs temp tables; it closes the
  temp-table shadowing seen in the experiment for queries that do not pin `search_path`). The
  docs show it as an ordinary hardening step [19]; that asyncpg and Alembic do not need temp
  tables is verified by running our tests with it, not by a document.
- Tests (with a `worker_engine` fixture connecting as `benchpress_worker`):
  - grants: `benchpress_app` has only `INSERT` on `job_queue`; `benchpress_worker` has
    exactly the table and column privileges listed above and nothing else (the test compares
    `information_schema.role_table_grants` and `role_column_grants` with that list, so an
    extra grant fails as much as a missing one), in particular no privilege on the auth
    tables, `INSERT`/`DELETE` on `provider_keys` absent, and `UPDATE` on `budget_ledger` and
    `provider_key_events` absent; both roles are `rolsuper = false` and `rolbypassrls = false`
    and members of no role; `PUBLIC` has no right on any table or function and no `TEMP`
    (checked with `has_database_privilege`: a NULL ACL means the defaults). The comparison
    reads the catalog (`aclexplode` of `pg_class.relacl` and `pg_attribute.attacl`), not
    `information_schema`, which spreads a table-level grant over every column; behaviour
    probes (`permission denied` on the auth and core tables, no temporary table) back it;
  - behaviour: the app cannot read `job_queue` and cannot insert a row for another
    organization; the worker under org A's context sees no org B row in any tenant table; the
    cross-organization `cell_id` case above.

### Redis
With option D, nothing needs Redis in stage 2. Price of dropping it from Compose:
- **Progress to the UI**: stage 2 uses polling (ADR-0008). For SSE later, Postgres `LISTEN` /
  `NOTIFY` delivers "experiment X changed" to the API process. asyncpg has
  `Connection.add_listener(channel, callback)`; a pooled connection loses its listeners when
  released, so the listener needs a dedicated connection held for the process lifetime [20].
  A notification is delivered only on commit and only to sessions listening at that moment,
  and its payload must be shorter than 8000 bytes by default [21]; clients re-read state from
  tables anyway. Redis pub/sub is "fire and forget" too, so it buys little here.
- **Rate limits and caches**: already in Postgres; moving them to Redis under load stays a
  separate ADR (ADR-0004).
- **Cost of keeping it**: one more service in Compose and CI, unused.
Recommendation: remove `redis` from `docker-compose.yml` in the first stage 2 PR, and update
CLAUDE.md ("Dev stack", "Workers") together with it.

## Decision (proposed)
Option D, variant 5: our own `job_queue` table in Postgres under RLS (the app inserts only its
own organization's jobs; the worker role sees all jobs, no tenant data in the table), claimed
with `FOR UPDATE SKIP LOCKED` by a new `benchpress_worker` role; tenant work under
`app.org_id`; no Redis; the worker
is an asyncio process in `apps/worker` using the same SQLAlchemy/asyncpg stack as the API.

## Consequences
- No new runtime dependency for the queue.
- A third database role: `docker/postgres/init/` changes (local volumes must be recreated,
  CLAUDE.md) and the future deployment platform must allow creating it (ADR-0004's list).
- Jobs must be idempotent: running one again does not duplicate results (ADR-0008 defines the
  keys). The run status is stored in Postgres.
- **Recovery rests on the lease and the heartbeat only** (`job_lease_seconds`,
  `job_heartbeat_seconds`, ADR-0008 section 14): a job whose lease expired is claimable again
  however its worker ended, and no correctness depends on a stop signal or exit handler being
  run (graceful shutdown only shortens the wait; Windows stop signals are development only and
  unverified). The job's own work decides what is safe to repeat (ADR-0008 section 5, unknown
  outcomes, poison jobs, the ownership fence). Tests (ADR-0008 section 5): a worker killed
  hard has its job claimed again after the lease; `job_poison_after_lease_expiries` hard kills give
  `job_attempts_exhausted`, more graceful restarts than that do not; a worker paused past its
  lease writes nothing after another worker claimed the job.
- Cleanup of finished `job_queue` rows: the worker deletes finished rows in batches of
  `job_cleanup_batch_size` when it goes idle (no second job kind).
- `login_attempts` cleanup stays in the sign-in path, in batches with `LIMIT` (the human,
  2026-11-19); the worker gets no right on any auth table. ADR-0004's "from stage 2 by a
  periodic worker job" changes together with this ADR.
- Redis is removed from `docker-compose.yml` and CLAUDE.md in the first stage 2 PR (the human,
  2026-11-19).

## Sources
1. https://pypi.org/pypi/arq/json (0.28.0, 2026-04-16; requires `redis[hiredis]<6,>=4.2.0`)
2. https://github.com/python-arq/arq/issues/510 ("Maintenance only mode", 2025-10-18)
3. https://pypi.org/pypi/procrastinate/json (3.12.0; requires `psycopg[pool]`, Python >=3.11)
4. https://github.com/procrastinate-org/procrastinate/releases (3.12.0 of 2026-11-19, 3.11.0 of 2026-11-10, 3.10.0 of 2026-09-23)
5. https://procrastinate.readthedocs.io/en/stable/howto/basics/connector.html
6. https://procrastinate.readthedocs.io/en/stable/howto/production/migrations.html
7. https://pypi.org/pypi/dramatiq/json (2.2.1, 2026-09-02)
8. https://github.com/Bogdanp/dramatiq (repository statistics, 2026-11-19)
9. https://pypi.org/pypi/taskiq/json (0.13.0, 2026-09-26; "Development Status :: 3 - Alpha")
10. https://www.postgresql.org/docs/18/ddl-rowsecurity.html
11. https://www.postgresql.org/docs/18/sql-createfunction.html ("Writing SECURITY DEFINER Functions Safely")
12. https://raw.githubusercontent.com/procrastinate-org/procrastinate/3.12.0/procrastinate/sql/schema.sql
13. https://dramatiq.io/changelog.html (1.15.0 "Asyncio support"), https://dramatiq.io/cookbook.html
14. https://taskiq-python.github.io/available-components/brokers.html
15. https://pypi.org/pypi/taskiq-postgres/json (0.9.1, 2026-09-28)
16. https://pypi.org/pypi/taskiq-postgresql/json (0.4.1, 2026-11-18)
17. https://raw.githubusercontent.com/danfimov/taskiq-postgres/main/src/taskiq_pg/asyncpg/broker.py (`kick` uses its own write pool)
18. https://www.postgresql.org/docs/18/sql-createpolicy.html
19. https://www.postgresql.org/docs/18/ddl-priv.html
20. https://magicstack.github.io/asyncpg/current/api/index.html (`add_listener`; listeners removed on pool release)
21. https://www.postgresql.org/docs/18/sql-notify.html
22. The experiment script (Postgres 18.6, 2026-11-19) is attached to the research report
    `.claude/reports/2026-11-19-stage2-research.md`.

## Needs docs check
Closed in PR-2a by tests with the real grants: `INSERT ... ON CONFLICT DO NOTHING` needs no
`SELECT`; asyncpg, Alembic and the test suite work after `REVOKE TEMP ... FROM PUBLIC`;
foreign-key cascades from a project deleted by the app reach `job_queue` and `results`
(they run as the table owner). Still open:
- Procrastinate's schema contents were read through a summarizing tool; re-grep the file if
  option B is ever reconsidered.
