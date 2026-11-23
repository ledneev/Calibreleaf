# ADR-0007: Provider API keys (BYOK)

Status: accepted 2026-11-23, revision 7
Date: 2026-11-19 (facts checked on this date, sources in brackets)

## Context
Stage 2 calls LLM providers on behalf of an organization. The human decided (2026-11-19):
**bring your own key** — each organization stores its own provider keys, the platform never
resells tokens. The first provider is Groq; the list of providers is fixed in code (no
user-supplied URLs, against SSRF; ADR-0008). CLAUDE.md: provider keys "are encrypted at rest
and never logged or returned by the API". A leaked key costs the customer money and is the
most valuable secret the platform holds, so this ADR fixes how keys are stored, used,
rotated and kept out of every output.

## What was verified
- `cryptography` (pyca) 50.0.2, uploaded 2026-09-30, `win_amd64` wheels published (the
  `cp311-abi3` one at 14:44:11Z), `requires_python >=3.9` (excluding 3.9.0/3.9.1), depends on
  `cffi` (version bound to re-check in the lock when it is added) [1]. `cffi` is already in the
  lock through `argon2-cffi`.
- `AESGCM(key)` takes a 128, 192 or 256-bit key; `AESGCM.generate_key(bit_length)`;
  `encrypt(nonce, data, associated_data)` returns "the ciphertext bytes with the 16 byte tag
  appended"; `associated_data` is authenticated, not encrypted; `decrypt` raises
  `cryptography.exceptions.InvalidTag` if the tag (or the associated data) does not match;
  "NIST recommends a 96-bit IV length"; "Reuse of a nonce with a given key compromises the
  security of any message with that nonce and key pair"; `OverflowError` above 2^31-1 bytes;
  only 128-bit tags [2].
- Each data key (DEK) encrypts exactly one value, so with one DEK per value the per-key limit
  on random-nonce encryptions is unreachable. The KEK performs one wrap per save or replace of a
  provider key and is rotated as described below.
- OWASP: "The Key Encryption Key (KEK) is used to encrypt the DEK"; on rotation "a new key
  should be generated and used for encrypting any new data" [3].
- **The adapter's HTTP stack** (ADR-0008: our own adapter on `httpx2` 2.16.0, no `openai`
  SDK). `httpx2` logs one INFO line per request (method, URL, status line) under `httpx2`;
  `httpcore2.*` at DEBUG logs connection events, the request as `<Request [b'POST']>` and the
  **response headers in full**; request headers are not shown [4]. `RequestError` and its
  subclasses keep the `Request` in `.request` (with its headers, including `Authorization`);
  `HTTPStatusError` keeps request and response; `Request.__repr__` is method and URL only [5].
  `str(e)` does not contain the key, but pickling, `vars()`, an error tracker that captures
  locals, or code that prints `e.request.headers` can reach it. `AsyncClient` has
  `trust_env=True` by default: proxy settings from the environment would receive every
  request with its key [5].

## Options
A. **Envelope encryption with AES-256-GCM, a local key encryption key (KEK) behind an
   interface** (recommended). A random data key (DEK) per stored provider key encrypts the
   value; the KEK wraps the DEK. Rotation re-wraps DEKs without touching values; a cloud KMS
   can replace the local KEK later behind the same interface.
B. **One application key encrypts all values directly** (AES-GCM or Fernet). Simpler, but
   rotation means re-encrypting every value, and moving to a KMS later means a data migration.
C. **`pgcrypto` in the database.** Rejected: the key would travel to Postgres in queries and
   could appear in its logs or `pg_stat_statements`; decryption would happen in the database
   under the app role.
D. **A secrets manager per value** (Vault, cloud secret store). Out of scope until the
   deployment ADR; option A keeps that path open.

## Decision (proposed)

### Storage
- Table `provider_keys` (tenant-scoped, `ENABLE` + `FORCE ROW LEVEL SECURITY`, the common
  `org_id` policy, ADR-0004): `id`, `org_id`, `provider` (a value of the fixed list),
  `label`, `last4`, `revision` (`int not null default 1`), `status`, `ciphertext`, `nonce`,
  `wrapped_dek`, `dek_nonce`,
  `kek_version`, `created_by`, `created_at`, `updated_at`, `last_used_at`,
  `last_error_code`.
- **One active key per provider per organization**: `UNIQUE (org_id, provider)`. Replacing a
  key overwrites the row with a new DEK and new nonces and increments `revision` (the row id
  stays, so experiments that name the provider keep working).
- **The worker's status writes are tied to the key it used**: it reads `revision` together
  with the ciphertext, and every later write about that key (`marked_invalid`, `valid`,
  `last_used_at`, `last_error_code`) is `UPDATE provider_keys SET ... WHERE id = :id AND
  revision = :revision_used`. Zero rows updated means the key was replaced meanwhile: the
  worker does nothing (a `401` for the old key must not mark the new one invalid). A race
  test: the worker reads revision 1, the key is replaced (revision 2), the worker's
  `marked_invalid` updates nothing and the new key stays `unverified`/`valid`.
- `status`: `unverified` (stored, not checked), `valid` (the last check or call succeeded),
  `invalid` (the provider answered 401/403 for it). `last_error_code` is our code only, never
  provider text.

### Encryption
- `dek = AESGCM.generate_key(bit_length=256)`; `nonce = os.urandom(12)`;
  `ciphertext = AESGCM(dek).encrypt(nonce, api_key_bytes, aad)`.
- `dek_nonce = os.urandom(12)`;
  `wrapped_dek = AESGCM(kek[kek_version]).encrypt(dek_nonce, dek, aad + kek_version_bytes)`.
- `aad` = a fixed-length encoding of `org_id` (16 bytes) `||` `key_id` (16 bytes) `||`
  `provider` (length-prefixed). A ciphertext copied to another organization's row, another
  key row or another provider fails with `InvalidTag` instead of decrypting.
- Interface `KeyCipher` (`seal(org_id, key_id, provider, plaintext) -> Sealed`,
  `open(org_id, key_id, provider, sealed) -> str`); the stage 2 implementation is
  `LocalKeyCipher` with KEKs from settings: `BENCHPRESS_KEK_CURRENT_VERSION` and
  `BENCHPRESS_KEK_<version>` (base64, 32 bytes). Prod refuses to start without a current KEK of
  32 bytes (like the CSRF secret, CLAUDE.md); dev has a fixed dev-only KEK, rejected in prod.
- **Rotation**: add a new KEK version, make it current, run `benchpress rewrap-keys` (CLI,
  per organization context like `create-owner`), which unwraps each DEK with its old KEK and
  wraps it with the current one; remove the old KEK once no row has its version (the CLI
  reports the count). Rotating the provider key itself is the user's "replace".

### Who can do what
- Creating, replacing and deleting a key: owner and admin, a sensitive action
  (re-authentication, ADR-0004 `reauthentication_required`), CSRF as every unsafe method.
- Listing keys: every member sees `provider` and `status` (and `last_used_at`),
  enough to know whether an experiment can run; `label` and `last4` only owner and admin. The
  response never has the key, its ciphertext, nonces or the KEK version. Two response schemas
  (member view, manager view), chosen by the role from `require_member`, tested row by row
  (frontend rule: mirror the server's role rules).
- Request schema: `api_key: SecretStr` (its `repr` is masked), a length limit (`provider_key_max_length`, ADR-0008 section 14) and a character
  check; validators never put the value into an error message.
- Verifying on save: the API calls the provider's model list (`GET
  /openai/v1/models` for Groq [6]; it works with a key and spends nothing, live session
  2026-11-19) with the
  new key and a short timeout (`key_check_connect_timeout_s`, `key_check_total_timeout_s`, ADR-0008 section 14): `200` stores it as `valid`; `401`/`403`
  stores nothing and answers `422 provider_key_rejected` (Groq's `401`:
  `{"error":{"message":"Invalid API Key","type":"invalid_request_error","code":"invalid_api_key"}}`,
  the key not quoted, live session 2026-11-19); a network error or timeout stores it
  as `unverified` (the first run checks it again); so do `429`, `5xx` and `498` (a provider
  that is busy or failing says nothing about the key: stored as `unverified`, never
  rejected). The check uses the same adapter and client
  rules as the worker. **No database transaction is open and no pooled connection is held
  during the call** (the pattern of `accept-new`'s hashing, ADR-0004): the request first runs
  its checks (membership, role, re-authentication) in a short transaction and returns the
  connection, then calls the provider, then stores the result in a new transaction that
  re-checks the role and the re-authentication window. A slow provider therefore cannot
  exhaust the connection pool. A test: during a fake provider's 5 s delay the request holds no
  connection (pool checked-out count 0).
- Decrypting happens only in the worker right before a call (and in the save check); the
  plaintext lives in a local variable for that call, is never put into the job row, a cache
  shared across organizations, an exception or a log record.
- Deleting a key removes the ciphertext and the wrapped DEK (nothing left to decrypt) and
  writes an event. Running cells of that provider fail with `provider_key_missing`.

### Where sanitizing is mandatory (leak paths)
| Path | Risk | Rule |
|---|---|---|
| API responses | the key echoed back | response schemas without the field; `422` without `input` (exists); validators without values |
| Exceptions from `httpx2` | the attached `.request` (with `Authorization`) and `.response` | the adapter catches `httpx2.HTTPError` at the call site and raises our typed error with our code, the HTTP status and the provider's request id only (`raise ... from None`, so no chained exception carries the request); never log, store, pickle or send an `httpx2` exception; tracebacks are logged without locals |
| Transport logging | response headers at DEBUG (`httpcore2`), URL at INFO (`httpx2`) | the worker's logging config pins `httpx2` and `httpcore2` (and `httpx`, `httpcore`, in case another library brings them) to `WARNING`; a test enumerates the loggers that exist at runtime instead of trusting names; a filter drops any record containing the key |
| Environment proxies | `HTTPS_PROXY` etc. would receive the key | `trust_env=False` on the client (ADR-0008) |
| Our own request building | the key in a default header shared across organizations | the key is set per request, never in the client's default headers |
| Cookies on the shared client | a provider cookie (Groq sets Cloudflare's `__cf_bm` on every response, live session 2026-11-19) sent with the next organization's request | a reject-all cookie policy on the client and a test that a second request carries no `Cookie` header (ADR-0008) |
| Provider error text | the `429` message names the provider organization id and tier (live session) | never stored or shown; our code, status and request id only |
| Provider error bodies | some providers quote a masked key in 401 messages | store our error code and status only; a provider message, if kept for debugging, is truncated and scrubbed of the key and of key-shaped tokens |
| `last_error_code`, check results, run rows | free text written by the worker | codes only |
| Error trackers (none yet) | request headers, local variables | if one is added: scrub headers and locals, a separate ADR |
| The queue (`job_queue`, ADR-0003) | a payload with the key | the queue holds ids only; no Redis |
| SQL logging | parameters in logs | `echo` off; the plaintext never reaches the database (encryption is in Python) |

### Tests
- **Canary**: a fixed canary key is stored through the API, listed, and used by a worker job
  against a fake provider transport (`httpx2.MockTransport` [7], not `httpx`'s; no network). The test asserts
  that the canary (and its base64) appears in none of: every HTTP response body and header,
  all log records at DEBUG of every logger (including `httpx2` and `httpcore2`), every
  text, jsonb and bytea column of every table except the `ciphertext` column (where it must
  not appear in plain text either), the `job_queue` rows, stored error codes and messages.
- `InvalidTag` when the AAD differs (other org, other key id, other provider) and when the
  KEK version is wrong; rotation round trip; prod refuses to start without a KEK.
- Rights: member cannot create/replace/delete (`403`), admin and owner can after
  re-authentication; a non-member gets `404` (ADR-0004).

### Audit
Table `provider_key_events` (tenant-scoped, RLS): `org_id`, `key_id`, `provider`,
`actor_user_id` (null for the worker), `event` (`created`, `replaced`, `deleted`,
`verified`, `rejected`, `marked_invalid`), `kek_version`, `at`. No key material, no provider
text. A general audit log stays stage 5 (ADR-0004).

### Residual risk: the local KEK
The KEK sits in the environment of the API and worker processes (`BENCHPRESS_KEK_<version>`).
Anyone who reads that environment or a process dump, plus the database, can decrypt every key.
Accepted for stage 2 because there is no deployment yet. Plan: when the deployment ADR picks a
platform, move the KEK to its KMS or to Vault behind the same `KeyCipher` interface (wrap and
unwrap DEKs by an API call, the KEK never in process memory), then re-wrap every DEK with
`rewrap-keys`; until then the KEK is never in the repository, logs or CI output, and differs
per environment.

## Consequences
- New dependency (approved): `cryptography==50.0.2` (2026-09-30, older than the 7-day
  quarantine) [1].
- `open()` catches only `InvalidTag` and raises our `ProviderKeyUnreadable`; the AAD and the
  ciphertext never go into an error. The KEK version is encoded with a fixed width in the AAD.
- New settings: KEK versions; a new CLI command `rewrap-keys`.
- A worker logging configuration is needed before the first provider call (CLAUDE.md:
  structured logging, no secrets).
- The canary test is part of the definition of done of every PR that touches keys, the
  adapter or logging.

## Sources
1. https://pypi.org/pypi/cryptography/50.0.2/json (uploaded 2026-09-30; `cp311-abi3-win_amd64` wheel at 14:44:11Z)
2. https://cryptography.io/en/latest/hazmat/primitives/aead/ (`AESGCM`)
3. https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html
4. https://github.com/pydantic/httpx2/blob/v2.16.0/docs/logging.md
5. https://github.com/pydantic/httpx2/tree/v2.16.0/src/httpx2/httpx2 (`_exceptions.py`, `_models.py`, `_client.py`)
6. https://console.groq.com/docs/api-reference (`GET /openai/v1/models`)
7. https://github.com/pydantic/httpx2/blob/v2.16.0/docs/advanced/transports.md (`httpx2.MockTransport`)

## Needs docs check
- Closed by the live session of 2026-11-19: the `401` body does not quote the key; `GET
  /openai/v1/models` spends nothing (the daily request counter stood at 999 after it and the
  first chat request; no token usage in its response).
- The `cffi` bound of cryptography 50.0.2.
