# ADR-0005: Dataset storage

Status: accepted (by the project owner, 2026-11-15, after three security reviews)
Date: 2026-11-10 (facts checked against PostgreSQL 18 and Python 3.13 on this date)

## Context
Users upload evaluation datasets into projects; stage 2 runs N models x M prompts over
them. Stage 1 needs upload, listing, paging through items and deletion. Decisions R9
(storage) and R10 (upload) were taken during stage 1 planning and are recorded in
`docs/journal.md`; the details below were decided for step д of stage 1
("projects decisions 1-8" in the stage plan). This ADR records them in one place.

## What was verified
- `jsonb` cannot store the character U+0000 in strings [1]. Confirmed by experiment: with
  the NUL check removed from the service, an upload containing `"\u0000"` fails in Postgres
  instead of with a 422.
- Python's `json.loads` accepts `NaN`, `Infinity` and `-Infinity` unless `parse_constant`
  rejects them, and parses an out-of-range number such as `1e999` to `inf` [2]. Neither is
  valid JSON [3]. Confirmed by tests.
- PostgreSQL row-level security applies to `dataset_items` like to any table with
  `FORCE ROW LEVEL SECURITY`; foreign key checks are not filtered by policies, so the
  composite keys reject cross-organization references (tests in `test_rls_datasets.py`).

- Memory per upload, measured 2026-11-15 (revision after the security review of PR #12):
  peak working set of a process that reads a 10 MB body, decodes and checks it and builds
  the insert parameters, above its baseline (app imported, body in memory: ~92 MB).
  Windows, Python 3.13, one case per process; the database write is not included.

  | Body (10 MB unless noted) | Outcome | Peak above baseline | Time |
  |---|---|---|---|
  | ~1.2M items `{"a":[]}` | 422 too_many_rows | 306 MB | 0.36 s |
  | ~3.5M items `{}` | 422 too_many_rows | 274 MB | 0.19 s |
  | ~1.3M items `{"a":1}` | 422 too_many_rows | 262 MB | 0.22 s |
  | one item, ~1M distinct keys | 422 too_many_columns | 116 MB | 0.28 s |
  | 10 000 rows x 100 columns (8.6 MB) | valid | 66 MB | 0.34 s |
  | 150 values of 64 KB (9.4 MB) | valid | 19 MB | 0.03 s |
  | nesting ~5M levels deep | 422 too_deep | 11 MB | 0.00 s |

  The worst cases are invalid bodies of many tiny objects: `json.loads` builds them all
  before the row count can be checked. Before the fix the same 10 MB body made pydantic
  allocate over 1 GB and abort the process.

## Options
1. **One Postgres row per item, `data jsonb` (chosen).** Same transaction, backup and RLS
   as the rest of the tenant data; paging is an indexed range on `(dataset_id, idx)`.
   Rejected alternatives:
2. **The whole dataset as one `jsonb` or `bytea` value.** Simple to write, but paging and
   later per-item results need to read and parse the whole value each time.
3. **Object storage (S3-compatible) with metadata in Postgres.** Scales to large files,
   but adds a service, a second access-control path outside RLS and a consistency problem
   between the two stores. Not needed at stage 1 sizes; revisit with its own ADR.
4. **Multipart file upload.** Needs `python-multipart` (a new dependency) and server-side
   CSV parsing; JSON bodies keep the server to one format (R10).

## Decision
- Tables `datasets` and `dataset_items`, each with its own `org_id`, the tenant policy
  (`ENABLE` + `FORCE`) and composite foreign keys `(org_id, project_id) -> projects` and
  `(org_id, dataset_id) -> datasets` (ADR-0004). Deleting a project or a dataset cascades.
- An item is a flat JSON object: column names to scalars (string, number, boolean,
  null). Nested values are rejected for now. `columns` is the union of keys in first-seen
  order. CSV is parsed by the browser into this shape.
- Names (projects, datasets) and column names follow `validation.py` (revision
  2026-11-15, security reviews of PR #12): NFC-normalized; column names trimmed, and two
  keys of one item that normalize to the same name are `duplicate_column`; refused are
  control, format and separator characters (Cc, Cf, Zl, Zp), the Unicode
  Default_Ignorable_Code_Point set (a table generated from DerivedCoreProperties of the
  Unicode version of Python's `unicodedata`, 15.1.0 for Python 3.13) and U+2800; a name
  must contain at least one character that is not a combining mark (Mn, Me).
- Also refused (third security review of PR #12): private use (Co) and unassigned (Cn)
  code points, U+1D159, and more than 4 combining marks in a row. Cn follows the Unicode
  version of Python's unicodedata: characters added in later Unicode versions are refused
  until Python is upgraded. The limit of 4 is tested on Hebrew with niqqud and
  cantillation, Hindi, Tamil and Thai; Tibetan stacks are not checked (known limitation).
- Known limitation: ZWNJ (U+200C), ZWJ (U+200D) and the emoji variation selector
  U+FE0F are refused in names and column names, although Persian and several Indic
  scripts need ZWNJ/ZWJ and emoji sequences use ZWJ and U+FE0F. Allowing them means
  allowing invisible differences between names; revisit if those users appear. Values
  inside items are not restricted this way. Project descriptions (free text) do allow
  ZWNJ, ZWJ and U+FE0F, but not bidi controls (LRM/RLM included, until a test shows they
  are needed), other control and format characters or line separators, and a non-empty
  description needs at least one visible character. Descriptions also differ from names
  in three ways (fourth security review of PR #12): unassigned (Cn) code points are
  allowed, so emoji newer than Python's Unicode version (Emoji 16 on Python 3.13) can be
  typed; tag characters are allowed only inside a flag sequence (black flag, 1-6 tag
  letters or digits, cancel tag: subdivision flags), because tags elsewhere would carry
  invisible ASCII text; U+FE0E is allowed (text-style emoji); and
  up to 8 combining marks in a row are allowed (Biblical Hebrew and Quranic Arabic put 5
  on a letter). Names keep refusing Cn and keep the limit of 4, so liturgical spellings
  and new emoji are refused in names: a known limitation. ZWNJ, ZWJ and tags never end
  a run of marks, and an unassigned code point counts as a mark (some are marks in newer
  Unicode) and not as a visible character (fifth security review of PR #12).
- Upload is `POST .../projects/{id}/datasets` with `{name, items}` as JSON (revision
  2026-11-15, two security reviews of PR #12; the first version read the body before
  the membership check):
  1. session and CSRF; membership pre-checked in a short transaction of its own, so no
     pooled connection is held from here on; an upload slot (one per user, at most
     `dataset_max_concurrent_uploads` per process). A non-member or a busy server never
     gets the body read.
  2. the body is read with its size checked by `Content-Length` and by the bytes actually
     read, and must arrive within `dataset_body_timeout` (60 s; 408 `body_timeout`).
  3. decoding and checking run in a worker thread; items are checked by hand, stopping
     at the first problem, with the row count checked before any item.
  4. the write transaction starts with a second membership check (a member removed
     meanwhile gets 404), then inserts.
- Limits, all in `Settings` and therefore configurable: body 10 MB, 10 000 rows,
  100 columns, 65 536 characters per value. Breaking one gives
  `422 invalid_dataset` with a `reason`; an oversized body gives `413 payload_too_large`.
  Text Postgres cannot store is rejected as `invalid_unicode`, in values and in column
  names: U+0000 and lone UTF-16 surrogates such as `"\ud800"`, which are valid JSON
  escapes that `json.loads` accepts but that are not valid UTF-8 (revision 2026-11-15,
  security review of PR #12: a lone surrogate reached Postgres and gave a 500).
  Non-finite numbers are rejected as `non_finite_number`.
- Datasets are immutable after upload: runs must be reproducible against the exact data.
  A correction is a new dataset. Names are unique per project, ignoring case.
- Permissions (decision R13): members read and upload; the author or an admin/owner
  deletes. A member may delete their own project only while it holds no one else's
  datasets (and, since stage 2, no one else's experiments or prompts).
- A dataset an experiment uses cannot be deleted: `409 dataset_in_use` (stage 2, ADR-0008
  section 12). The service is the only code that deletes a dataset; it locks the row and
  checks for experiments, since the foreign keys from experiments and results cascade (for
  the project delete).

## Consequences
- Items are inserted with one `executemany` in the request transaction, so the
  transaction grows with the dataset; the limits keep it bounded. Upload time at the
  limits including the database write has not been measured yet: do it before raising
  them.
- Uploads run at most `dataset_max_concurrent_uploads` at once per process (default 2)
  and one at a time per user; otherwise 503 `uploads_busy`. No pooled connection or
  transaction is held while a body arrives; a slow client holds only its slot, for at
  most `dataset_body_timeout`. Whether a reverse proxy buffers bodies in front of the API
  is a question for the deployment ADR.
- Memory: one API process needs about 92 MB at rest, up to 2 x 306 MB for two worst-case
  uploads, and 4 x 64 MiB for password hashing (`hash_concurrency` x
  `argon2_memory_cost`), about 0.95 GB in total. Give each API process (container) a
  memory limit of 1.5 GiB, which leaves headroom for other requests. Raising the slots,
  the hashing concurrency or the body limit means recomputing this. There is no API
  container yet (the API runs from `uv` locally); the deployment ADR must set the limit.
- Stage 2 run results reference items by `(dataset_id, idx)` with a foreign key, so an
  item cannot change or go while results point at it.
- Raising the limits is a settings change; storing files larger than a few tens of MB is
  a new decision (option 3), not a settings change.
- Nested values, if added later, need a change in validation only; the column list then
  describes top-level keys.

## Out of scope
- Object storage and streaming uploads of large files.
- Dataset versioning beyond "upload a new one"; dataset editing.
- Server-side CSV/JSONL parsing.

## Sources
1. PostgreSQL 18 documentation, "8.14. JSON Types": jsonb rejects `\u0000` because it
   cannot be represented in the `text` type.
   https://www.postgresql.org/docs/18/datatype-json.html
2. Python 3.13 documentation, `json` module: `parse_constant` is called for `-Infinity`,
   `Infinity` and `NaN`. https://docs.python.org/3.13/library/json.html
3. RFC 8259, section 6: numeric values that cannot be represented as digits (such as
   Infinity and NaN) are not permitted. https://www.rfc-editor.org/rfc/rfc8259
