@dev/prefix/writer.md
@dev/prefix/code.md

# Task: autosup-1-5-copy (2026-12-25)

## Goal
Новый модуль `autosup_1_5` — копия Autosup 1.0 с тем же поведением: те же кейсы, стадии, тексты, таймеры, `/asd`-отладка.
Он живёт рядом с 1.0, не делит с ним таблицы, команды и ключи и по умолчанию выключен. Дальше автосап переделывается только в нём;
улучшений поведения в этом задании нет.

## Files
- autocash/modules/autosup_1_5/
- autocash/cli/run.py
- autocash/modules/autosup_1_0/AS_contract.py
- autocash/modules/autosup_1_0/AW/AW_module.py
- autocash/modules/autosup_1_0/AW/AW_tests/AW_test_away.py
- autocash/modules/autosup_1_0/EW/EW_module.py
- tests/unit/test_module_contracts.py
- tests/acceptance/test_fresh_install.py

## Steps
1. **Копия.** Источник — рабочая папка `autocash/modules/autosup_1_0/` как есть сейчас, с незакоммиченными правками (не из git).
   Имена файлов `AS_*` сохранить. Не копировать:
   - `AW/`, `EW/` — отдельные модули `away`, `endwork`, работают и дальше из 1.0;
   - `AS_drive.py`, `AS_cli.py`, `/drive`, таблицу `as1_drive`, `express` / `express_path`, тесты `AS_test_drive*.py` — тестовый привод
     остаётся один, в 1.0. Поле конфига `drive_accounts` оставить: по нему `handle` узнаёт тестового игрока.
     `AS_scenarios.py` копируется, но шлёт через `drive` из `autosup_1_0/AS_contract.py`.
2. **Имена.** Модуль и `NAME` / `AS_MODULE` — `autosup_1_5`, класс `Autosup15Module`, конфиг `AS15Config`. Во всём коде копии:
   - таблицы, представления, функции `as1_*` → `as15_*`;
   - ключи `dedup_key`, правила `rule`, `ref` отметок TS, regex в `on_protocol`, `LIKE 'as1.%'` и `t.module = 'autosup_1_0'` → `as15:` /
     `as15.` / `autosup_1_5`; исключение — чтение карточек привода `rule = 'as1.drive'` в `AS_debug.py`: привод общий, остаётся `as1.drive`;
   - карточки logs и строки журнала `AS1` → `AS1.5`; actor в журнале TS — `AS15` (для бота по-прежнему `BS`).
3. **Миграция** `AS_migrations/001_as15_core.sql` — одна, конечное состояние схемы 1.0 после 001–019, а не 19 копий:
   - справочники со всеми строками, `as15_runs`, `as15_journal`, `as15_debug`, `as15_seen`, представления `as15_appeals`,
     `as15_messages` с триггерами `INSTEAD OF` над функциями TS, контракт `as15_v_*` (без `_drive`), плюс `as15_v_debug`;
   - без `ts_import`, `ts_take`, `ts_note` по старым данным, без `*_legacy_*` и `as1_id_map`: обращения 1.0 не переносятся;
   - строки справочников взять из тестовой базы после миграций 1.0, не набирать вручную;
   - `as1_*` в миграции не упоминаются. `migrate_after` — `ticket_system`, как в 1.0.
4. **Выключен по умолчанию.** Реестр переключателей: `as15`, `default=False`, `site=False`, команда `/as15 on|off`, `/as15` — состояние;
   права и места — как у `/drive`. `on(account_id)` истинно, только если всё сразу:
   - `as15` включён;
   - аккаунт в `accounts` своего конфига (по умолчанию `[]`);
   - 1.0 этот аккаунт не ведёт: `bound()` из контракта 1.0 — `None` или `.on(account_id)` ложно.
   Ключ `autosup` из `account_switches.json` 1.5 сам не читает: иначе кнопка Autosup на сайте включит обе версии сразу.
   `catchup` — только для аккаунтов, где `on()` истинно.
5. **Отладка** — `/asd15` вместо `/asd` (`/ads` не занимать), все подсказки поправить; работает и при `/as15 off`, как `/asd` в 1.0.
   Проверить, что разбор команд принимает цифры в имени. В диалоге, где включён `/asd`, 1.5 молчит, а `/asd15` отвечает, что сначала
   нужно `/asd off`. Для этого в `AS_contract.py` версии 1.0 добавить функцию чтения `debug_is_on(pool, tg_id, account_id)`.
6. **Чужое открытое обращение.** `ts_find_open` возвращает открытое обращение пары (игрок, аккаунт) любой версии. Если его нет в
   `as15_appeals` (его ведёт 1.0 или бот), 1.5 его не трогает: сообщение не берёт, новое обращение не открывает, пишет одну строку
   в `run.log`, не падает. То же в `operator_start`.
7. **Бот** остаётся на 1.0: `AS_api` копии держит свои `_MODULE` и `CHANNELS`; `autocash/bot/` не менять.
8. **Подключение.** `AVAILABLE` в `run.py`: `"autosup_1_5"` после `"autosup_1_0"`. Строку в `config/` не добавлять.
9. **Соседи.** `AW_module.py`: `command.asd15` — в `DEBUG_COMMANDS`; away молчит и при включённом `/asd15` (через `as15_v_debug`, если
   представление есть). `EW_module.py`: `autosup_1_5` — в `OPERATOR_MODULES`. Сторож контрактов: `"autosup_1_5": ("as15_",)` в `OWNERS`.

## Do not touch
- Остальные файлы `autosup_1_0`, его таблицы и миграции; поведение 1.0 не меняется.
- `autocash/bot/`, `orders`, `ticket_system`, `autocash/core/`, сайт касс, `config/`, `data/`, живая БД, Telegram.
- В папке много чужих незакоммиченных правок, в том числе в `AS_contract.py`, `CHANGELOG.md`, `knowledge/`, `dev/state.md`: дописывать,
  не откатывать и не форматировать заново. **Ничего не коммитить.**
- Autocash не перезапускать.

## Module rules
- Обращения хранит Ticket System; у Autosup — только состояние движка (`as15_runs`) и журнал. Запись — через представления и функции TS.
- Замок на диалог (D-AS-47); PDF читается вне замка.
- Структура обращения — `AS_manifest.md`; справочники живут только в PostgreSQL, код их не дублирует.
- `tests/conftest.py` подменяет `AS_variants.pick` только у 1.0: такую же подмену сделать в `AS_tests/conftest.py` копии.

## Tests
- autocash/modules/autosup_1_5/AS_tests/
- autocash/modules/autosup_1_0/AS_tests/
- autocash/modules/autosup_1_0/AW/AW_tests/AW_test_away.py
- autocash/modules/autosup_1_0/EW/EW_tests/EW_test_endwork.py
- tests/unit/test_module_contracts.py
- tests/acceptance/test_fresh_install.py

Перенести все тесты 1.0, кроме привода; ожидания не менять, только имена. Добавить `AS_test_copy.py`:
- **копия полная:** после миграций строки каждого справочника `as15_*` равны строкам `as1_*`;
- **выключен:** модуль загружен с аккаунтом в `accounts`, `/as15` не включали — игроку ничего не ушло, обращения нет;
- **включён:** после `/as15 on` тот же игрок получает ответ, обращение видно в `as15_v_appeals`, а в `as1_v_appeals` его нет;
- **одна версия на аккаунт:** обе версии включены на одном аккаунте — отвечает только 1.0, один раз;
- **отладка:** `/asd15` ведёт диалог, 1.0 и away при этом молчат; при включённом `/asd` молчит 1.5;
- **чужое обращение:** открытое обращение 1.0 остаётся нетронутым, ошибки в `errors` нет.

## Docs to update
- `autocash/modules/autosup_1_5/AS_readme.md`, `AS_manifest.md`, `AS_dictionary.md`: переписать под 1.5; в readme — чем отличается от 1.0,
  как включить (строка в `config`, `accounts`, выключить 1.0 на аккаунте, `/as15 on`), что привод и бот остаются в 1.0.
- `dev/prefix/modules/AS15.md`: новый, по образцу `AS.md`.
- `CHANGELOG.md` («Не выпущено»), `knowledge/decisions.md` (D-AS-54; сначала проверить, что номер свободен), `knowledge/contracts.md`.
- `dev/state.md`: 1.5 есть в коде, выключен, в `config` не вписан.

## Done when
- `check.ps1`: ruff, mypy и тесты без ошибок; в проверке Files допустимы только файлы, изменённые до этого задания, — перечислить их
  в REPORT.md.
- Поиск `as1_`, `as1:`, `as1.`, `autosup_1_0` по `autosup_1_5/` находит только: контракт 1.0, `rule = 'as1.drive'`, тесты сравнения,
  тексты о 1.0. Список — в REPORT.md.
- REPORT.md: статус, изменённые файлы, вывод check.ps1.

## After the task (делает Архитектор, не Разработчик)
Просмотр diff, полный прогон тестов, сверка справочников живой БД с миграцией (только чтение), строка `autosup_1_5` с `accounts: []` в
`config/autocash.yaml` и перезапуск Autocash — после согласия заказчика.
