# AS — Autosup 1.0 (`modules/autosup_1_0/`, модуль `autosup_1_0`; подмодули AW, EW)

Обращения игроков в личках аккаунтов пула: категория → тип кейса → стадии. Справочники — в PostgreSQL, код — движок стадий и действия. Структура — `AS_manifest.md`, кейсы — `knowledge/cases.md` (D-CASE-1). Включён на аккаунтах из `config.accounts` (сейчас Dmitry); `drive_accounts` — тестовый привод; в группе `cbc` — только при `/drive on` (реестр, по умолчанию выключен, D-AS-53).

**Файлы:** `AS_module.py`, `AS_engine.py` (движок, `ACTIONS`), `AS_directory.py`, `AS_search.py`, `AS_receipt.py`, `AS_greet.py`, `AS_debug.py` (`/asd`), `AS_locks.py` (замок на диалог, D-AS-47), `AS_variants.py`, `AS_api.py`, `AS_contract.py`, `AS_drive.py`, `AS_cli.py`, `AS_scenarios.py`, `AS_dictionary.md`.
**Таблицы (внутренние):** `as1_categories`, `as1_case_types`, `as1_steps`, `as1_stages`, `as1_transitions`, `as1_triggers`, `as1_answers`, `as1_words`, `as1_phrases`, `as1_runs`, `as1_journal`, `as1_debug`; `as1_appeals` / `as1_messages` — представления над TS.
**Контракт:** `as1_v_appeals`, `_messages`, `_categories`, `_case_types`, `_stages`, `_drive`; `AS_contract.py`: обращения бота (`open_bot`, `take_bot`, `close_bot`), `bound`, `CHANNELS`, `fields_of`, стек «Назад», debug, `drive`, `pick`. Вызывают бот и botsup. Чужое — `orders_v_*`, `players_v_*`, `rm_v_users`, `TS_contract`, `PDFR_contract`.

**Кейсы:** DOP<30, DOP>30 (холд, пуши кассе, D-AS-32), HOW2DOP, HOW2WW, WW<48, WW>48 (D-AS-33…35); доп. вопрос → оператор (строка в focus, D-RM-28); возврат к заявке за 24 ч, слежение (D-AS-31).
**Команды:** `/drive on|off` (admin, dev; привод в cbc); `/asd …` в ЛС (support+ и `debug_users`; заявки группы `asdebug`, тикет в памяти, D-AS-30).
**Тест:** `python -m autocash.modules.autosup_1_0.AS_scenarios` (живой, только с одобрения), лог — `knowledge/acceptance/as1_live_log.md`.

**Решения:** D-AS-28…50, D-AS-16 (регламенты), D-AS-12 (приветствия, только user/user_vip, не ботам).
**Открыто:** D-CTX-2 — перевод на `ctx.tx`.
**Подводные камни:** `AS_readme.md` 36 КБ — читать по разделу; Autosup 0.5 (`modules/autosup`) удалён — там только пустые остатки; тексты — с вариантами (D-AS-43).
