# Autocash — состояние на 2026-12-22

Читается по требованию, не подключается. Обновлять при каждой выкатке; устаревшее удалять.

## Git
- `dev` — живой Autocash; Разработчик работает в живой папке, в ветке `dev`.
- На GitHub: `stable` — `602ee35` (2026-12-18), `tested` — `a4ac563` (2026-12-15).
- Ветка `writer` и worktree `..\autocash-writer` слиты в `dev` 2026-12-22, дальше не используются (локальные, не пушить).
- Worktree `..\autocash-tz`, ветка `tz-work` — прежний конвейер ТЗ, не используется.

## Живое
- Пул: Dmitry (8201927395, user) — основной; Alex Support (8052249908) — тестовый игрок AS 1.0 (away для него выключен); бот поддержки — аккаунт вида bot.
- Включены: role_manager, players, orders, silent_seeker, ticket_system, autosup_1_0 (`accounts: []` с 2026-12-21 — выключен на всех, только `/asd`; переключатели аккаунтов — `data/account_switches.json`, away — `data/away_templates.json`, сайт → Accounts, D-AW-3, D-POOL-SW-1), away, endwork, bot, quickkast, combinator, cbc, focus, cashcard, index, drop, informator, check_reader, web_site, temp.
- `temp` (`modules/temp`) — временный модуль, удалить.
- Скан SS #1 завершён 2026-12-01 (189 групп); ночная проверка границ — ежедневно.

## Не выпущено
Список — «Не выпущено» в `CHANGELOG.md`. Помнить:
- `/rq` по умолчанию выключен (D-ORDERS-29): реквестов игрокам нет, пока не `/rq on`.
- Два вида переключателей: реестр `switches` в PG (глобальные, D-CORE-1) и `data/account_switches.json` (аккаунты,
  D-POOL-SW-1).

## Открытые задачи
- D-CTX-2: AS 1.0 на `ctx.tx`.
- D-TS-18: attach, player_id по заявке, исходящие.
- T-2: AS 1.0 читает чеки через Check Reader (`knowledge/tasks.md`); T-1, H-1, T-3 — там же.
- ТЗ-11 Б (Linux-сервер) — нет сервера.
- Касса (CassaID): шаг 3 — заявки Полигона на кассу по кассиру; гео касс — в работе (`022_cassa_geo.sql`).
- Группы `asdebug` в Telegram не назначены.
- Предложено, ждёт решения: ключ заявки при втором аккаунте в обычной группе; ускорение чтений; запрет сна ПК.
- Открытый вопрос: ответ неизвестным словом на «новый банк» (`knowledge/open_questions.md`).

## Нестабильные тесты
`test_out_of_hours…` (часы), изредка тайминги на перегруженной машине.
