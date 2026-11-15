# ADR-0005: Dataset storage

Status: proposed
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
- An item is a flat JSON object: column names (1-100 characters, no control or format
  characters) to scalars (string, number, boolean, null). Nested values are rejected for
  now. `columns` is the union of keys in first-seen order. CSV is parsed by the browser
  into this shape.
- Upload is `POST .../projects/{id}/datasets` with `{name, items}` as JSON. The body size
  is checked before parsing, by `Content-Length` and by the bytes actually read, and the
  body is read before the membership check, so a slow upload holds no pooled connection.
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
  datasets.

## Consequences
- Items are inserted with one `executemany` in the request transaction, so the
  transaction grows with the dataset; the limits keep it bounded. Upload time at the
  limits has not been measured yet: do it before raising them.
- Stage 2 run results can reference items by `(dataset_id, idx)`.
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
