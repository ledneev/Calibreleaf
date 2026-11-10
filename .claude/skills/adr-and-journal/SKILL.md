---
name: "adr-and-journal"
description: "Write an ADR or a development-journal entry in this repo: sourced, with options and consequences. Use when making an architecture decision or after a session where something non-obvious happened."
---

# ADRs and journal

Follow the conventions already used in `docs/adr/` and `docs/journal.md`.
Language (CLAUDE.md: docs in English, except docs/journal which may be Russian):
- New ADRs (0005 onward) are written in English.
- ADR-0001..0004 are still in Russian. Do not translate them piecemeal: edits to them
  (e.g. ADR-0004 revisions in step г) stay in Russian for now. All four are translated in
  one docs-only PR at the end of stage 1, before the repository is shown to anyone.
- `docs/journal.md` stays in Russian: working notes. English text for the README or an
  article is written from it later, not by translating it line by line.
- Identifiers, commands and code stay as they are.

## ADR (`docs/adr/NNNN-slug.md`, next free number; 0001–0004 exist)
Header, as in the existing ADRs:
```
# ADR-NNNN: <title>

Status: <status>
Date: YYYY-MM-DD (the date facts were checked against)
```
(0001..0004 use `Статус:` / `Дата:`.)
Sections, in English for new ADRs (the Russian headings of 0001..0004 in brackets):
`## Context` (Контекст), `## What was verified` (Что проверено, optional), `## Options`
(Варианты / Рассмотрено; each rejected option with the reason), `## Decision` (Решение),
`## Consequences` (Последствия), `## Out of scope` (Вне объёма), `## Sources` (Источники;
numbered list, cited in the text as `[N]`).

Rules:
- Facts about libraries, versions, maintenance status or security behaviour come from
  official docs, source code or a verified experiment, never from memory. Cite each in
  Sources and reference by number. If something could not be verified, say so.
- Decisions the human must take are listed explicitly with a recommendation.
- Pin parameters explicitly (do not rely on library defaults) and state why.
- When the implementation deviates from an accepted ADR, update the ADR in the same PR
  and mark the changed paragraph with the revision date: `(revision YYYY-MM-DD, ...)`, or
  `(ревизия YYYY-MM-DD, ...)` inside the Russian ADRs, as in ADR-0004.
- Status values for new ADRs: `proposed`, `accepted`, `accepted with amendments`,
  `superseded by ADR-NNNN`. The Russian ADRs use `принято` and `предварительно, ...` (0003).
- Do not mark an ADR accepted yourself; the human accepts.

## Journal entry (after any session with something non-obvious)
One shared file, `docs/journal.md`. Append a new entry at the end of `## Записи`
(entries are chronological), heading `### YYYY-MM-DD — <что делали>`. Keep the template at
the top of the file intact. With stacked PRs, add the entry in the branch that will be
merged first, or expect a conflict.

3 to 5 bullets (CLAUDE.md, Definition of done), concrete, using the labels of the file's
template ("Шаблон записи") that apply:
- Задача и как её декомпозировал.
- Что дал агенту (CLAUDE.md, skills, hooks, MCP, subagents).
- Что сделал агент / что сделал человек.
- Где ИИ ошибся и как это заметили; что изменили в процессе после этого.
- Затраты (токены/время), если замеряли.

Keep it factual; this log feeds the README, an article, and interview answers about how
AI was used on the project.
