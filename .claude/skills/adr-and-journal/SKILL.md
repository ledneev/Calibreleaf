---
name: "adr-and-journal"
description: "Write an ADR or a development-journal entry in this repo: sourced, with options and consequences. Use when making an architecture decision or after a session where something non-obvious happened."
---

# ADRs and journal

Follow the conventions already used in `docs/adr/` and `docs/journal.md`.
Language: the existing ADRs and the journal are written in Russian, so write new ones in
Russian too (CLAUDE.md asks for English docs; the user has not changed these two yet).
Identifiers, commands and code stay as they are.

## ADR (`docs/adr/NNNN-slug.md`, next free number; 0001–0004 exist)
Header, as in the existing ADRs:
```
# ADR-NNNN: <заголовок>

Статус: <статус>
Дата: YYYY-MM-DD (на какую дату сверены факты)
```
Sections (Russian headings used so far): `## Контекст`, `## Что проверено` (optional),
`## Варианты` (or `## Рассмотрено`; each rejected option with the reason), `## Решение`,
`## Последствия`, `## Вне объёма ...`, `## Источники` (numbered list, cited in the
text as `[N]`).

Rules:
- Facts about libraries, versions, maintenance status or security behaviour come from
  official docs, source code or a verified experiment, never from memory. Cite each in
  Sources and reference by number. If something could not be verified, say so.
- Decisions the human must take are listed explicitly with a recommendation.
- Pin parameters explicitly (do not rely on library defaults) and state why.
- When the implementation deviates from an accepted ADR, update the ADR in the same PR
  and mark the changed paragraph `(ревизия YYYY-MM-DD, ...)`, as in ADR-0004.
- Status values in use: `принято`, `предварительно, ...` (ADR-0003); for new ones also
  `предложено`, `принято с поправками`, `заменено ADR-NNNN`.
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
