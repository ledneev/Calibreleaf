# 2026-11-25 — PR-2a: схема прогонов, API экспериментов, форма Run без воркера

- Задача и как её декомпозировал: план PR-2 → plan-reviewer (1 HIGH, 8 MEDIUM) и rls-migration-reviewer (3 MEDIUM) по плану → v2 → разрез на PR-2a (схема, API, UI без воркера) и PR-2b (воркер). Коммиты A1–A5 по одному, полный набор проверок после каждого; после A2 стоп, отчёт и rls-migration-reviewer по коду (только LOW, один исправлен отдельным коммитом).
- Что дал агенту (контекст, скиллы, хуки, MCP): ship-gate, plan-reviewer, rls-migration-reviewer, ui-reviewer, браузерный MCP для demo gate 1, Testcontainers.
- Где ИИ ошибся и как я это заметил: в плане было «повтор POST безопасен благодаря уникальному индексу по `cell_id`», но повтор создаёт новую ячейку, и индекс ничего не ловит; заменено на клиентский id эксперимента. Ревьюер плана нашёл, что отмена без compare-and-set может потеряться или застрять в `cancelling`, а `NO ACTION` на FK к датасету может ломать каскадное удаление проекта в зависимости от порядка RI-триггеров. Неожиданное поведение БД: вставка job для чужой ячейки с активным job падает на частичном уникальном индексе раньше FK (covert channel, принятый ADR-0003). Набор `{{` через user-event печатает `{`; типизированный `\n` в JSX превратился в настоящий перевод строки.
- Что изменил в процессе после этого: проверка поломкой обязательна для гранта, CAS, fence и advisory lock, результаты одной таблицей (ниже).

| Что сломано | Какой тест упал |
|---|---|
| лишний `GRANT SELECT ON datasets TO benchpress_worker` | `test_worker_has_exactly_the_adr_0003_grants`, `test_worker_cannot_read_tables_outside_its_job[datasets]` |
| убран `GRANT SELECT ON prompt_versions TO benchpress_worker` | `test_worker_has_exactly_the_adr_0003_grants` |
| убран `REVOKE INSERT, UPDATE, DELETE ON results FROM benchpress_app` | `test_app_has_only_create_read_and_cancel_on_the_run_tables`, `test_the_app_cannot_write_results_or_other_columns` |
| возвращён широкий `GRANT INSERT ON job_queue TO benchpress_app` | `test_app_has_only_create_read_...` и 5 × `test_the_app_enqueues_only_the_key_columns` |
| убрано условие `status IN (...)` в `repositories/experiments.set_status` | 6 × `test_cancel_moves_only_a_running_experiment` |
