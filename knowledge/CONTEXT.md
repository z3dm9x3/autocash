# Autocash — контекст разработки (карта для Claude и людей)

Этот файл — готовый контекст: что есть в коде, где лежит, как связано и в каком состоянии. Читать вместе с
`AGENTS.md` (правила работы) — их оба подключает `CLAUDE.md`. Подробности модуля — в его `<ПРЕФИКС>_readme.md`,
решения — `knowledge/decisions.md` (номер D-… в скобках), предметные знания о сообщениях касс — `knowledge/`.
Обновлять этот файл при каждом изменении модулей, таблиц, протоколов или порядка эксплуатации.

Состояние на **2026-11-28**.

---

## 1. Правила заказчика, действующие всегда

- **Сначала обсуждаем, потом код.** Новое (функция, модуль, поведение) — сначала план и вопросы текстом, код — после «да»/«делай». Прямое указание («применить», «исправь», «удали») — делать.
- **Секреты не выводить:** DSN, ключ сессий, пароли. В скриптах читать `pg.env`, печатать только хост/порт при отладке.
- **БД — только чтение** при осмотре (`SET default_transaction_read_only = on`). Запись — только согласованная или через функции самих модулей.
- **Не открывать второе подключение Telethon** к сессии пула (риск `AUTH_KEY_DUPLICATED`). Telegram — только через работающий Autocash.
- **Не писать в Telegram без одобрения** (в т. ч. команды от аккаунтов пула).
- **Cash Monitor Dev не трогать** — ни базу (порт 5433), ни файлы (D-INDEP-1).
- **Имена файлов модулей — с префиксом модуля** (AGENTS.md, правило 11).
- Ответы пользователю — по-русски, коротко; без кода, если просят «только ответ».

## 2. Машина и эксплуатация (Windows, машина разработки = рабочая)

| Что | Где |
|---|---|
| Проект | `C:\Users\user\remote-project\Autocash 1.1` (не git-репозиторий на этой машине) |
| Секреты | `C:\Users\user\remote-project\secrets\AutoCash Secrets\` — `pg.env` (`AUTOCASH_PG_DSN`), `session.key`, `sessions\` |
| PostgreSQL Autocash | PG 16, порт **5434**, данные `%USERPROFILE%\Documents\AutoCash Data\pg`, журнал `pg.log` там же. Скрипт `deploy/windows/autocash-pg.ps1 start|stop|status` |
| Логи Autocash | `data\run.log` (stderr, основной), `data\run.out.log`, старые — `data\run.<время>.log` |
| Сторож | задача планировщика **`Autocash watchdog`**: раз в 10 мин и при входе — `deploy/windows/autocash-watch.ps1`. Нет базы → запускает; нет процесса `autocash.cli.run` → запускает Autocash. Журнал `data\watch.log`. `-Install` / `-Uninstall` |
| Пул | один аккаунт **Dmitry** (TGID 8201927395), часы работы — `accounts\acc_8201927395 Dmitry RUCASH\account.yaml` |
| Бот платформы касс | 7185799444; координатор Полигона — 7973286850 (`defaults.senders` → `kassa_bot`) |
| Группа `logs` | `service_chats.logs` в `config/autocash.yaml` |

**Перезапуск Autocash** (рабочий способ): остановить процессы `python.exe` с `autocash.cli.run` в командной строке (их два — лаунчер venv и сам процесс) и запустить `autocash-watch.ps1` — он сделает ротацию `run.log`, передаст секреты через окружение и запустит. Миграции модулей применяются при старте. Идущий скан SS продолжается сам, память скана восстанавливается из файлов (D-SS-8).
`deploy/windows/autocash-run.ps1` устарел: ищет секреты в `Documents\AutoCash Secrets`, которых нет.

**Осмотр БД (только чтение)** — скрипт в scratchpad по образцу:
```python
dsn = next(l.split("=",1)[1].strip() for l in Path(r"...\secrets\AutoCash Secrets\pg.env").read_text("utf-8-sig").splitlines() if l.startswith("AUTOCASH_PG_DSN="))
c = await asyncpg.connect(dsn); await c.execute("SET default_transaction_read_only = on")
```
Запускать `.\.venv\Scripts\python.exe <файл>` из корня проекта.

**Проверка кода:** `.\.venv\Scripts\python.exe -m ruff check autocash tests`, `-m mypy autocash`, `-m pytest -q -p no:cacheprovider [путь]`. Тестовый PostgreSQL поднимается сам. Полный прогон ~10 мин — в фоне. Нестабильные тесты: `test_out_of_hours…` автосапа (зависит от часов), изредка тайминги на перегруженной машине.

## 3. Конвейер ядра

```
Telegram (Telethon, пул 1–10 аккаунтов)
  → Gateway (сырое событие, trace_id; express-хуки QK/CBC, хуки черновиков QK2)
  → Extractor (нормализация, признаки)  → SQLite-буфер (WAL)  → Uploader (пачки) → PostgreSQL `messages`
  → Сортировщик (правила шаблонов → msg_type, поля)  → Менеджер очереди  → Модули (handle)
  → Outbox (единственный, кто пишет в Telegram)
```

| Пакет `autocash/core/` | Что |
|---|---|
| `gateway` | приём событий всех аккаунтов, `OwnMessages` (своё — не команда), express/draft-хуки |
| `extractor`, `buffer`, `uploader` | признаки, SQLite-буфер, пачки в PG (`messages`: текст, `media_type`, `file_name`, `forwarded`, версии правок) |
| `sorter` | правила шаблонов: `sources` (старое), **`defaults.template_by_role`** (группы dop/ww → шаблон `kassa_cards`), `defaults.senders` (роли отправителей) |
| `queue` | очереди модулей в памяти |
| `outbox` (`OBX_*`) | задачи на запись: антифлуд (20 записей/мин на аккаунт, 1 в 2 с на чат), роутер, подтверждение, предохранитель FloodWait, экспресс-полоса. Действия: `send`, `pin`, `delete`, `forward` (в т. ч. `reply_to`), `edit`, **`react`**; цепочки шагов `chain` на одном аккаунте |
| `pool` | аккаунты, лимитер (20 чтений/мин), членство в чатах, опрос групп раз в 60 с, протокол `pool.account_added` |
| `protocols` | `emit(conn, protocol, subject, data)` — одноразовые процессы с уникальной парой (protocol, subject), `protocol_runs`; модуль получает их в `on_protocol` |
| `commands` | системные команды `/trace /stuck /retry /cancel /queue /accounts /coverage /status /reload /metrics /backfill /obx`; права `can_run`/`deny` (отказ — в logs) |
| `directory` | роли пользователей/групп в памяти (из RM), `USER`, `STAFF = casher, support, manager, admin, dev` |
| `storage` | `Database` (asyncpg), пакетный писатель, миграции ядра `core/storage/migrations/NNN_*.sql` |
| `telegram` | абстракция клиента `api.py` + `telethon_client.py`; фейковый Telegram для тестов — `tests/fake_telegram/server.py` |
| `reactions`, `trace`, `web` | правила-реакции (старое), трассы, веб-админка (выключена) |

**API модуля** (`autocash/modules/api.py`): класс `Module` — `name`, `subscriptions` (типы сообщений), `commands`, `commands_logs_chat` (команды в группе logs), `commands_any_chat`, `private_dialogs`, `protocols`, `config_model` (pydantic), `migrations` (папка SQL), `periodic_s` + `periodic()`, `start()`, `handle(event, ctx)`, `on_protocol()`, `express()`/`draft()` (модули-исключения). `Services`: `db`, `runtime()` (конфиг, directory), `notify(text)` → logs, `outbox(draft, module)`, `read_dialog`, `read_history`, `chats()` (членство: чат → аккаунты), `accounts()`, `resolve`, `wake_protocols()`. В Telegram — только `OutboundDraft` (`autocash/core/outbox/OBX_tasks.py`).

## 4. Модули

Включены в живом конфиге: `role_manager`, `players`, `autosup` (снова с 2026-11-27, `/as` — on), `ticket_system`, `quickkast`, `orders`, `silent_seeker`, `combinator`, `cbc`. Черновики старых этапов: `deposits`, `demo` (без префиксов, не включены).

| Модуль (папка) | Префикс | Назначение | Команды | Таблицы | Протоколы |
|---|---|---|---|---|---|
| `role_manager` | RM | пользователи, группы, роли, права; регистрация контакта | `/urole`, `/grole`, `/rm set|?|id` | `rm_users`, `rm_groups`, `rm_roles`, `rm_permissions`, `rm_history` | пишет `contact.first`, `contact.second` |
| `players` | players | PlayerID: граф связей TGID—MelID, склейка в меньший номер, staff-связи | `/player`, `/unlink`, `/relink` | `players`, `players_links`, `players_nodes`, `players_journal`, `players_names`, `players_marks` | — |
| `orders` | orders | депозиты, выводы, выданные реквизиты, кассы и кассиры; живой приём карточек | `/dev dep|ww mel|tg|player` (в logs) | `orders_deposits`, `orders_deposit_messages`, `orders_withdrawals`, `orders_requisites`, `orders_kassas`, `orders_kassa_senders`, `orders_settle`, вид `orders_kassa_cashiers` | — |
| `silent_seeker` | SS | тихий скан истории групп DOP/WW в orders; память скана в файлах | `/ss scan [full]`, `/ss stop`, `/ss` (в logs); `SS_cli scan|status` | `ss_runs`, `ss_chats`; файлы `SS_cache/` | — |
| `ticket_system` | TS | тикеты игроков, C-ticket (D/WW/Q), кейс тикета (этапы флоу), поиск вывода по коду | — | `ts_tickets` (+`case_*`), `ts_ticket_messages`, `ts_case_journal` | пишет `ticket.d|ww|q` |
| `autosup` | AS | общение с игроком в личке: ID, часы работы, away, флоу WW | `/as on|off|?` (группа tech) | `as_dialogs`, `as_settings`, `as_away` | слушает `contact.*`, `ticket.*`, `pool.account_added` |
| `quickkast` | QK | триггер оператора в личке → шаблон (экспресс-полоса) | `/qk …` | `qk_settings`, `qk_profiles`, `qk_templates`, `qk_chat_state`, `qk_events` | — |
| `quickcast2` | QK2 | шаблон по облачному черновику `ТРИГГЕР\` | `/qk2 on|off|stats` | `qk2_settings`, `qk2_events` | — |
| `combinator` | CB | `/cb` — цепочка действий из аргументов (fwd, send, reply) | `/cb …` | `cb_runs` | — |
| `combinator/CBC` | CBC | CB Content: пост канала в шаблон текста → боту по расписанию + команда рассылки; watcher — пост канала со словом → отправка (D-CBC-14); /cbc info — инструкции, CBC_guide.md — для операторов (D-CBC-15) | `/cbc …` (группы cbc/cbcdb) | схема `cbc` | — |
| `focus` | FC | тег аккаунта пула в любой группе → уведомление и табло в группе focus, время реакции (медиана) | `/fc close [N]`, `/fc add|del username`, `/fc list` (группа focus), `/fc off|on` (любая группа) | `fc_requests`, `fc_boards`, `fc_journal`, `fc_watch`, `fc_mute` | — |

Роли групп: `other` (по умолчанию, не читается), `tech`, `dop`, `ww` (читаются), `cbc`, `cbcdb` (берёт только CBC), `focus` (группа FC, не читается). Роли пользователей: `user` (по умолчанию), `casher`, `support`, `manager`, `admin`, `dev`. **Плеер — не роль**, а PlayerID модуля players (D-RM-18).

## 5. Сквозные процессы

### 5.1 Заявки касс (orders, D-ORDERS-10…12)
- Группы с ролью `dop`/`ww` получают шаблон `kassa_cards`: `orders.card` (бот, текст `[ДЕПОЗИТ…`, `[ВЫВОД]`, `❌ Заявка #`, `✅ Депозит принят`), `orders.requisite` (бот в dop: «Реквизиты успешно отправлены…», «✅ Реквизиты выданы»).
- Живой приём (`orders_live.py`) и скан (SS) пишут **одной SQL-функцией `orders_take_card`**; старая версия карточки не заменяет новую. Пересланная копия — не карточка.
- Разбор — в SQL: `orders_parse` = `orders_parse_card(orders_ids_old_form(t))`. **С 2026-11-26 формат:** `TG` — TGID, `ID` — MelID (раньше `ID` — TGID, `Номер счёта` — MelID); разбор понимает оба (D-ORDERS-12).
- Человек карточки → юзер `rm_users` (`source = cards`, один раз) и пара TGID—MelID в players: живой приём — сразу; **скан — только в конце всего запуска** (`orders_settle_cards`, инкрементально по `orders_settle`).
- Кассир — автор сообщения, на которое бот ответил «Реквизиты успешно отправлены пользователю ID|TG …»; роль `casher`, если нет роли или `user` и нет PlayerID. Выдача → `orders_requisites`, реквизит, банк, ФИО, бонус, итог — в депозите.

### 5.2 Скан истории (SS, D-SS-1…8)
- Читает группы DOP/WW (по роли, иначе по названию), **от старых сообщений к новым**, страницами по 100, одна страница на аккаунт за раз, `share` (сейчас 0,45) от лимита чтений → ~9 страниц/мин/аккаунт ≈ 50 тыс. сообщений/ч. Упор — лимит чтений Telegram; второй аккаунт в тех же группах ≈ ×2.
- Прогресс `ss_chats.last_msg_id` — со страницей; память «кто кому ответил» — в `silent_seeker/SS_cache/SS_memory_<чат>.json` после каждой страницы (переживает `Stop-Process`).
- Итог и разноска юзеров/пар — в конце запуска.

### 5.3 Контакт и ID (RM + AS, D-AS-1…10)
- **Открытие тикета** (`AS_open.py`, `as_openings`, D-AS-10): на первое сообщение нового тикета 5 с тишины, затем: признак без ID → «Здравствуйте! Пришлите ваш ID, чтобы решить ваш вопрос с депозитом|выводом» (DQ-id/WQ-id); ID без признака → «Здравствуйте! Уточните, … вывода или депозита?» (CQ-type, поиск признаков +6 рабочих часов); оба → «Здравствуйте!» + флоу; ничего → C-ticket молча, в конце без ID — Q-id. ID спрашивается всегда, новый MelID → новая связь в players. Персонал и боты касс — без тикетов.
- **Первый контакт** (`contact.first`/`second` от RM) — только человек, впервые увиденный системой, **без PlayerID**: 60 с, затем «Здравствуйте!\nПришлите ваш ID» (если открытие ещё не спросило), ожидание до 7 дней. История диалога не просматривается (второй контакт как отдельный протокол упразднён).

### 5.4 Тикеты и флоу WW (TS + AS, D-TS-1…6, D-AS-9)
- Autosup передаёт каждое личное сообщение игрока (не персонала) в TS (`TS_api.receive`) — даже при `/as off`. Без загруженного модуля autosup тикеты не создаются вовсе.
- Один открытый тикет на игрока, **тикеты не закрываются**. C-ticket за 60 с: код вывода этого игрока → WW; триггеры D/WW; оба → Q; ничего → Q.
- Кейс тикета (`ts_tickets.case_state`): этапы `WW1…WW9`/`D1…D9`, запросы `WQ-…`/`DQ-…`, ошибки `WE-…`/`DE-…`; у C и Q этапов нет. Журнал `ts_case_journal`.
- Флоу WW (`AS_ww.py`) начинается после открытия (ID и тип известны): WQ-code «Пришлите ваш четырехзначный код вывода» (код в любом сообщении) → WW1 (реакция 👀, запись в logs, поиск вывода TGID → MelID → PlayerID + код) → WW2 (пересылка карточки ответом на код + «По этой заявке обращаетесь?») | WE-permission (аккаунт не в группе карточки) | WE-timeout (6 рабочих часов аккаунта). Нерабочее время — сообщения игроку ждут через Outbox `not_before`.

### 5.5 Обращения Focus (FC, D-FC-1…7)
- Экспресс-хук: тег аккаунта пула (`@username`, упоминание по имени) в любой группе, включая `other` → `fc_requests` (одно на сообщение, сколько бы аккаунтов ни видели) → уведомление «Нужна помощь кассиру в <группа>!» в группу focus.
- Хук реакций ядра (`reaction_path`, событие `reaction`): любая реакция на сообщение с тегом закрывает обращение. Опросов нет — только обновления Telegram у всех аккаунтов пула.
- Учтённое время 11:05–23:55 МСК; оценки ⚡🟢🟡🟠🔴💀, 🔵 — реакция вне учтённого времени, 🤖 — `/fc close`; медиана без 🔵 и 🤖.
- Список тегов (D-FC-7): юзернеймы аккаунтов пула + `/fc add username` − `/fc del username`, показ `/fc list`; таблица `fc_watch`.
- Табло в 11:00, 15:00, 19:00 МСК, закрепляется: все обращения смены; предыдущее удаляется после доставки нового, последнее остаётся. Правка табло — `edit` + `may_resend`: при долгой недоступности автора (120 с) Outbox перевыпускает табло с другого аккаунта (D-FC-3).

### 5.6 Обратная связь (AGENTS.md, правило 9)
Ответ на команду — автору в тот же чат; побочные эффекты и ошибки — в группу `logs`; в затронутые группы ничего; без прав — отказ в logs. Всё, что модуль пишет в чат кроме этого, описано в его readme.

## 6. Миграции

Ядро — `autocash/core/storage/migrations/` (последняя `018_outbox_edit_resend.sql`). Модули — `<модуль>/<ПРЕФИКС>_migrations/` (orders — до `007_ids_tg.sql`, AS — `005_as_openings.sql`, TS — `004_ts_opening.sql`, RM — `008_rm_focus_role.sql`, FC — `003_fc_mute.sql`). Применяются при старте Autocash; новая миграция — только новым файлом, старые не правятся.

## 7. Состояние и открытые задачи (2026-11-27)

- **Скан #1** идёт (на 26.11 вечером: 40 из 189 групп, 1,87 млн сообщений, 609 тыс. карточек, FloodWait 0; WW ещё не начаты). Пары и юзеры из скана появятся только в конце запуска.
- **Предложено, ждёт решения:** разноска юзеров и пар после каждой дочитанной группы и догон уже прочитанного частями; `/dev find <MelID|TGID|#игрок> <сумма|имя файла>`; закрытие тикетов.
- **Скан ускорен до понедельника 30.11 06:00 МСК** (D-SS-9): share 0,85, backfill_share 0,9; задача `Autocash SS tempo back` вернёт 0,45/0,5. Фактически скан упирается в общий бюджет чтений аккаунта (20/мин, половину берёт опрос групп) — ~10 страниц/мин.
- **Autosup включён 2026-11-27**: протокол ID, ответ в нерабочее время (`away_text` — текст заказчика от 27.11 в `config/autocash.yaml`), тикеты TS, открытие тикета (с 28.11), флоу WW. Часы аккаунта Dmitry — пн–пт 11:00–17:00 МСК.
- **Focus (FC) включён 2026-11-27** (`modules.focus: {}`). Осталось: роль `focus` группе (`/grole <ID> focus`) и проверка на живом Telegram, приходят ли аккаунту обновления о реакциях в группах (D-FC-2).
- Устаревшее: шаблон `kassa` в `autocash.yaml` (`sources: []`), модули `deposits`/`demo`, `autocash-run.ps1`, `main.py` (прототип).

## 8. Где что искать

| Нужно | Где |
|---|---|
| Правила работы, принципы, глоссарий | `AGENTS.md` |
| ТЗ | `knowledge/TZ.md` |
| Почему сделано так | `knowledge/decisions.md` (D-RM, D-AS, D-TS, D-ORDERS, D-SS, D-PLAYERS, D-OBX, D-CB, D-CBC, D-QK, D-INDEP) |
| Форматы сообщений касс | `knowledge/deposits.md`, `withdrawals.md`, `cashiers.md`, `tickets.md` |
| Эксплуатация сервера | `knowledge/ops.md` |
| Образцы сообщений для тестов | `tests/fixtures/messages/` |
| История изменений | `CHANGELOG.md` |
| Модуль | `autocash/modules/<имя>/<ПРЕФИКС>_readme.md` |
