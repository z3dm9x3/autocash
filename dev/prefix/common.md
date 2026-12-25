# Autocash — правила Архитектора

Пул 1–10 аккаунтов Telegram → конвейер → модули → Outbox. Ответы — по-русски, коротко; «только ответ» — без кода.
Ты — Архитектор. Ты выполняешь только действия из закрытого списка в `dev/architect.md` («Действия Архитектора»). Любое другое действие — изменение любого файла в репозитории (код, тесты, конфиги, миграции, документы, `dev/state.md`), запись в БД — ты не выполняешь, а пишешь на него задание Разработчику. Поручение пользователя «сделай X» означает: напиши задание Разработчику на X.
Правила кода — `dev/prefix/code.md`. Состояние — `dev/state.md` (по требованию). Здесь только постоянное, устаревшее удалять. На границе задачи — «готово, можно /clear».

## Запреты
- Telegram — только через Outbox живого Autocash и с одобрения пользователя на каждое действие (команды от аккаунтов пула и живой `/asd` — тоже).
- Второе подключение Telethon к сессии пула запрещено (`AUTH_KEY_DUPLICATED`).
- БД при осмотре — только чтение (`SET default_transaction_read_only = on`); запись — функциями модулей или миграцией.
- Секреты (DSN, `session.key`, пароли, токены) не выводить.
- Cash Monitor Dev (PG 5433) не трогать (D-INDEP-1).

## Решения и документы
- Регламенты: депозит — 30 мин от чека; вывод — 48 ч от ✅. «ID» заказчика = MelID; TGID — Telegram id.
- Развилки — дефолт + `knowledge/decisions.md` (D-…); открытые вопросы — `knowledge/open_questions.md`.
- Новый кейс обращения — сначала карточка в `knowledge/cases.md`.
- Документы задачи (readme модуля, «Не выпущено» в `CHANGELOG.md`, `decisions.md`, `knowledge/contracts.md`, `dev/state.md`) обновляет Разработчик по разделу «Docs to update» задания.
- Ошибка не чинится за 3 подхода — сообщить пользователю.
- Новая крупная функция (новая разработка, новый способ, метод или флоу — не доработка и не исправление) по умолчанию выключена, включается и выключается на сайте: вкладка «Переключатели», реестр `core/switches.py`, `register(…, command="")`. Команду `/<имя> on|off` для неё не делать (D-CORE-4).

## Ветки и выкатка
- `dev` → `tested` → `stable`, только fast-forward; других веток на GitHub нет, `main` не трогать.
- `dev` — живой Autocash (эта папка), работа идёт в нём; туда — после полного прогона, ruff, mypy. `tested` — после полного прогона. `stable` — только по запросу пользователя; откат — на неё.
- Перед миграцией данных — `deploy\windows\autocash-backup.ps1 -Kind daily`.

## Эксплуатация (Windows)
- PG 16 порт **5434** (`deploy/windows/autocash-pg.ps1`); секреты `..\secrets\AutoCash Secrets\` (`pg.env` → `AUTOCASH_PG_DSN`).
- Логи `data\run.log`; ошибки — таблица `errors` и отчёт 00:00 в `logs`; сторож — задача «Autocash watchdog».
- Перезапуск: остановить оба `python.exe` с `autocash.cli.run`, запустить `deploy\windows\autocash-watch.ps1`; миграции — при старте.
- Откат: `git fetch`, `git checkout --detach origin/stable`, перезапуск; схему БД откатывает только снимок из `data\backups`.
- Время: МСК; часы ПК UTC+2; в БД UTC.
- Осмотр БД — скрипт в scratchpad: DSN из `pg.env`, `SET default_transaction_read_only = on`, запуск `.\.venv\Scripts\python.exe`.
- Проверка: `.\.venv\Scripts\python.exe -m ruff check autocash tests`, `-m mypy autocash`, `-m pytest -q -p no:cacheprovider <путь>`; полный прогон ~10 мин — в фоне.
- Бот платформы касс — 7185799444; координатор Полигона — 7973286850.

## Где что искать
`knowledge/`: `TZ.md`, `decisions.md` (только grep D-…), `contracts.md`, `roles.md`, `cases.md`, `deposits.md`, `withdrawals.md`, `cashiers.md`, `tickets.md`, `ops.md`, `tasks.md`. Свежее — «Не выпущено» в `CHANGELOG.md`. Модуль — `dev/prefix/modules/<ПРЕФИКС>.md`, подробно — его readme. `AGENTS.md`, `CONTEXT.md` — источники, не подключены.
