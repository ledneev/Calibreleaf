---
name: "adr-and-journal"
description: "Write an ADR or a development-journal entry in this repo: sourced, with options and consequences. Use when making an architecture decision or after a session where something non-obvious happened."
---

# ADRs and journal

Follow the conventions already used in `docs/adr/` and `docs/journal/`.
Language (AGENTS.md: docs in English, except docs/journal which may be Russian):
- ADRs are written in English (0001..0004 were translated from Russian at the end of
  stage 1). Decision codes such as `Р-И-1` and step letters such as "step г" keep their
  original spelling: code comments, the journal and plans refer to them.
- The journal (`docs/journal/`, archive `docs/journal.md`) stays in Russian: working notes.
  English text for the README or an article is written from it later, not by translating it
  line by line.
- Identifiers, commands and code stay as they are.

## ADR (`docs/adr/NNNN-slug.md`, next free number)
Header, as in the existing ADRs:
```
# ADR-NNNN: <title>

Status: <status>
Date: YYYY-MM-DD (the date facts were checked against)
```
Sections: `## Context`, `## What was verified` (optional), `## Options` (or `## Considered`;
each rejected option with the reason), `## Decision`, `## Consequences`, `## Out of scope`,
`## Sources` (numbered list, cited in the text as `[N]`).

Rules:
- Facts about libraries, versions, maintenance status or security behaviour come from
  official docs, source code or a verified experiment, never from memory. Cite each in
  Sources and reference by number. If something could not be verified, say so.
- Decisions the human must take are listed explicitly with a recommendation.
- Pin parameters explicitly (do not rely on library defaults) and state why.
- When the implementation deviates from an accepted ADR, update the ADR in the same PR
  and mark the changed paragraph with the revision date: `(revision YYYY-MM-DD, ...)`, as in
  ADR-0004.
- Status values: `proposed` (ADR-0003: `proposed, to be confirmed in stage 0`), `accepted`,
  `accepted with amendments`, `superseded by ADR-NNNN`.
- Do not mark an ADR accepted yourself; the human accepts.

## Journal entry (after any session with something non-obvious)
One file per entry: `docs/journal/YYYY-MM-DD-<topic>.md` (topic in English kebab-case),
first line `# YYYY-MM-DD — <что делали>`. `docs/journal.md` is the archive up to
2026-11-16 and keeps the template ("Шаблон записи"); do not append to it. Separate files
mean parallel branches never conflict on the journal (docs/journal/README.md).

3 to 5 bullets (AGENTS.md, Definition of done), concrete, using the labels of the file's
template ("Шаблон записи") that apply:
- Задача и как её декомпозировал.
- Что дал агенту (AGENTS.md, skills, hooks, MCP, subagents).
- Что сделал агент / что сделал человек.
- Где ИИ ошибся и как это заметили; что изменили в процессе после этого.
- Затраты (токены/время), если замеряли.

Keep it factual; this log feeds the README, an article, and interview answers about how
AI was used on the project.
