# ADR-0003: Background jobs

Status: proposed, to be confirmed in stage 0
Date: 2026-11-08

## Context
An experiment run (N models x M prompts) is long, I/O-bound work against external APIs. It
needs a queue, retries on errors, a limit on concurrency and run statuses.

## Candidates
- arq + Redis: light, async-friendly.
- Dramatiq: mature, a clear retry model.
- Celery: the most widespread, but heavier and less natural for async.

## Decision
Provisionally arq + Redis. Before implementing, check the current state of the project
(maintenance, releases, async compatibility) in the official documentation, and either
confirm the choice or replace it, recording the reason here.

## Consequences
- Jobs must be idempotent: running one again does not duplicate results.
- The run status is stored in Postgres; Redis is used only as the transport.
