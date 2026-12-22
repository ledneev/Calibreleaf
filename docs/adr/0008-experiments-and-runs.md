# ADR-0008: Experiments, runs, provider adapter and budget

Status: accepted 2026-11-23, revision 9
Date: 2026-11-19 (facts checked on this date, sources in brackets)

## Context
Stage 2 is the product's core: run N models x M prompts over a dataset (ADR-0005) and report
quality, cost and latency, so the user can pick the cheapest model that passes their checks.
Decisions taken by the human (2026-11-19):
- **BYOK** (ADR-0007): the organization's own provider keys; the platform resells nothing.
- **Providers**: the first is **Groq** (free tier for test runs) through its OpenAI-compatible
  API, a fixed `base_url` per provider from a list in code (SSRF). OpenRouter is evaluated as
  the second, not built. **Gemini is not built in stage 2: blocked until a legal review for
  the EEA, the UK and Switzerland** (see section 13).
- **Quality**: deterministic checks only; an LLM judge is stage 3.
- **Cost** comes from our price table (tokens x the paid tier's price), not from the
  provider's bill, so a free-tier run shows a nominal cost too.
- **Adapter**: a thin adapter of our own on `httpx2`, not the `openai` SDK (reasons in
  section 1).
- **Budget**: one pool per organization in stage 2, a ledger from day one (section 9).

Queue, worker and RLS: ADR-0003 (revision 2026-11-19). Keys and leak paths: ADR-0007.

## What was verified
**Groq** (pages without dates; read 2026-11-19):
- Base URL `https://api.groq.com/openai/v1`. Unsupported fields give `400`: `logprobs`,
  `logit_bias`, `top_logprobs`, `messages[].name`, `n` other than 1. `temperature: 0` is
  converted to `1e-8` [1].
- `max_completion_tokens` is the current parameter, `max_tokens` is deprecated;
  `temperature` 0..2, default 1; `usage` has `prompt_tokens`, `completion_tokens`,
  `total_tokens`, `queue_time`, `prompt_time`, `completion_time`, `total_time`; the request id
  is `x_groq.id`; no idempotency key was found (the reference page was read only in part) [2].
- Prompt caching is automatic and cannot be disabled for the `openai/gpt-oss-*` models: cached
  input tokens cost 50% less and do not count toward rate limits. The caching page names
  `usage.prompt_tokens_details.cached_tokens` [3]; the API reference shows cached tokens only
  for the Responses API [2]: **to be confirmed on a live call**.
- Reasoning models include `openai/gpt-oss-20b` and `-120b`; reasoning is "part of the token
  output" and the default 1024 `max_completion_tokens` "may be too low", which implies it
  counts toward the limit; its place in `usage` is not documented for Chat Completions [4][2]:
  **to be confirmed on a live call**.
- Production models (docs; the two llama models are absent from the live account's list): `llama-3.1-8b-instant`, `llama-3.3-70b-versatile`, `openai/gpt-oss-120b`,
  `openai/gpt-oss-20b`; preview models are "intended for evaluation purposes only" and may be
  "discontinued at short notice" [5].
- Rate limits are per organization and per model (RPM, RPD, TPM, TPD); the table shown (a tab
  mixing "Developer" and "Free", to be confirmed) gives the `gpt-oss` models 30 RPM, 1K RPD,
  8K TPM, 200K TPD. Headers `x-ratelimit-limit|remaining|reset-requests` (RPD) and
  `-tokens` (TPM) are always sent; `retry-after` (seconds) only on `429` [6].
- Errors: `{"error": {"message", "type"}}`; `498` flex tier at capacity, not processed; "You
  will not be charged for requests that return server error codes" [7]. Nothing says whether a
  `429` is processed or charged (an assumption below).
- Data: by default inputs and outputs are not retained, may be logged up to 30 days for
  troubleshooting or abuse; zero data retention can be enabled by any customer [8].
- Prices from Groq's model pages (read 2026-11-19) [5][9], per 1M tokens:
  `openai/gpt-oss-120b` input $0.15, cached $0.075, output $0.60; `openai/gpt-oss-20b`
  $0.075 / $0.037 / $0.30; `qwen/qwen3.8-27b` (preview) $0.80 / not shown / $4.00. The paid
  Developer plan needs a card, US bank account or SEPA debit; the free plan's requirements are
  not stated [10].

**Live session with the human's free Groq key, 2026-11-19** (observed, not documented;
outputs kept outside the repository, scrubbed of the key):
- `GET /openai/v1/models` with a key works and lists 11 models for this account, each with
  `active`, `context_window`, `max_completion_tokens`, `input_modalities`,
  `output_modalities` (e.g. `["speech"]` for Orpheus, `["text"]` for the chat models) and
  `pricing` as strings in **USD per token** (`prompt`, `completion`, `input_cache_read`;
  some entries also `image`, `request`). Some models have no `pricing` (`allam-2-7b`,
  Whisper). The prices of `gpt-oss-20b`, `gpt-oss-120b` and `qwen3.8-27b` match the
  documentation. **`llama-3.1-8b-instant` and `llama-3.3-70b-versatile` are not in this
  account's list.** Whether the call spends tokens: waiting for the human's look at the
  console.
- Reasoning (`openai/gpt-oss-20b`): with `max_completion_tokens=50` the response had
  `content: ""`, the text in `message.reasoning`, `finish_reason: "length"`,
  `completion_tokens: 50` of which `completion_tokens_details.reasoning_tokens: 48` (the
  reasoning tokens are **included** in `completion_tokens`, not added on top). With 2000 the
  content was still empty (1998 reasoning tokens) and 2000 tokens were billed.
- Cached tokens: two identical requests of 1278 prompt tokens 2 s apart showed no
  `prompt_tokens_details` in `usage`.
- Free-tier limits (the `429` text names the tier `on_demand`): `gpt-oss-20b` 30 RPM, 1000 RPD,
  8000 TPM. `x-ratelimit-*-requests` is RPD and `x-ratelimit-*-tokens` is TPM; **RPM is not in
  any header**. TPM went down by `total_tokens` (8000 - 147 = 7853), i.e. prompt + completion.
- `429`: after 28 successful requests in about 9 s, requests 29-36 got `429
  rate_limit_exceeded` with `retry-after: 2` (seconds); the `429` carries
  `x-ratelimit-*-requests` but not `-tokens`; `remaining-requests` (RPD) did not change on a
  `429` (968 before and after, 967 after the next success), so on the free tier a `429` did
  not use the daily quota. The `429` message contains the organization id and the tier.
- `401` for an invalid key: `{"error":{"message":"Invalid API Key","type":"invalid_request_error","code":"invalid_api_key"}}`, the key not quoted.
- Every response sets a Cloudflare cookie (`set-cookie: __cf_bm=...; Domain=groq.com`).
- The requests went through from the human's machine (region no obstacle there).

**httpx2** (the adapter's HTTP client):
- Releases: 2.16.0 (2026-10-21), 2.16.1 and 2.16.2 (both 2026-11-16) [11]. Under the 7-day
  quarantine the eligible version is **2.16.0**, with `httpcore2==2.16.0`
  (2026-10-21) pinned by it; 2.16.1 fixes concurrent HTTP/2 uploads, redirect handling with an
  invalid `Location` when redirects are not followed, `NO_PROXY` wildcards and Digest auth,
  and adds signed releases (PEP 740 attestations); 2.16.2 fixes runtime type aliases [12].
  None of the fixes concerns HTTP/1.1 requests without redirects, proxies or Digest auth;
  2.16.0 has no PyPI provenance attestations. Dependencies: `anyio>=4.10`, `idna>=3.18`,
  `truststore>=0.10` (the OS trust store for TLS), `h11` (through `httpcore2`); Python >= 3.11
  [11][13].
- `AsyncClient` defaults (source of 2.16.0): `follow_redirects=False`, `max_redirects=20`,
  timeout 5 s for each phase, `trust_env=True` (proxies and certificate settings from
  environment variables), limits 100 connections / 20 keep-alive [14].
- Timeouts: connect (`ConnectTimeout`), read, i.e. waiting for a chunk of the response
  (`ReadTimeout`), write (`WriteTimeout`), pool (`PoolTimeout`); configurable per client and
  per request with `httpx2.Timeout(...)` [15].
- Logging: `httpx2` logs one INFO line (method, URL, status line); `httpcore2.*` at DEBUG logs
  connection events and the request as `<Request [b'POST']>`, and **response headers in full**;
  request headers are not shown [16].
- Exceptions: `RequestError` and its subclasses keep the `Request` (`.request`, with its
  headers); `HTTPStatusError` keeps request and response; `Request.__repr__` is method and URL
  only, `Response.__repr__` the status line [14][17].

**The openai SDK** (for comparison; 3.55.1, 2026-11-18): built on `httpx2`; `max_retries = 2`,
timeout 600 s; retries on `408`, `409`, `429`, `>= 500` and a non-standard `x-should-retry`;
an idempotency key is generated but not sent by the OpenAI client; its default HTTP client
sets `follow_redirects=True`; three releases within 24 hours (3.54.0, 3.55.0, 3.55.1) [18][19].

**OpenRouter**: 5.5% fee (min $0.80) on credit purchases, inference at provider rates; BYOK
free up to $25,000 a month, then 5%; credits may expire after a year; `:free` models 50
requests/day below 10 purchased credits, 1,000/day from 10 [20]. Routing picks an upstream by
measured price, throughput, latency and reliability and falls back on failure; `provider.order`,
`only`, `allow_fallbacks: false`, `data_collection`, `zdr`, `sort` pin it [21]. `GET
/api/v1/models` needs no auth; `pricing.*` are strings, units not stated (the example
suggests USD per token) [22]; `X-RateLimit-*` only on `429` for free models, not on successful
responses [23].

**Gemini**: OpenAI compatibility "still in beta" [24]; on unpaid services Google uses content
"to provide, improve, and develop" and "human reviewers may read, annotate, and process your
API input and output"; in the EEA, the UK and Switzerland "You may use only Paid Services when
making API Clients available to users" [25].

**LiteLLM** (re-checked): PyPI releases 1.82.7 and 1.82.8 were malicious (2026-03-24) [26];
one source reports another, 1.107.0 (2026-10-21) [27]. No proxy library.

**JSON Schema**: `jsonschema` 4.26.0 (2026-01-07) [28]. A validator created without an
explicit registry **still retrieves remote `$ref`s** with `urlopen` (a DeprecationWarning says
this "will shortly become an error"); a bare `referencing.Registry()` retrieves nothing
[29][30].

## Decisions (proposed)

### 1. The provider adapter: our own, on httpx2
Why not the `openai` SDK (the human's decision after the first draft): it releases almost
daily [19], so a version older than
the 7-day quarantine is always behind; and we would override most of it anyway — our own
HTTP client (it follows redirects by default [18]), `max_retries=0`, our timeouts, and
sanitizing exceptions that carry `Authorization` (ADR-0007). What the SDK would give and we
take on ourselves: typed response models and tracking new response fields, handled by
parsing only the fields we use with Pydantic and tolerating extra fields; and its handling of
`x-should-retry`, which we do not need (we never retry blindly). No source showed a reason that
outweighs this.

- The interface, independent of protocol and provider:
  ```python
  class ProviderAdapter(Protocol):
      async def complete(self, request: CompletionRequest, key: SecretStr) -> CompletionResult: ...
      async def check_key(self, key: SecretStr) -> KeyCheck: ...
  ```
  `CompletionRequest`: model, system and user text, temperature, max output tokens; a
  possible later field `reasoning_effort` (Groq accepts `low`, `medium`, `high` for the
  `gpt-oss` models and says each uses a small, moderate or large number of reasoning tokens
  [4]): not built now, noted because it is the lever against empty truncated answers.
  `CompletionResult`: text, finish reason, `Usage(input, output, cached_input | None,
  reasoning | None)`, provider request id, client-measured latency, provider timings.
  Failures are our typed errors (section 6).
- One implementation, `OpenAICompatibleAdapter`, driven by a `ProviderSpec` from a list in
  code: `id`, `base_url` (fixed, never from the user or the database), `max_tokens_param`
  (`max_completion_tokens` for Groq), extra body defaults (none for Groq), a usage parser,
  a rate-limit header parser, an error mapper, timeouts, and **`charges_on_5xx`**: `False`
  only when the provider documents it (Groq: "You will not be charged for requests that
  return server error codes" [7]), otherwise `unknown`, which turns a `5xx` into an unknown
  outcome for the budget (section 6).
- The HTTP client, one per worker process and provider:
  `httpx2.AsyncClient(base_url=spec.base_url, follow_redirects=False, trust_env=False,
  timeout=httpx2.Timeout(connect=..., read=..., write=..., pool=...), limits=httpx2.Limits(...))`
  with the `http_*_timeout_s` settings (section 14),
  HTTP/1.1 only (no `http2` extra). `trust_env=False` keeps proxy and certificate settings
  from the environment out (an `HTTPS_PROXY` would receive every key). The key goes in the
  `Authorization` header per request, never into the client's default headers. A `3xx`
  response is an error (`RequestRejected` with `unexpected_redirect`), never followed.
  `httpx2`'s own default is 5 s for every phase [14], too short for a generation; a test with a
  fake provider that answers after about 10 s proves the client uses our read timeout (the
  call succeeds) and not the default.
- **No cookies.** Groq sets a Cloudflare cookie on every response, and the client is shared by
  all organizations; a stored cookie would be sent with the next organization's request and
  tie their requests together at the provider. `httpx2` keeps cookies in a stdlib
  `CookieJar` and applies the jar's policy to storing and, since 2.16.0, to sending [12][14];
  the adapter sets `client.cookies.jar.set_policy(RejectAllCookies())` (a `CookiePolicy`
  whose `set_ok`, `return_ok`, `domain_return_ok` and `path_return_ok` return `False`). Test
  (with `httpx2.MockTransport` [33]): the first response sets a cookie, the second request
  carries no `Cookie` header and the jar stays empty.
- Request: `POST {base_url}/chat/completions` with `model`, `messages` (system, user),
  `temperature`, the spec's max-tokens parameter, `stream: false`. Response parsed with a
  Pydantic model of only the fields we use and `extra="ignore"`:
  `choices[0].message.content` (**optional; `""` and missing are both "empty"**),
  `finish_reason`, `usage.prompt_tokens`, `usage.completion_tokens` (which already include
  reasoning tokens), `usage.completion_tokens_details.reasoning_tokens` (optional, stored for
  information only, never added to the output tokens), `usage.prompt_tokens_details.cached_tokens`
  (optional; `cached_input` stays `None` while the field is absent), the request id
  (`x_groq.id`). `message.reasoning` is ignored and never stored. A missing `usage` or
  `choices` is `ProviderResponseInvalid`.
- **Empty output after `finish_reason: "length"`** (observed with reasoning models): a billed
  outcome. The row is `succeeded` with the flag `output_empty_truncated`; checks run on the
  empty text and fail on their own; the UI explains "the model used its whole output limit
  on reasoning; raise the limit".
- **Adding a second provider**: an OpenAI-compatible one is a new `ProviderSpec` and price
  entries (configuration). Code only where it differs: its usage extras, rate-limit headers
  (OpenRouter sends none on success [23]), error codes, extra body (OpenRouter's provider
  pinning). These are small functions named by the spec and tested per provider. A provider
  without an OpenAI-compatible API is a new adapter class.

### 2. Prompts
- `prompts` (project-scoped) and immutable `prompt_versions`: `system`, `user` template, the
  list of variables, `created_by`, `created_at`. Editing creates a new version.
- Our own minimal substitution: `{{column}}`, names matching `[A-Za-z_][A-Za-z0-9_]{0,63}`, no
  expressions; not Jinja. **One pass over the template**: a dataset value that itself contains
  `{{x}}` is inserted as is and never expanded again (a test). Every variable must be a column
  of the dataset when the experiment is created (`422 prompt_column_missing`); only those
  columns are sent to the model.
- The rules in detail (PR-2a, `services/prompt_template.py`): a variable is written without
  spaces (`{{ q }}`, an expression or a name longer than 64 is plain text); only the user
  template is a template, the system text is sent as is; a string value is inserted as is,
  a number or a boolean as JSON text (`3`, `2.5`, `true`), and `null` or a column the item
  does not have as nothing. The system text and the user template are stored and counted
  as sent (UTF-8 bytes, not trimmed or normalized: whitespace in a prompt is content), each
  at most `prompt_text_max_bytes`; U+0000 and lone surrogates, which Postgres cannot store,
  and an empty or blank template are refused with `422 invalid_prompt` and a `reason`.
- Dataset values are untrusted input to the model (a value can carry instructions: prompt
  injection is the dataset owner's test material, not something the platform can prevent),
  and the model's answer is untrusted text: stored and shown only as text (ADR-0006: no
  markup, no links built from it), never executed or used to build a request.
- `temperature` defaults to 0 (Groq makes it `1e-8` [1]; not a determinism guarantee);
  `max_output_tokens` is required, at most `max_output_tokens_cap` (section 14) and at most
  the model's `max_completion_tokens` from `GET /models` (65,536 for the `gpt-oss` models [5]);
  larger is `422 max_output_tokens_too_large`. The cap is far more output than
  `stored_output_max_bytes` of stored text, so it is about cost, not storage. Reasoning models
  (a flag in the price table) get the higher default `reasoning_default_max_output_tokens`,
  because 2000 was not enough for a short hard question in the live session and the
  reasoning tokens count toward the limit; the UI says that a low limit can leave the answer
  empty while still being billed, and that the cost upper bound grows with the limit.

### 3. Checks (deterministic)
- Per experiment: `kind`, options, and the **expected value as a dataset column** named in the
  check, never in the prompt.
- Kinds: `exact` (normalization: trim, collapse whitespace, Unicode NFC, case-fold),
  `contains`, `json_valid`, `json_schema`. No regex in stage 2.
- Checks run on the **full answer text in the worker's memory**, before it is cut to
  `stored_output_max_bytes` for storage (section 11); the stored row keeps the check results
  and the `truncated` flag. `json_valid` and `json_schema` parse at most
  `json_check_max_bytes` of it and catch `RecursionError` and
  `ValueError` (deeply nested or malformed JSON) as a failed check, `detail_code
  json_invalid`.
- `json_schema`, checked **when the check is created**, before any parsing of the
  schema by `jsonschema`:
  - the schema text at most `schema_max_bytes` and at most `schema_max_depth` levels deep
    (counted on the raw JSON);
  - **allowlist of keywords**: `type`, `properties`, `required`, `items`, `enum`, `const`,
    `minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum`, `minItems`, `maxItems`,
    `minLength`, `maxLength`, `additionalProperties`; plus the annotation-only `title` and
    `description` (they do not affect validation);
  - **inline schemas only**: every `$ref` is rejected (local ones too; `$defs` is not in the
    allowlist either), as are `pattern`, `patternProperties`, `format`, `$dynamicRef`,
    `$dynamicAnchor`, `$recursiveRef`, `$id`, `$anchor`, `$schema` and every keyword outside
    the allowlist: `422 schema_keyword_not_allowed`;
  - validation still uses an explicit empty `referencing.Registry()` as defence in depth (the
    default retrieves remote references [29]); Draft 2020-12;
  - tests: one per rejected keyword; "`$ref` rejected" (a schema with
    `{"$ref": "http://127.0.0.1:<port>/x.json"}` is refused at creation and the local listener
    receives nothing); "bypass creation, validate, no request arrives" (the same schema fed
    straight to the validator with the empty registry fails without a request to the
    listener); size and depth limits.
- Results in `check_results` (result x check: `passed`, `detail_code`), so the stage 3 judge
  adds rows of another kind.

#### Evaluation profile v1 (revision 2026-12-17, PR-5b)

- Run accepts zero to four ordered rules shared by the experiment. Keep all outcomes,
  even after a failure. Exact duplicates are refused. A column rule uses a nonblank string
  present on every row. Reject missing, null, numeric and boolean values before launch.
  Reject any expected column used by any selected template variable. Do not copy answers
  into provider calls. `contains` is a case-sensitive contiguous substring with no
  normalization. For `exact` collapse whitespace runs to one space in the trimmed strings,
  then apply NFC and casefold in that order. Empty output is an evaluated failure.
- Use the existing matrix request for checked runs, including 1×1. The ordered list, including
  exact schema text, participates in the estimate fingerprint and launch identity. The
  fingerprint also binds the profile. Empty lists retain the original fingerprint. Each
  serialized POST must still fit 65,536 bytes, including JSON escaping. A matching UUID
  alone does not confirm the original request after an ambiguous response. Compare the
  full cell identities and ordered criteria with the in-memory request. If that request was
  lost on reload, allow explicit inspection of the saved run with an unverified notice.
- Parse one complete JSON value, with no trailing text, duplicate keys, lone surrogates or
  non-finite numbers. Parse decimals exactly and represent mathematically integral values
  as integers. Count raw object and array levels outside strings, starting at one. Check
  UTF-8 bytes first (`json_too_large` for an oversized answer), then depth and syntax
  (`json_invalid`). Use a root schema object, with boolean schemas allowed in nested schema
  positions. Distinguish property names and literal values from schema keywords. Use
  explicit empty registries for both the bundled Draft 2020-12 metaschema and the instance,
  with no format checker. Repeat the keyword gate when reading stored schemas.
- Fixed v1 guards are 64 answer levels, 256 characters per number token, absolute exponent
  at most 1,000 and at most 128 entries per schema enum. Count one unit per value, including
  containers, and one per object key, including annotations. Skip instance validation if
  the product of schema and response weights exceeds 100,000. For exact, limit the run of
  consecutive characters with nonzero combining class to 256 before NFC. Refuse an
  over-limit reference value at launch. For an answer, a weight or combining limit gives
  `evaluation_limit` with null `passed`. These guards bound inputs, without promising a
  CPU deadline. Snapshot the profile version and configured JSON and schema bounds for
  every checked run. Changing execution semantics requires a new profile.
- Persist the immutable rule positions in `experiment_checks` and exactly one
  `check_results` entry per position and succeeded result. Store only generation, nullable
  pass and a bounded detail code with their identities. An evaluator fault gives
  `evaluator_error` and null pass. A row is evaluated if all rule outcomes are present and
  non-null. Passing requires every outcome true. Quality is passed/planned, coverage is
  evaluated/planned and pass rate is passed/evaluated. With no evaluated rows pass rate is
  unavailable. With no checks all three metrics are unavailable. Never backfill old runs.
- Evaluate full answers in the current worker, outside database locks and provider latency.
  Commit outcomes with their guarded result transition and existing accounting. The
  deferred seal also requires a stored answer (empty string allowed) and, for a checked
  priced success, the matching measured actual. Missing usage is a provider response
  error under section 1. Estimated failures and unknowns still settle at close. Retries,
  authorization, Stop and settlement use execution outcomes only. A receipt includes the
  exact evaluation set. Never re-evaluate a committed response or send an extra provider
  request to resolve an uncertain write. Preserve uninitialized positions on Stop.
- Ship revision 0015 with compatible API, worker and web after draining older processes.
  A downgrade must refuse to discard any checked experiment, even before initialization.
  Authorized deletion cascades to both tables without deleting financial history.

### 4. Entities, statuses and job granularity
- `experiments`: project, dataset, status (`draft`, `queued`, `running`, `cancelling`,
  `cancelled`, `completed`, `completed_with_errors`, `failed`), caps (section 8), the estimate
  at launch, `created_by`.
- `experiment_cells`: (provider, model) x prompt version x parameters; status.
- `results`: cell x dataset item, `UNIQUE (cell_id, dataset_id, item_idx)`; status `pending`,
  `running`, `succeeded`, `failed`, `unknown`, `cancelled`, `not_run`; attempts; output text;
  usage; latency; price snapshot; cost; provider request id; error code.
- All tenant-scoped with `org_id` and composite foreign keys (ADR-0004). Dataset items are
  referenced by `(dataset_id, item_idx)` and must stay immutable (ADR-0005).
- **One job per cell** (ADR-0003: one job kind, one worker process). Row
  progress lives in `results`; a job that is picked up again (after a crash or shutdown)
  continues with the cell's `pending` rows.

#### Matrix runs (revision 2026-12-17, PR-5a)

These rules apply to the current launch and take precedence over earlier stage projections
in sections 2, 4, 8–12 and 14. Checks are specified in section 3. Ranking remains separate work.

- Members can list prompt version metadata, explicitly open a version, copy it into a new
  prompt and run it inside its project. Only the prompt author, an admin or the owner can
  append. A project lock serializes version allocation. An outdated latest version returns
  409. A member cannot remove someone else's or an unattributed version by deleting the
  project. A role check precedes reading the bounded JSON body of each affected POST.
- Use the Cartesian product of distinct model keys and immutable version IDs on the same
  complete dataset. Temperature is fixed at zero. One output cap H must fit every model.
  Development fake runs have one local model and no ledger entries. Priced runs require
  active models and an admitted BYOK revision. Mixing the two modes is refused.
- For C cells and R rows, B = C × R is the number of base calls. Enforce C ≤
  `max_cells_per_experiment` (at most 12) and B ≤ L = `max_calls_per_experiment` (at most
  20,000). Charge storage capacity for B outputs in either mode. Count all cells at their
  configured bound until the experiment finishes, then use actual stored output bytes.
- Estimate all prices from one catalog snapshot and one batched pass over the dataset.
  For each cell i, reserve the sum of its R row estimates rounded up separately to 12
  decimal places in USD. Retries consume authorization capacity. They do not multiply this
  reservation. The rate estimate groups versions by model, takes the longer RPM or TPM
  duration per group, then the longest group. It excludes queuing, retries, latency and
  daily pauses. An estimate writes no holds.
- All new priced web launches, including 1×1, send the estimate fingerprint. Recompute the
  quote before taking the organization lock and verify mutable conditions under the lock.
  On changed pricing require a new confirmation. Keep legacy scalar requests for one cell.
  A replay compares the original project, dataset and full set of model, version and H
  tuples before checking current admission. The first name persists. A lost response can
  be checked by UUID. Manual replay also requires the original in-memory request and
  matching session, user, role and dataset context.
- Admit the total reserve under one pool lock and insert one experiment, C cells, C jobs
  and one original reservation per priced cell in a single transaction. Materialize rows
  when each worker claim initializes its cell. Keep one production worker instance.
  Each priced cell settles independently under its live claim using the section 9
  equations. Its remaining balance cannot cover another cell.
- With estimated input I for a row including budget overhead, write Aᵢ = min(9R, L) and
  Tᵢ = Aᵢ × maxᵣ(Iᵢᵣ + H) in each priced cell snapshot. Also persist identical shared caps
  G = min(9B, L) and T = min(ΣTᵢ, G × maxᵢᵣ(Iᵢᵣ + H)). A legacy single snapshot can use its
  original local limits. Under the organization and experiment locks count all committed
  attempts and their estimated tokens, including pending retries and unknown outcomes.
  Apply both sets of caps before each authorization. Early retries can leave later cells
  with `cap_exhausted` and `not_run` rows. Partial coverage prevents a recommendation
  for the affected cell. There is no slot allocation or fairness between cells.
- A failure affects its cell. Keep the parent running while work remains, or cancelling
  after Stop. The last terminal transition sets the parent finish time. All completed gives
  completed, all failed gives failed, any cancelled gives cancelled, and other combinations
  give completed_with_errors. Preserve a fatal outcome of an already authorized call even
  during cancellation. Publish the transition, settlement and job completion atomically.
- For a wholly queued experiment the API releases every unused original before changing
  statuses, even if a job was claimed but has yet to initialize. Otherwise Stop prevents
  further authorizations and the worker finishes every outstanding job. Previously
  authorized requests may still start. A stopped worker delays completion of mixed Stop.
- History pages experiments before joining cells. Each item reports known settled or
  recorded actuals, their basis, missing cost and open reservations separately. Detail
  returns all configurations and the selected cell's row page from one database snapshot.
  The legacy cell field remains available on single runs. Terminal rows include cancelled
  and not_run results. Positions never materialized due to cancellation are separate and
  keep the resolved fraction below 100%.
- Deploy migration 0014, API, worker and web together. Quiesce older processes before
  admitting matrices. The ledger retains deleted priced identities. RLS rejects their
  recreation and validates the aggregate parent at each worker close. Downgrade fails
  transactionally on any live multi-cell experiment or multiple retained originals for
  one experiment. After such usage keep the compatible schema and fix forward.

#### Comparison within one experiment (revision 2026-12-17, PR-5c)
- Keep the immutable dataset and check set fixed. Show every model and prompt version.
  Quality uses passed / planned, coverage uses evaluated / planned and pass rate uses
  passed / evaluated. A zero denominator or an unchecked run has no corresponding rate.
  Equal partial coverage can refer to different rows, especially after authorization caps.
- Recommend only from a current multi-cell Results snapshot with checks, a completed or
  completed_with_errors parent, all cells terminal and all reservations closed. Exclude
  simulations. A candidate must have completed successfully with every row successful
  and evaluated, no missing checks, evaluator or limit errors and a complete measured
  nominal actual. Measured zero qualifies. Unmeasured zero, estimates, mixed, unknown
  or incomplete costs do not. Keep these rows visible with reasons.
- Admit a candidate when `100 * passed >= minimum * planned`. Compare total nominal
  actuals in trillionths of a dollar using exact integers. Award Best value to **all**
  minima before filtering or sorting. This decision applies only to this experiment,
  dataset, checks and threshold. Nominal cost is independent of the provider's bill.
  Latency and execution progress do not change the recommendation.
- Add a latency summary per cell to paged Results only. Calculate discrete p50 with
  PostgreSQL `percentile_disc(0.5)` [40] over all nonnegative recorded latencies of
  successful results, independently of check outcomes. Take rank ceil(n/2) starting at
  one, the lower median for even n. Report n against all successes and null for no
  observations. These timings cover the successful call or local simulation. Exclude
  queueing, previous attempts, evaluation and settlement.
- Aggregate in the existing statement, separate from ledger and check joins. Fetching
  every result page would mix snapshots and transfer up to 20,000 answers. The client
  decides locally over at most 12 summaries. No persisted ranking or threshold is needed.

### 5. Worker behaviour
- **Fairness between organizations**: the claim takes the queued job of the organization with
  the fewest running jobs (expired leases not counted), oldest first, under the
  per-organization limit (ADR-0003); so one organization's long experiment does not starve
  another's. For one worker process with a small concurrency (`worker_concurrency` cells at a
  time) this is enough; weighted fairness is out of scope.
- **Recovery rests on the lease and the heartbeat only, never on the worker running code at
  exit.** While it works on a job the worker extends `lease_until` to now +
  `job_lease_seconds` every `job_heartbeat_seconds` (a separate task, so a slow provider call
  does not stop it). A job whose lease has expired is claimable again, whatever happened to the
  process (killed, out of memory, power loss, a hung event loop). On that next claim, in the
  claim's follow-up tenant transaction, rows left `running` become `unknown` (the request may
  have been sent) and the cell continues with its `pending` rows.
- **Poison jobs**: `job_queue.attempts` counts **only claims that take over an expired lease**
  (the row was still `running`), which is what a crash looks like; a claim of a `queued` row,
  including one put back by a graceful shutdown, does not count. The claim decides this alone,
  in its own `UPDATE` (`attempts = attempts + (state = 'running')::int`, the right-hand side
  seeing the old row), so nothing at shutdown has to undo a count (ADR-0003). A claim that
  brings `attempts` to `job_poison_after_lease_expiries` ends the job as `failed` with
  `job_attempts_exhausted` instead of running it; its cell is `failed`; leftover `running`
  rows become `unknown`, its remaining `pending` rows `not_run`.
- **Ownership fence (two workers on one job, revision 2026-12-06)**: every claim increments
  `job_queue.claim_token` (monotonic, never decremented) and returns it. A worker that was
  paused longer than the lease (a stopped VM, a debugger, a blocked event loop) may wake up
  after another worker claimed its job. Every worker write to tenant data holds the queue row
  `FOR UPDATE` and requires its `running` state, current token and live lease. The worker takes
  the experiment and cell locks before the queue lock. Stop locks the experiment before
  checking the author and changes the cells only after the experiment. Claim and heartbeat
  lock the queue without acquiring tenant row locks. The queue lock holds ownership stable
  until the transaction ends. The commit of `pending → running` under these locks authorizes
  one call. A call may start after a Stop response if the process paused after authorization.
  The worker saves that call's outcome as long as it still owns the job. A `cancelling`
  experiment grants no further authorizations. Finalization checks the experiment under the
  same lock. Provider calls run outside these transactions. Grants: `FOR UPDATE` needs `UPDATE` privilege on the
  table [39] and the row must pass the worker's `SELECT` and `UPDATE` policies on `job_queue`
  (ADR-0003), which it already has. Why `claim_token` and not `attempts` as the token:
  `attempts` no longer changes on every claim, so after a graceful re-queue two successive
  owners would hold the same value.
- **Shutdown (an optimization, not needed for correctness)**: on a stop signal the worker stops
  claiming, lets calls in flight finish within their deadline, writes their outcomes, sets its
  jobs back to `queued` (clear `lease_until` under the ownership fence, leaving `attempts`
  untouched) and exits, so the next worker does not wait for
  the lease to expire. If the shutdown deadline expires with a call in flight, the worker
  marks its row `unknown` and re-queues the job in the same transaction (revision 2026-12-06).
  `SIGTERM` / `SIGINT` on Linux; on Windows (development only)
  `CTRL_C_EVENT` handling is **unverified** and not relied on: without it, a stopped dev worker
  is recovered by the lease like a crashed one.
- **A hung provider call**: the read timeout is per chunk, so each call also runs under an
  overall deadline (`anyio.fail_after(connect + write + read + call_deadline_margin_s)`); a
  call past the deadline is cancelled and its row is `unknown` (the request was sent).
- Tests: **a worker process killed hard** (`Process.kill()`: `SIGKILL` on Linux,
  `TerminateProcess` on Windows; no handler runs) in the middle of a cell, with a fake provider
  that holds one call open: after `job_lease_seconds` a second worker claims the job, the row
  that was in flight is `unknown`, the other rows complete, the experiment reaches a terminal
  status and the ledger balances (section 9); a job killed hard `job_poison_after_lease_expiries` times
  ends as `job_attempts_exhausted`, while **the same job stopped gracefully `job_poison_after_lease_expiries
  + 3` times** (re-queued each time) still completes, its `attempts` at 0; and **a paused
  worker**: worker 1 holds a call open past the lease (the fake provider waits on an event),
  worker 2 claims the job and goes on, then worker 1 receives its answer: its fence finds no
  row, and the results, check results, ledger and cell status are exactly as if worker 1 had
  never woken (compared row by row), and its next heartbeat updates nothing. The tests use a
  short lease from settings.

### 6. Errors, retries, unknown outcomes
| Outcome | Our error | What the worker does |
|---|---|---|
| `429` with `retry-after` up to `rate_limit_max_single_wait_s` | `RateLimited(retry_after)` | treated as not processed [assumed for paid tiers; measured on the free tier, section 7]; waits and retries, **bounded**: at most `rate_limit_max_consecutive` consecutive `429`s and at most `rate_limit_max_total_wait_s` of total waiting per row, after which the row is `failed` with `rate_limited` (not `unknown`: it was not processed) |
| `429` with the remaining daily requests at 0 and `x-ratelimit-reset-requests` further away than `rate_limit_daily_reset_threshold_s` | `RateLimited` | the cell stops with `rate_limit_daily_exhausted`, no retry; remaining rows `not_run` |
| `429` whose `retry-after` is above `rate_limit_max_single_wait_s` (and the daily-requests row does not apply) | `RateLimited` | **the cell stops** with the neutral `provider_limit_wait_too_long`, no retry; remaining rows `not_run`. The cause may be the daily token limit (TPD), a request above the TPM, or something else: the code says only that the provider asked for a longer wait than we accept |
| `413` | `RequestRefused` | the row `failed` with `request_refused_by_provider`, no retry; **the cell continues**. After `provider_refusal_stop_after` such refusals in a row (a success resets the count) the cell stops with `request_refused_by_provider` and its remaining rows are `not_run`, since every larger row would likely be refused too. Groq documents `413` only as "The request body is too large" [7]; whether a request above the TPM gets a `413`, a long `429` or something else is not verified (section 15), and each case has its row here |
| `498`, `5xx` | `ProviderUnavailable` | with `charges_on_5xx = False` (Groq [7]): retry with backoff, at most `provider_unavailable_max_retries` times, nothing charged; with `unknown`: the row `unknown` (no automatic retry, stored estimate charged) |
| `401`, `403` | `KeyRejected` | the key is marked `invalid` (ADR-0007); the cell stops; remaining rows `not_run` |
| `404`, or `400` saying the model does not exist | `ModelUnavailable` | the whole cell stops like `KeyRejected` (every row would fail the same way); remaining rows `not_run`; the price table entry is flagged for `prices check` |
| other `4xx`, `3xx` | `RequestRejected(code)` | the row `failed`, no retry |
| timeout after sending, connection lost after sending, the call deadline | `OutcomeUnknown` | the row `unknown`, **not retried automatically**; its stored estimate recorded |
| `ConnectTimeout`, `ConnectError`, `PoolTimeout` (no connection from the pool) | `ProviderUnreachable` | not sent, safe to retry with backoff |
| invalid JSON or missing fields | `ProviderResponseInvalid` | the row `failed`; the call may have been billed, so its usage (if any) is charged |

**Budget for refusals**: a `429` (any of the rows above) and a `413` are not processed, so
their `actual` is 0 [assumed for paid tiers, section 15]: no `actual` entry is written for the
attempt, and the row's share of the reservation returns with the closing `release`
(section 9). That holds for a `413` row that fails while the cell continues and for the rows
left `not_run` when a cell stops.

Tests for the bounds: a fake provider that answers `429` with `retry-after: 1` forever ends
the row as `failed` / `rate_limited` after `rate_limit_max_consecutive` attempts; one that
reports 0 remaining daily requests with a reset 2 hours away stops the cell with
`rate_limit_daily_exhausted`; one that answers `429` with `retry-after: 3600` stops the cell
with `provider_limit_wait_too_long` after a single call; one that answers `413` for one large
row fails that row with `request_refused_by_provider` and completes the others; one that
answers `413` always fails `provider_refusal_stop_after` rows and stops the cell with the
rest `not_run`; one that alternates `413` and success never stops the cell. In each case the
ledger shows no `actual` for the refused calls and balances after the close.

Groq documents no idempotency key [2]: a repeated call after an unknown outcome may be billed
twice on a paid key. **Retrying `unknown` rows is only a manual action** on the experiment,
with a warning that they may be billed twice; until then they count in the budget at the upper
bound, and the manual retry takes a new reservation (section 9).

### 7. Rate limits on the free tier
- A limiter per (organization, provider, model) in the worker; requests wait instead of
  failing. **It lives in the worker process's memory, so it is correct only while there is one
  worker process** (ADR-0003's minimal scope). A second process would need a shared limiter
  (for example a row per key in Postgres) — a new decision, not built. What feeds it (live session):
  - **RPM**: from the model configuration only (no header carries it) and from `retry-after`
    on a `429`;
  - **RPD**: `x-ratelimit-limit|remaining|reset-requests` (also present on a `429`);
  - **TPM**: `x-ratelimit-*-tokens` on successful responses (absent on a `429`). The limiter
    does **not** use the budget estimate (bytes + overhead overestimates about 5 times:
    6.9 KB gave 1278 tokens live). It reserves a realistic estimate,
    `ceil(utf8_bytes / limiter_bytes_per_token) + limiter_overhead_tokens + max_output_tokens`,
    where `limiter_bytes_per_token` is tiktoken's stated average ("each token corresponds to
    about 4 bytes" [37]; [assumed] for Groq's tokenizers, consistent with the live 6.9 KB ->
    1278 tokens, about 5.4 bytes per token) and `limiter_overhead_tokens` is per model in the
    price table (gpt-oss about 70 [measured]: 97 prompt tokens for a 110-byte question);
    after the call it settles the reservation with the actual `total_tokens`, which is what
    the provider subtracts.
- At launch: `422 request_exceeds_tpm` if `max_output_tokens` alone is above the model's TPM
  (no request of that cell could ever start); a warning (not a refusal) if the realistic
  estimate plus `max_output_tokens` of the largest row is above the TPM; and a warning if the
  experiment's limiter estimate (the sum of the realistic per-call estimates) for one model
  is above that model's `tpd`: the provider's daily token limit will probably stop it with
  `provider_limit_wait_too_long` before the end. A request the provider still refuses is
  handled by the `413` and long-`429` rows of section 6.
- Per-model limits (`rpm`, `tpm`, `rpd`, `tpd`) are entries of the price table, not settings;
  for the `gpt-oss` models `rpm`, `tpm` and `rpd` are [measured] on the free tier (live
  session) and `tpd` = 200,000 is [unverified]: it comes from the documentation's table that
  mixes the Developer and Free tabs [6] and is on the first-live-call list (section 15).
- With the `gpt-oss` models' 30 RPM, 8K TPM, 1K RPD and 200K TPD, a 3-prompt x 100-row
  experiment (300 calls of about 1K tokens, about 300K tokens) is TPM-bound at about 8 calls a
  minute, but it **does not fit a day**: the TPD stops it after about 200 calls (about 25
  minutes), and the remaining rows are `not_run`. The estimate before launch shows the
  expected duration and the TPD warning above; on the free tier such an experiment is split
  (fewer rows or prompts) or run with a paid key.
- On the free tier a `429` did not reduce the remaining daily requests [measured]; for paid
  tiers "a `429` is not charged" is [assumed] and on the first-live-call list (section 15).

### 8. Caps
- Platform limits: at most `max_cells_per_experiment` cells and `max_calls_per_experiment`
  calls per experiment. The UI offers much smaller defaults (`ui_default_*`, section 14).
- Hard caps, always required at launch: **maximum calls and maximum tokens**. A **money cap**
  only when every cell's model has a known price; it equals the reservation (section 9).
- A model without a published price (e.g. `allam-2-7b`, which `GET /models` lists without
  `pricing`): its cost is "unknown"; **only owner and admin** may launch an experiment with
  such a cell (a member gets `403 unpriced_model_requires_admin`), only with a token cap; it
  takes no money from the pool (there is nothing to compute) and is marked **"outside the
  budget"** in the UI and in the API response (`budget: "outside"` on the cell), with the note
  that the provider may still bill it. In stage 3 such models are excluded from "best by
  price" unless the user enters a price.

### 8a. The price table
- A data file in the repository with a `version`; per entry `provider`, `model`,
  `input_usd_per_token`, `output_usd_per_token`, `cached_input_usd_per_token` (nullable;
  decimal strings, the unit Groq's `GET /models` uses, so no conversion), `verified_at`,
  `source_url`, plus the model facts the UI and the worker need (`context_window`,
  `max_completion_tokens`, `output_modalities`, a `reasoning` flag, `rpm`, `tpm`, `rpd`, `tpd`,
  `limiter_overhead_tokens`, `budget_overhead_tokens`). Per-model values live here, platform
  values in the settings of section 14: these two are the only places.
- **Seeded from the provider's model list** (Groq: `GET /models` returns prices in USD per
  token, live session): `benchpress prices pull <provider>` writes entries with `verified_at`
  and the source (`GET /openai/v1/models` plus the documentation page);
  `benchpress prices check` compares the table with the endpoint and fails on any difference.
  Both are **manual commands, not CI** (they need a key): they use the same adapter and client
  as the worker (`trust_env=False`, no cookies, no redirects), read the key from the
  developer's environment (prompted without echo when missing; never an argument, so it is not
  in shell history or the process list) and never log it. The provider's data is untrusted:
  prices are parsed from strings into `Decimal` (never `float`), validated (non-negative, at
  most 12 decimal places, at most `price_sanity_max_usd_per_token`), and a price change is a
  diff of the table
  file that a human reads in review, never a silent update. Entries without `pricing` get
  `null` prices.
- The model list in the UI is the table's entries that are `active` with `"text"` in
  `output_modalities` (observed in the live response; not in the documentation pages read).
- Each result row stores a snapshot: the three prices, the table version and the cost from its
  usage (`prompt_tokens` and `completion_tokens`, which already include reasoning; cached input
  at its own price only when the provider reports it).
- **Money: one representation, USD as an exact decimal.** In Postgres `NUMERIC(24, 12)`
  (prices per token and amounts alike), in Python `Decimal`, in the API and in the price table
  file a **decimal string** (for example `"0.000000075"`), never a JSON number or a `float`.
  There is no integer unit (no micro- or pico-USD) anywhere. Reasons: Groq's prices are below a
  micro-dollar per token (`gpt-oss-20b` input 0.000000075 USD, cached 0.0000000375 USD [5]);
  `NUMERIC` is "especially recommended for storing monetary amounts and other quantities where
  exactness is required", and addition and multiplication "yield exact results" [34] (its
  slowness against integers does not matter at our volumes); asyncpg returns it as `Decimal`
  [35]; SQL sums stay exact; 12 decimal places hold every price seen (the pull rejects more).
  The Pydantic response models declare these fields as `Decimal` with string serialization,
  and the UI treats them as strings (it formats them, never does arithmetic on them); that the
  generated client types them as `string` is [unverified], checked in the implementation PR.
  Rules: the cost of a call (integer tokens x price) is exact; a **reservation is rounded up**
  to 12 decimal places (never down); `actual` is stored exactly. Tests: a 1-token call to
  `gpt-oss-20b` costs exactly 0.000000075 USD and a 1-token cached input 0.0000000375 USD; the
  API returns both as those strings.

### 9. Budget
- **Stage 2 (built)**: one pool per organization. Owner and admin set it (a sensitive action:
  re-authentication); any member may launch while the pool has enough left and within the
  experiment's caps. An organization whose pool was never set has 0, so nothing with a known
  price can run until an owner or admin sets it.
- **Target model (direction only, not built)**: the owner sets the organization's budget; an
  admin spends from it and allocates parts to members; changing the pool or an allocation is
  sensitive; an admin cannot raise the pool.
- **`budget_ledger`** (tenant-scoped, RLS, append-only for the app: `INSERT` and `SELECT`
  only), from day one: `id`, `org_id`, `experiment_id` (nullable, **a soft reference without a
  foreign key**: the ledger is append-only, and a cascade or `ON DELETE SET NULL` would
  rewrite its rows), `actor_user_id` (nullable for the worker), `kind` (`pool_set`, `reserve`,
  `actual`, `release`), `amount_usd` (`NUMERIC(24, 12)`), `price_table_version`,
  `created_at`. The ledger is **the single source of the balance**.
- **The balance**: `available = pool - sum(reserve) + sum(release)`, where `pool` is the amount
  of the organization's latest `pool_set` entry (the total budget it set; 0 if none). `actual`
  entries are not subtracted: they spend money already held by a `reserve`, and the `release`
  that closes the reservation returns `reserve - actual`, so after an experiment closes its
  net effect is exactly its `actual`. Tests: the balance before a launch, during the run (it
  stays at `pool - reserve` however many `actual` rows are written) and after it closes
  (`pool - sum(actual)`).
  Per-person allocations later add entries of new kinds and a nullable `allocated_to_user_id`
  column, with no rewrite of existing rows.
- **Reservation at launch**, atomic: in the launch transaction lock the organization's row in
  `budget_pools` (`SELECT ... FOR UPDATE`). **`budget_pools` is only the lock row**: one row
  per organization (`org_id` and `created_at`, no amount), created with the organization or on
  the first `pool_set`; setting the pool locks it too. Then compute the balance from the
  ledger, refuse with `409 budget_insufficient` if the experiment's upper estimate exceeds
  it, otherwise insert the `reserve` entry and the experiment's jobs. Two simultaneous
  launches are serialized by the row lock; a race test like the last-owner one (ADR-0004).
- **Reservation and settlement (revision 2026-12-09).** A reservation uses a conservative
  estimate computed from the rendered input, configured model overhead, output cap and
  reviewed price snapshot. The stored per-call estimate values an outcome whose usage is
  unavailable. Provider usage and charges can exceed that estimate. Record the full measured
  nominal cost, including any excess.
- When measured cost exceeds its row estimate, or observed input or output exceeds its
  reserved cap, stop admitting calls for that cell. Under the current ownership fence, settle
  the result, finalize all unknown and failed estimated amounts, and close atomically.
  For original reserve R and summed measured and estimated actuals A, append one overrun
  reserve of O = max(A − R, 0) when positive. Append exactly one release of R + O − A,
  including zero. Replays verify the existing accounting.
- Serialize admissions, pool changes and terminal settlement within the organization.
  Previously admitted queued and running experiments retain their original holds and can use
  their remaining approved shares. New priced launches require sufficient available funds.
  A negative available balance is a deficit in the organization's internal nominal budget.
  It creates no amount payable to BenchPress. Increases may cover a deficit in part.
  A decrease requires a nonnegative resulting available balance. Repeating an accepted
  operation returns its original revision and the current balance.
- Each committed POST authorization consumes one slot, including the first and one lost
  before dispatch. Limit each row to nine and each experiment to 20,000 such authorizations.
  A new attempt requires a durable, classified safe outcome. Unverified HTTP refusal policies
  remain disabled for retry. A new experiment takes a fresh reserve.
- Budget events (`pool_set` with the actor, reservations, releases) are the ledger itself,
  readable for the audit; a general audit log stays stage 5.

### 10. Cancellation, partial results, progress
- Cancel sets `cancelling`; the worker checks it before each call, lets the call in flight
  finish; remaining rows `cancelled`; the reservation is reconciled. Results so far stay.
- (revision 2026-12-17, PR-5a) See section 4 for queued and mixed cancellation. Both
  paths lock the experiment before its cells. The worker advances a single cell, then
  recomputes the parent under the same lock. Stopping a cancelling or finished experiment
  returns its current state.
- Who: the experiment's author or an admin/owner (the rule of project edits).
- Progress by polling (ADR-0006: TanStack Query with a refetch interval while running); SSE
  later through `LISTEN`/`NOTIFY` (ADR-0003).

### 11. Stored responses and quota
- Stored per result: the output text up to `stored_output_max_bytes` with a `truncated` flag
  beyond, usage, finish reason, provider request id, timings. Not stored: the full raw JSON,
  reasoning text, request headers.
- A quota of `org_storage_quota_bytes` per organization for stored outputs: a launch whose
  upper bound (calls x `stored_output_max_bytes`) would exceed the remaining quota is refused
  with `409 storage_quota_exceeded`.

### 12. Deleting
- Deleting a dataset that experiments use: `409 dataset_in_use` with the list of blocking
  experiments (id and name) in the error details; a new code in
  `packages/api-client/error-codes.json` and its handling in the dataset page of `apps/web`.
  PR-2a: the code without the list (the list comes with the experiments list of the
  project). The foreign keys from experiments and results to datasets cascade, so a project
  delete never depends on the order of its cascades; the protection is the service, the
  only code that deletes a dataset: it locks the row and checks for experiments.
- Deleting a project or an experiment: cascades to prompts, experiments and results (a project
  is confirmed by typing its name, as today); running experiments are stopped first: the API
  answers `409 experiments_running` until none runs, and the UI offers "Stop runs".
  Deferred to the budget PR: without a reservation there is nothing to close, and the
  cascade removes the job, so the worker's ownership fence stops a running cell (PR-2a). A
  member deletes their own project only while it holds no one else's experiments or
  prompts (`409 project_has_foreign_runs`, as for datasets). The
  budget ledger keeps its rows untouched (`experiment_id` is a soft reference without a
  foreign key, section 9), so the organization's balance does not change when history is
  deleted; a ledger row may then name an experiment that no longer exists.

### 13. OpenRouter and Gemini
- **OpenRouter** (evaluated, not built): the same adapter; base URL `https://openrouter.ai/api/v1`
  (to be confirmed). A comparison pins the upstream: `provider: {order: [<slug>],
  allow_fallbacks: false}`, and each result stores the upstream that served it (field to be
  confirmed), because latency and price depend on it [21]. Its model prices are copied into our
  table with `verified_at`; `:free` variants are priced in our table at the paid variant's
  rate for the nominal cost, and their 50 or 1,000 requests a day [20] feed the limiter. The
  5.5% credit fee is a note, not part of the per-token cost.
- **Gemini: blocked until a legal review for the EEA, the UK and Switzerland** [25]. Not built
  in stage 2.

### 14. Settings: every chosen value in one place
All platform values of ADR-0003, ADR-0007 and this ADR are fields of **one Pydantic settings
class, `RunSettings`** (env prefix `BENCHPRESS_RUN_`), defined once and imported by the API and
the worker; the text of the three ADRs names the setting, not the number. Per-model values
(prices, `rpm`, `tpm`, `rpd`, `tpd`, overheads, the `reasoning` flag) live in the price table file
(section 8a). Nothing else holds a limit. Not settings: format constants (AES-256-GCM, 12-byte
nonces, `NUMERIC(24, 12)` and its 12 decimal places, JSON Schema Draft 2020-12).

Tags: **[chosen]** our choice, changeable by the setting; **[measured]** observed in the live
Groq session or the Postgres experiment of 2026-11-19; **[assumed]** an assumption about
external behaviour that no document or measurement backs; **[unverified]** documented or
reasoned, not yet confirmed where it matters.

| Setting | Default | Tag | Basis | Where |
|---|---|---|---|---|
| `http_connect_timeout_s` | 5 | [chosen] | | 0008 s.1 |
| `http_read_timeout_s` | 60 (per chunk) | [chosen] | | 0008 s.1 |
| `http_write_timeout_s` | 10 | [chosen] | | 0008 s.1 |
| `http_pool_timeout_s` | 5 | [chosen] | | 0008 s.1 |
| `call_deadline_margin_s` | 5 (deadline about 80 s) | [chosen] | | 0008 s.5 |
| `worker_concurrency` | 4 cells | [chosen] | | 0008 s.5 |
| `max_running_per_org` | 2 jobs | [chosen] | | 0003 |
| `job_lease_seconds` | 90 | [chosen] | at least 3 heartbeats; independent of the call deadline, the heartbeat runs beside the call | 0003, 0008 s.5 |
| `job_heartbeat_seconds` | 30 | [chosen] | | 0003, 0008 s.5 |
| `job_poison_after_lease_expiries` | 2 | [chosen] | counts only claims of an expired lease; 2 equals the earlier "third claim fails" | 0003, 0008 s.5 |
| `provider_refusal_stop_after` | 3 consecutive `413` rows | [chosen] | | 0008 s.6 |
| `job_cleanup_batch_size` | 1000 rows | [chosen] | | 0003 |
| `job_poll_seconds` | 0.25 s | [chosen] | Idle queue poll interval | PR-2b |
| `worker_shutdown_grace_seconds` | 30 s | [chosen] | Grace period for an authorized call during shutdown | PR-2b |
| `fake_delay_seconds` | 0 s | [chosen] | Configurable dev delay for Stop and recovery | PR-2b |
| `fake_call_timeout_seconds` | 80 s | [chosen] | Overall deadline of a fake call | PR-2b |
| `rate_limit_max_consecutive` | 5 | [chosen] | | 0008 s.6 |
| `rate_limit_max_total_wait_s` | 600 per row | [chosen] | | 0008 s.6 |
| `rate_limit_max_single_wait_s` | 60 | [chosen] | a per-minute limit resets within a minute; Groq sent `retry-after: 2` [measured] | 0008 s.6 |
| `rate_limit_daily_reset_threshold_s` | 600 | [chosen] | | 0008 s.6 |
| `provider_unavailable_max_retries` | 3 | [chosen] | | 0008 s.6 |
| `limiter_bytes_per_token` | 4 | [assumed] | tiktoken's stated average [37]; live 6.9 KB -> 1278 tokens is about 5.4 [measured] | 0008 s.7 |
| `limiter_overhead_tokens_default` | 128 | [chosen] | gpt-oss about 70 [measured], stored in its price entry | 0008 s.7 |
| `budget_overhead_tokens_default` | 512 | [chosen] | covers the chat format's special tokens and default system text [38]; not measured beyond gpt-oss | 0008 s.9 |
| `max_output_tokens_cap` | 16,384 | [chosen] | | 0008 s.2 |
| `prompt_text_max_bytes` | 65,536 (64 KiB) each, system text and user template | [chosen] | PR-2a | 0008 s.2 |
| `reasoning_default_max_output_tokens` | 4096 | [chosen] | 2000 left the answer empty [measured] | 0008 s.2 |
| `max_cells_per_experiment` | 12 | [chosen] | the human, 2026-11-19 | 0008 s.8 |
| `max_calls_per_experiment` | 20,000 | [chosen] | the human, 2026-11-19 | 0008 s.8 |
| `stored_output_max_bytes` | 16,384 (16 KiB) | [chosen] | the human, 2026-11-19 | 0008 s.3, s.11 |
| `org_storage_quota_bytes` | 524,288,000 (500 MiB) | [chosen] | the human, 2026-11-19 | 0008 s.11 |
| `max_checks_per_experiment` | 4 | [chosen] | 0 disables new checks | PR-5b |
| `json_check_max_bytes` | 65,536 (64 KiB) | [chosen] | | 0008 s.3 |
| `schema_max_bytes` | 16,384 (16 KiB) | [chosen] | | 0008 s.3 |
| `schema_max_depth` | 10 | [chosen] | | 0008 s.3 |
| `price_sanity_max_usd_per_token` | `"0.001"` (1,000 USD per 1M tokens) | [chosen] | the highest price seen is 0.000004 [5] | 0008 s.8a |
| `key_check_connect_timeout_s` | 3 | [chosen] | | 0007 |
| `key_check_total_timeout_s` | 5 | [chosen] | | 0007 |
| `provider_key_max_length` | 512 characters | [chosen] | | 0007 |

Per-model values of the price table that the worker and the launch checks use, for the
`gpt-oss` models on Groq's free tier:

| Price-table field | `gpt-oss-20b` / `-120b` | Tag | Basis |
|---|---|---|---|
| `rpm` | 30 | [measured] | the `429` text, live session |
| `tpm` | 8,000 | [measured] | `x-ratelimit-limit-tokens`, live session |
| `rpd` | 1,000 | [measured] | `x-ratelimit-limit-requests`, live session |
| `tpd` | 200,000 | [unverified] | documentation table mixing tiers [6]; section 15 |
| `limiter_overhead_tokens` | 70 | [measured] | 97 prompt tokens for a 110-byte question |

The launch form's defaults (2 models x 2 prompts x 50 rows, [chosen]) are presentation, not a
limit: they are the one value kept in `apps/web`, and the server enforces only the settings
above.

### 15. To check on the first live call
Assumptions the code is built to survive, to be confirmed with the first real (paid or free)
key and noted in this ADR when seen:
- **A `429` is not charged on a paid tier** [assumed; on the free tier it did not use the daily
  quota, measured]. Only an approved no-processing profile may treat a `429` as `actual` 0 with its share
  returned by the closing `release` (section 6). If it turns out to be charged, a `429` row
  becomes an `unknown`-style estimated charge.
- **What a single request above the model's tokens per minute gets** (`413`, a `429` with a
  long `retry-after`, or something else) [unverified]. A `413` fails the row with
  `request_refused_by_provider` and stops the cell after `provider_refusal_stop_after` in a
  row; a long `429` stops the cell with `provider_limit_wait_too_long` (section 6); whether
  that answer is charged is part of the same check.
- **The `tpd` of the `gpt-oss` models** (200,000 [unverified]): check the value, and what the
  provider answers when it is used up (expected: a `429` with a long `retry-after`, so
  `provider_limit_wait_too_long`), against the account's limits page or the response headers.
- **Cached input tokens in `usage`** (`prompt_tokens_details.cached_tokens`) [unverified; not
  seen in two identical requests].

## Consequences
- New dependencies (approved by the human): `cryptography==50.0.2` (2026-09-30, ADR-0007),
  `jsonschema==4.26.0` (2026-01-07), `referencing>=0.28.4` (direct import for explicit
  registries [30], revision 2026-12-17, PR-5b), and `httpx2` by a rule rather than a pin here: **the newest
  version older than 7 days, with PEP 740 provenance when one exists** (`httpcore2` comes
  transitively at the version `httpx2` pins; the lock's hashes are checked in the PR). The
  pin is set in the implementation PR: 2.16.1 and 2.16.2 (2026-11-16, the first signed ones
  [12]) pass the quarantine on 2026-11-23. No `openai` SDK.
- Release quarantine for Python dependencies: `[tool.uv] exclude-newer = "7 days"` (durations
  since uv 0.9.17; per-package `exclude-newer-package` since 0.8.4; local uv is 0.13.7) [31].
  The duration is stored as a timestamp in `uv.lock` at resolve time [32]. **Bypass for an
  urgent security fix**: `exclude-newer-package = { <package> = false }` for that package only,
  with a comment naming the advisory, removed in the next PR after 7 days.
- New tables with RLS and composite keys, the worker app, new pages in `apps/web`, new error
  codes (`dataset_in_use`, `experiments_running`, `budget_insufficient`,
  `storage_quota_exceeded`, `schema_keyword_not_allowed`, `prompt_column_missing`).

## New error codes (all three ADRs)
For `packages/api-client/error-codes.json` and `apps/api/tests/test_error_codes.py`:
| Code | HTTP | Where |
|---|---|---|
| `provider_key_rejected` | 422 | ADR-0007: the provider refused the key on save |
| `prompt_column_missing` | 422 | a prompt variable is not a dataset column |
| `invalid_prompt` | 422 | a prompt text breaks a rule of section 2 (`reason`: `too_large`, `invalid_unicode`, `empty_template`) |
| `max_output_tokens_too_large` | 422 | above `max_output_tokens_cap` or the model's limit |
| `schema_keyword_not_allowed` | 422 | a check's JSON Schema uses a keyword outside the allowlist |
| `schema_too_large` | 422 | the schema is over `schema_max_bytes` or `schema_max_depth` |
| `unpriced_model_requires_admin` | 403 | a member launches a cell whose model has no price |
| `budget_insufficient` | 409 | the reservation exceeds the pool's balance |
| `storage_quota_exceeded` | 409 | the launch would exceed `org_storage_quota_bytes` |
| `dataset_in_use` | 409 | deleting a dataset that experiments use (details list them; PR-2a: no list yet) |
| `project_has_foreign_runs` | 409 | a member deletes their own project that holds someone else's experiments or prompts |
| `model_unavailable` | 422 | no such provider and model here (the fake model exists in development only) |
| `experiments_running` | 409 | deleting a project while its experiments run |
| `request_exceeds_tpm` | 422 | `max_output_tokens` alone is above the model's tokens per minute |
Codes stored on rows, not returned as HTTP errors (documented with them): `budget_exhausted`,
`job_attempts_exhausted`, `target_missing`, `output_empty_truncated`, `unexpected_redirect`,
`json_invalid`, `provider_key_missing`, `provider_key_unreadable`, `rate_limited`,
`rate_limit_daily_exhausted`, `provider_limit_wait_too_long`, `request_refused_by_provider`.

## Sources
1. https://console.groq.com/docs/openai
2. https://console.groq.com/docs/api-reference
3. https://console.groq.com/docs/prompt-caching
4. https://console.groq.com/docs/reasoning
5. https://console.groq.com/docs/models
6. https://console.groq.com/docs/rate-limits
7. https://console.groq.com/docs/errors
8. https://console.groq.com/docs/your-data
9. https://console.groq.com/docs/model/openai/gpt-oss-120b, `.../openai/gpt-oss-20b`, `.../qwen/qwen3.8-27b`
10. https://console.groq.com/docs/billing-faqs
11. https://pypi.org/pypi/httpx2/json (release history)
12. https://github.com/pydantic/httpx2/releases (v2.16.0, v2.16.1, v2.16.2 notes)
13. https://pypi.org/pypi/httpcore2/2.16.0/json
14. https://github.com/pydantic/httpx2/tree/v2.16.0/src/httpx2/httpx2 (`_client.py`, `_config.py`, `_exceptions.py`, `_models.py`)
15. https://github.com/pydantic/httpx2/blob/v2.16.0/docs/advanced/timeouts.md
16. https://github.com/pydantic/httpx2/blob/v2.16.0/docs/logging.md
17. https://github.com/pydantic/httpx2/blob/v2.16.0/docs/exceptions.md
18. https://github.com/openai/openai-python/blob/v3.55.1/src/openai/_base_client.py, `_constants.py`
19. https://github.com/openai/openai-python/releases
20. https://openrouter.ai/docs/faq
21. https://openrouter.ai/docs/features/provider-routing
22. https://openrouter.ai/docs/api-reference/list-available-models
23. https://openrouter.ai/docs/api-reference/limits
24. https://aistudio.google.com/docs/openai
25. https://aistudio.google.com/docs/terms
26. https://snyk.io/articles/poisoned-security-scanner-backdooring-litellm; https://www.infoq.com/news/2026/03/litellm-supply-chain-attack/
27. https://www.mend.io/?p=26750 (single source)
28. https://pypi.org/pypi/jsonschema/json
29. https://raw.githubusercontent.com/python-jsonschema/jsonschema/v4.26.0/jsonschema/validators.py (`_REMOTE_WARNING_REGISTRY`)
30. https://python-jsonschema.readthedocs.io/en/stable/referencing/
31. https://github.com/astral-sh/uv/blob/main/changelogs/0.8.x.md (0.8.4), https://github.com/astral-sh/uv/blob/main/changelogs/0.9.x.md (0.9.17)
32. https://docs.astral.sh/uv/reference/settings/, https://docs.astral.sh/uv/concepts/resolution/
33. https://github.com/pydantic/httpx2/blob/v2.16.0/docs/advanced/transports.md (`httpx2.MockTransport`)
34. https://www.postgresql.org/docs/18/datatype-numeric.html (8.1.2 Arbitrary Precision Numbers)
35. https://magicstack.github.io/asyncpg/current/usage.html (`numeric` -> `Decimal`)
36. https://huggingface.co/learn/llm-course/chapter6/5 (byte-level BPE, base vocabulary of 256)
37. https://github.com/openai/tiktoken ("reversible and lossless")
38. https://github.com/openai/harmony (the gpt-oss message format)
39. https://www.postgresql.org/docs/18/sql-select.html (Description: `FOR SHARE` and the other locking clauses require `UPDATE` privilege "for at least one column of each table so selected")
40. https://www.postgresql.org/docs/18/functions-aggregate.html#FUNCTIONS-ORDEREDSET-TABLE (discrete percentile, checked 2026-12-17)

## Needs docs check
Closed by the live session of 2026-11-19: reasoning tokens (included in
`completion_tokens`), rate-limit headers and `429` behaviour on the free tier, the `401` body,
price fields and units of `GET /models`, region (no obstacle from the human's machine), and
**`GET /models` spends nothing**: the daily request counter showed 999 remaining after it and
the first chat request, and its response has no token usage; and **no card is needed for the
free plan** (the human signed up without entering one, 2026-11-19).
Moved to section 15 (checked on the first live call, not in documents): a `429` on a paid
tier, the answer to a request above the TPM, cached tokens in `usage`, the `tpd` of the
`gpt-oss` models.
Still open:
- The `output_modalities` field in Groq's documentation (seen only in the live response).
- OpenRouter's base URL, price units, upstream field.
- Windows stop-signal handling (`CTRL_C_EVENT`) for the worker: **development only,
  unverified, not relied on** (section 5: recovery is by lease).
- That the generated TypeScript client types `Decimal` fields as `string` (section 8a).
