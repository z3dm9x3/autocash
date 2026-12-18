# Autocash — правила создателя

Пул 1–10 аккаунтов Telegram → конвейер → модули → Outbox. Ответы — по-русски, коротко. Здесь только постоянное;
состояние — `roles/state.md` (по требованию), модуль — `roles/modules/<ПРЕФИКС>.md`. Устаревшее удалять.

## Запреты
- Telegram — только через Outbox живого Autocash и с одобрения пользователя на каждое действие.
- Второе подключение Telethon к сессии пула запрещено (`AUTH_KEY_DUPLICATED`).
- БД при осмотре — только чтение (`SET default_transaction_read_only = on`).
- Секреты (DSN, `session.key`, пароли) не выводить.
- Cash Monitor Dev (PG 5433) не трогать (D-INDEP-1).

## Как работаем
- Новое (функция, поведение, схема) — план и вопросы, код — после «да». Исключение — согласованные ТЗ. Прямое «исправь / удали» — делать.
- Регламенты: депозит — 30 мин от чека; вывод — 48 ч от ✅. «ID» заказчика = MelID.
- Развилки — дефолт + `knowledge/decisions.md`; открытые вопросы — конфиг с `# OPEN-QUESTION` + `knowledge/open_questions.md`.

## Принципы
П-1 ядро не знает заявок. П-2 тексты и правила — YAML. П-3 Extractor — форма, сортировщик — тип, модуль — действие. П-4 своя очередь у модуля и аккаунта. П-5 пул 1–10. П-6 статус задачи в БД. П-7 монолит.

## Правила кода
- Ответ на команду — автору в тот же чат; без прав — отказ в `logs`; чужие команды — молчать; побочные эффекты — карточкой `core/logcard.py` в `logs`; ошибки — `Services.error`.
- В Telegram — только Outbox: `ctx.send/reply` в `handle`, `services.outbox` вне.
- Модуль: `autocash/modules/<имя>/`, файлы `<ПРЕФИКС>_*`, readme, тесты `<ПРЕФИКС>_tests/`; `retry_safe` явно.
- Чужие данные: чтение `<владелец>_v_*`, запись функциями владельца, импорт только `<ПРЕФИКС>_contract.py` (`knowledge/contracts.md`; сторож `tests/unit/test_module_contracts.py`).
- `handle`: запись с чтением результата — одна `ctx.tx()` без Telegram; иначе `ctx.execute`; вне `handle` — только `ON CONFLICT`.
- Платформа — `autocash.platform`; файлы — под `--data`. Миграция — только новым файлом.
- Ветки `dev` → `tested` → `stable`, fast-forward; в `dev` — после полного прогона, ruff, mypy; `main` не трогать.

## Эксплуатация (Windows; живая папка — эта)
- PG 16 порт **5434** (`deploy/windows/autocash-pg.ps1`), секреты `..\secrets\AutoCash Secrets\`.
- Логи `data\run.log`, ошибки — таблица `errors`; сторож — задача «Autocash watchdog».
- Перезапуск: остановить оба `python.exe` с `autocash.cli.run`, запустить `deploy\windows\autocash-watch.ps1`.
- После пуша в `dev` — `git pull --ff-only` и перезапуск; откат — `git checkout --detach origin/stable`; до миграции данных — `autocash-backup.ps1 -Kind daily`.
- Время: МСК; часы ПК UTC+2; в БД UTC.
- Проверка: `.\.venv\Scripts\python.exe -m ruff check autocash tests`, `-m mypy autocash`, `-m pytest -q -p no:cacheprovider <путь>`; полный прогон ~10 мин — в фоне.

## Где что искать
`knowledge/`: `TZ.md`, `decisions.md` (только grep D-…), `contracts.md`, `roles.md`, `cases.md`, `deposits.md`, `withdrawals.md`, `cashiers.md`, `ops.md`. Свежее — «Не выпущено» в `CHANGELOG.md`. Фикстуры — `tests/fixtures/messages/`. `AGENTS.md`, `CONTEXT.md` — источники, не подключены.

## Модули (`roles/modules/`)
CORE ядро · RM роли · players PlayerID · orders заявки, кассы, `/stat` · SS скан · TS обращения · AS Autosup 1.0 · AW away · EW /endwork · QK, QK2 шаблоны · CB /cb · CBC Content · IF рассылки · IX карточки · WEB сайт · FC Focus · PDFR PDF · CR чеки · DRP Избранное · CK Cashcard · BOT бот.

## Цикл с писателем
Писатель (Sonnet): `C:\Users\user\remote-project\autocash-writer`, ветка `writer` (не пушить).
1. Пользователь даёт задачу. 2. Новое — обсудить.
3. Старое задание → `roles/tasks/<дата>-<имя>.md`; `git -C ..\autocash-writer merge --ff-only dev`; `..\autocash-writer\CLAUDE.md` = `@roles/writer/rules.md` + задание по `roles/writer/TEMPLATE.md`; сказать «писатель готов: /clear, затем выполняй».
4. Писатель делает, пишет `REPORT.md`, проверяет `deploy\windows\check.ps1`.
5. Прочитать REPORT.md и diff; полный прогон в фоне; коммит в `writer` (пути явно); здесь `git merge --ff-only writer` (чужие правки — stash с тегом и обратно); push `dev`, выкатка.
6. Сказать «готово, можно /clear».
