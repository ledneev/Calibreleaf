# 2026-11-16 — cookie сессии на http://localhost: почему e2e идёт в dev-режиме

- Задача: решить, можно ли гонять Playwright (е8) против API в prod-режиме на `http://localhost`, где cookie называется `__Host-session` и стоит `Secure` (`settings.py`, `session_cookie_name`; ADR-0004). Факты проверял агент `docs-fact-checker` (отчёт по плану PR-2a, факт 18).
- Что известно:
  - `Secure`-cookie с `http://localhost` браузеры принимают: localhost считается надёжным источником (MDN, страница `Set-Cookie`).
  - Префиксы `__Host-`/`__Secure-` на `http://localhost`: по сводной таблице в httpwg (вторичный источник, 2024) Chrome принимает `Secure`, но отклоняет cookie с префиксом, Firefox принимает всё, Safari — ничего (https://github.com/httpwg/http-extensions/issues/2605). RFC 6265bis-22 агент дочитал не до места про localhost.
  - Первичного источника о поведении текущего Chrome нет.
- Вывод: e2e идёт в dev-режиме (cookie `session` без `Secure`); prod-cookie по HTTPS остаётся отдельной задачей в бэклоге этапа (план шага е, «Проверка продовой конфигурации cookie»). Рецепт эксперимента, если понадобится ответ для Chrome: поднять API с `BENCHPRESS_ENVIRONMENT=prod` по http на localhost и `https://` в `BENCHPRESS_ALLOWED_ORIGIN`, войти из Chrome и Firefox, в DevTools > Application > Cookies посмотреть, сохранена ли и отправляется ли `__Host-session`.
- Где ИИ ошибся: утверждение плана PR-2a v1 про cookie на localhost проверяющий агент признал верным лишь частично (`Secure` да, `__Host-` в Chrome под вопросом).
