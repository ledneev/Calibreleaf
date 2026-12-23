# Operations and safeguards

[Quick start](../README.md#quick-start) · [Development and testing](development.md) · [Architecture decisions](adr/)

These notes cover existing safeguards and operator procedures. The local demo uses a development database and an echo model. No live model is enabled in the bundled catalog.

## Startup and trust boundaries

- Set `BENCHPRESS_ENVIRONMENT` explicitly to `dev` or `prod` for the API and worker. The default local passwords and the fake model are for development only.
- Production requires independent random `BENCHPRESS_CSRF_SECRET` and `BENCHPRESS_RATE_LIMIT_KEY_SECRET` values of at least 32 characters each, an HTTPS `BENCHPRESS_ALLOWED_ORIGIN` matching the public web origin and the [current key encryption key](#groq-keys-and-kek-rotation). The application refuses to start if required settings are missing.
- Run the API through `benchpress serve` in every environment. Never start it with plain `uvicorn`. The CLI disables Uvicorn's proxy-header handling. The app applies `X-Forwarded-For` itself using `BENCHPRESS_FORWARDED_ALLOW_IPS`. Trust only the intended proxies. See [ADR-0004](adr/0004-authentication.md) and [ADR-0006](adr/0006-frontend-architecture.md).
- Use separate database roles for Alembic, the API and the worker. Confirm the [target database and role mapping](development.md#database-isolation) before running commands. Treat URLs as secrets. Keep credentials, full prompts and datasets out of logs, reports and CI artifacts.
- There is no self-service sign-up. Bootstrap the first organization once with `uv run --locked benchpress create-owner --email owner@example.com --org-name Demo`, substituting the intended identity. Use the interactive prompt or supply a password through a protected pipe with `--password-stdin` for automation. A password is never accepted in argv. An existing account with that email causes an error without changes.

## Upload capacity

Each API process allows up to `BENCHPRESS_DATASET_MAX_CONCURRENT_UPLOADS` concurrent uploads (default 2). One user can have one upload at a time. The per-organization limit defaults to `max(1, slots - 1)` and can be set with `BENCHPRESS_DATASET_MAX_CONCURRENT_UPLOADS_PER_ORG`. With defaults, a second simultaneous upload in the same organization gets HTTP 503 `uploads_busy` and can be retried later. The other slot stays available to another organization. A request body must arrive within 60 seconds.

Allow 1.5 GiB per API process for two concurrent worst-case uploads plus password hashing. Reassess memory before raising concurrency or dataset limits. See the [storage and memory measurements](adr/0005-dataset-storage.md).

## Groq keys and KEK rotation

In **Provider keys**, an owner or admin can add, replace or remove the organization's Groq key after confirming their password when required. Members can see its status and last use. **Saving a key contacts Groq's models endpoint.** A temporary provider failure stores the key as **Unverified**. A refusal leaves any existing key in place. The dev-only fake model works independently of these keys.

In production, set `BENCHPRESS_KEK_CURRENT_VERSION` to a positive integer and provide `BENCHPRESS_KEK_<version>` for that version. Each key encryption key (KEK) is an independent 32-byte random value in standard base64. Inject KEKs through the operating environment's secret mechanism. Development uses a local-only fallback when no KEK settings are supplied. Keep KEK values out of shell history, logs, source control and CI artifacts. See [ADR-0007](adr/0007-provider-keys.md).

### Rotate a KEK

1. Generate a new value with a higher version. Load both versions into all readers before making the new version current. Drain writers and CLI processes still using a previous current version. Keep old database restores offline while validating rotation.
2. On the target database, obtain the full inventory of organization IDs with `SELECT id FROM organizations ORDER BY id` in a read-only session under an existing authorized DBA role with full visibility. Use the same database for the CLI. The CLI connects as `benchpress_app` and acts in one named tenant at a time.
3. For each organization run `uv run --locked benchpress rewrap-keys --org-id <uuid>` with the new version current and the historical versions still loaded. Re-running after interruption skips rows already at the target. Require the expected target, exit zero and zero `remaining_non_current`, `unreadable` and `failed` for every organization.
4. Re-read the organization inventory. Process new IDs and confirm that disappearing IDs were deleted with their keys. Verify backup restore with the corresponding KEKs. Removing a historical KEK from active processes is a separate operator decision after the complete reconciliation. Retain the versions needed by backups.

A binary rollback can keep migration `0011` in place. Downgrading it deletes provider keys and their audit history. Obtain the owner's authorization and verify the recovery path before any downgrade with BYOK data.

## Price snapshots

The [packaged snapshot](../apps/api/src/benchpress_api/providers/prices.json) has no live price entries. The [test fixture](../apps/api/tests/fixtures/prices-synthetic.json) contains synthetic prices. The [historical candidate](evidence/groq-pricing-v3-candidate.json) records an inactive entry from a [dated verification](journal/2026-12-10-pr4-live-validation.md). None of these files establishes current eligibility for a live run.

The following manual commands contact the provider's models endpoint. Use them only in an approved provider session with a snapshot that lists the models to compare. Supply a key through `GROQ_API_KEY` in a temporary process environment or enter it at the no-echo prompt.

- `uv run --locked benchpress prices check groq --snapshot <path>` compares token rates. Exit status 1 indicates a missing model or differing price.
- `uv run --locked benchpress prices pull groq --snapshot <path>` prints a candidate JSON snapshot to stdout. Updated rates include the models endpoint and UTC fetch date. Verify the rates against provider documentation before committing a new snapshot. Model metadata and activation are maintained separately.

## Nominal experiment budgets

Members can preview a priced matrix at the project's `experiments/estimate` endpoint and read the organization's `budget` endpoint. An owner or admin sets an absolute USD pool with a recently authenticated session and a unique operation UUID. Monetary amounts travel as decimal strings.

The results API distinguishes observed usage, estimated cost for a possibly processed call and a confirmed zero-cost outcome. Nominal amounts can differ from provider invoices. Deleting a closed project preserves its accounting history. See [ADR-0008](adr/0008-experiments-and-runs.md#9-budget).

Groq launches default to disabled. In addition to eligible active catalog entries, a deployment requires an explicitly approved Free organization, key ID and revision. Replacing a key requires new approval. Keep activation off during binary rollback, drain with a compatible worker, reconcile outstanding reservations and retain migration `0012` wherever financial data exists.

## Checked runs and migration 0015

Disable new launches during the switch. Drain old processes before applying `0015` with compatible API, worker and web builds. Downgrade refuses to discard checked runs. Keep `0015` and roll forward if any exist. Use the [offline verification instructions](development.md#offline-browser-tests) on disposable data before considering a rollout.
