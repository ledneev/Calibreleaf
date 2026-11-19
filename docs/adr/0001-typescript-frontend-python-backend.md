# ADR-0001: React/TypeScript frontend and Python (FastAPI) backend

Status: accepted
Date: 2026-11-08

## Context
The product is a platform for evaluating LLM features. It needs a rich UI (dashboards,
comparison tables), background runs, and work with LLM libraries and metrics. The author is
fluent in React and FastAPI.

## Decision
Frontend: React + Vite + TypeScript. Backend: FastAPI (Python); the workers are in Python too.

## Considered
- One language (TypeScript, Fastify): shared types, simpler for the agent, a faster MVP.
  Rejected: the Python ecosystem is richer for quality evaluation, and the profile fits
  AI-oriented roles better.
- NestJS: more "magic", harder to review what the agent produces.

## Consequences
- Two sets of tools in the monorepo and in CI.
- Shared types are replaced by generating the client from OpenAPI (see ADR-0002).
- A natural boundary for agents working in parallel: backend and frontend meet at the contract.
