# Контракты данных между модулями (ТЗ-14, D-ARCH-1)

Модуль читает чужие данные только через представления владельца `<владелец>_v_*` и пишет только через функции
владельца. Сторож — `tests/unit/test_module_contracts.py` (разбор SQL-строк модулей); его список `EXCEPTIONS` —
ещё не переведённые обращения, он только сокращается.

## Контракты владельцев

| Владелец | Представления (чтение) | Функции (запись и сложные операции) |
|---|---|---|
| orders | `orders_v_deposits`, `orders_v_deposit_messages`, `orders_v_withdrawals`, `orders_v_kassas`, `orders_v_requisites`, `orders_v_kassa_cashiers`, `orders_v_kassa_senders` (миграция `orders/016_contracts.sql`), `orders_v_paid` (`orders/017_contracts_paid.sql`), `orders_v_cassa` (`orders/019_contracts_cassa.sql`), `orders_v_requests` — реквесты игрокам (`orders/023_requests.sql`, D-ORDERS-28); `orders_v_cassa_sheet` — вместе с таблицей `orders_cassa_sheet` (D-ORDERS-21) | `orders_take_card`, `orders_set_appeal_flag`, `orders_parse`, `orders_ww_main`, `orders_kassa_name`, `orders_add_requisites`, `orders_apply`, `orders_deposit_files`, `orders_deposit_recompute`, `orders_set_file` |
| role_manager | `rm_v_users`, `rm_v_groups`, `rm_v_roles` (`RM/028_rm_contracts.sql`), `rm_v_sup_kassas` — кассы групп sup (`RM/033_rm_sup_kassas.sql`, D-RM-34) | `rm_register_user(tg, source, username)` — человек, увиденный другим модулем; `rm_auto_role(tg, role, source, from[])` — автоматическая роль (кассир) (`RM/029_rm_functions.sql`) |
| players | `players_v_players`, `players_v_links`, `players_v_nodes`, `players_v_names` (`players/002_players_contracts.sql`), `players_v_main_mels`, `players_v_user_chats`, `players_v_player_chats` (`players/003_players_main_chats.sql`) | функции `players_store` (вызов из Python) |
| cashcard | `ck_v_cards` (`CK/006_ck_contracts.sql`) — для ORS `/stat sup` | — |
| bot | `bot_v_content_drafts` — черновики Content (`BOT/012_bot_v_content_drafts.sql`, D-AS-53): читает AS 1.0 | — |
| ticket_system | `ts_v_tickets`, `ts_v_appeals`, `ts_v_appeal_channels`, `ts_v_appeal_messages` (`TS/018_ts_store.sql`), `ts_v_appeal_flags` (`TS/019_ts_appeal_flags.sql`) | `ts_open`, `ts_find_open`, `ts_take`, `ts_update`, `ts_merge`, `ts_set_flag`, `ts_clear_flag` (`TS_store`); `TS_flags.mark`, `TS_codes` (Python) |
| autosup_1_0 | `as1_v_appeals`, `as1_v_messages`, `as1_v_categories`, `as1_v_case_types`, `as1_v_stages`, `as1_v_drive` (`AS1/018_as1_contracts.sql`) | `AS_api`: обращения бота (`open_bot`, `take_bot`, `close_bot`), `push_stack` / `set_stack`, `debug_on` / `debug_off` / `debug_as`, `drive`; `AS_contract`: шаблон игроку в ЛС аккаунта пула — `send_template`, `template_state`, `cancel_template` (D-ORDERS-28) |
| autosup_1_5 | `as15_v_appeals`, `as15_v_messages`, `as15_v_categories`, `as15_v_case_types`, `as15_v_stages`, `as15_v_debug` (`AS15/001_as15_core.sql`; `as15_v_debug` читает away), `as15_v_chats`, `as15_v_chat_appeals`, `as15_v_chat_messages` (`AS15/002_as15_chats.sql`) | как у 1.0, без `drive`; пока никто не вызывает (D-AS-54) |

Представления — `SELECT *` на момент миграции: PostgreSQL фиксирует список колонок, новые колонки таблицы в
представление сами не попадают; изменение колонки, которую видит представление, требует правки представления в той
же миграции владельца (иначе миграция упадёт — изменение не пройдёт молча).

## Потребители (инвентаризация 2026-12-14)

| Потребитель | Чужие объекты | Состояние |
|---|---|---|
| cashcard | orders: deposits, deposit_messages, withdrawals, kassas, requests (👌 не снимает 🕊 реквеста, D-ORDERS-28); rm: groups, roles; функции `orders_parse`, `orders_ww_main` | **переведён** (только чтение) |
| index | orders: deposits, withdrawals, kassas, requisites, kassa_cashiers; players: players, links, names, nodes; rm: users, groups; ts: tickets | **переведён** |
| orders/ORS | cashcard: `ck_cards` (`/stat sup`) | **переведён** на `ck_v_cards` (обращения sup — карточки Cashcard, в TS их нет; поведение не меняется) |
| autosup_1_0 | orders: deposits, deposit_messages, withdrawals, kassas, paid; players: links, nodes, players; rm_users; ts: через свои представления над `ts_v_*` и функции TS | **переведён** (выпуск 3, 2026-12-15) |
| autosup_1_5 | то же, что у 1.0; as1: `AS_contract` | **на контрактах** с создания (D-AS-54) |
| bot | as1: `as1_v_*` + `AS_api`; orders, players, rm: `*_v_*` | **переведён** (выпуск 3) |
| ticket_system | orders: `TS_codes` (поиск вывода по коду) — `orders_v_*`; запись в rm была у кода 0.5 (удалён) | **переведён** (выпуск 3) |
| role_manager | orders (чтение), players_nodes | **переведён** (выпуск 2) |
| silent_seeker | orders (чтение) + функции orders; rm_groups, rm_users | **переведён** (выпуск 2) |
| orders | players_links, players_nodes (чтение), rm_groups (чтение); пользователи и роль кассира — `rm_register_user`, `rm_auto_role`; реквесты (D-ORDERS-28) — `AS_contract.send_template` / `cancel_template`, `IF_contract.send_to_user` / `cancel_send` | **переведён** (выпуск 2) |
| players | — (в коде чужих таблиц нет; `rm_*` только в миграции переноса 001) | без нарушений |
| quickkast, quickcast2 | — (ложное срабатывание первого скана) | без нарушений |
| combinator (CBC) | rm_users (чтение) | **переведён** (выпуск 2) |

## Как не нарушить (2026-12-15)

Причина нарушений 14.12 (бот, задачи кассиров D-BOT-8): код написан 11.12, до правила (14.12); сессия, начатая
раньше, правила не видела, а §4 CONTEXT.md называл таблицы (`rm_users`, `orders_kassas`) без пометки «внутренние».
Сторож при этом не проверял новые модули (список папок был задан вручную). Теперь: правило — в §1 CONTEXT.md и в
Definition of Done (AGENTS.md, правило 7); сторож сам находит все папки `autocash/modules/*` и `bot`.

## Файлы контрактов и вызовы (ТЗ-15, D-ARCH-4, 2026-12-15)

Другой модуль импортирует у владельца только `<ПРЕФИКС>_contract.py` (сторож — `test_modules_import_only_the_contracts_of_other_modules`).

| Владелец | Файл | Состав | Кто вызывает |
|---|---|---|---|
| ticket_system | `TS_contract.py` | `find_open`, `open`, `take`, `said`, `update`, `close`, `merge`, `set_flag`, `clear_flag`; `mark`, `AUTO`, `MANUAL`, `deposit_key`, `withdrawal_key`; `find`, `Withdrawal`, `code_candidates` | AS 1.0 (`AS_engine`), Cashcard (`CK_eyes`) |
| autosup_1_0 | `AS_contract.py` | обращения бота, движок для botsup (`bound`, `CHANNELS`, `fields_of`), стек «Назад», debug, `debug_is_on` (включён ли `/asd`), `drive`, `pick`; шаблон в ЛС: `send_template` (под замком диалога D-AS-47), `template_state`, `cancel_template` | бот, botsup; orders (реквесты, D-ORDERS-28); autosup_1_5 (`bound`, `debug_is_on`, `drive`) |
| autosup_1_5 | `AS_contract.py` | как у 1.0, без `drive`; чаты: `chat_of`, `find_chats`, `set_pinned`, `add_redirect` (D-AS-55) | — |
| orders | `orders_contract.py` | `cashiers`, `find_kassa`, `media_name`, `settle_cards`; поиск заявки: `find_orders`, `distinct_orders`, `Order` (D-ORDERS-30) | AS 1.0, RM, SS |
| players | `players_contract.py` | `add_link`, `note_name`, `idents`, `resolve`, `heal`; `main_mel` (D-PLAYERS-6), `add_chats`, `chats_of` (D-PLAYERS-7) | orders, AS 1.0, AS 1.5 |
| role_manager | `RM_contract.py` | `bare`, `SERVICE_USERS` | AS 1.0, AW, бот |
| combinator/CBC | `CBC_contract.py` (в папке подмодуля; сторож понимает контракт подмодуля) | `targets`, `target`, `compose`, `create`, `cancel`, `content_runs`, `pics`, `add_upload`, `matches`, `pic_card`, `texts`, `full_texts`, `text`, `bank` (файлы CBC Bank), `mailings_of`, `add_emoji`, `emoji_asked`, `links`, `link`, `design_series`, `design_card`, `design` (`CBC_design`: «Актуал матч», D-CBC-19), `add_text`, `add_pic`, `add_link`, `add_source`, `address_of`, адреса с сайта (D-CBC-28): `addresses`, `address`, `add_address`, `address_invite`, `address_retry`; `channel_ready`, `db_group`, `add_forwarded_text`, `is_v4`, `rule` (`CBC_rule`), `mailings` (`CBC_mailings`), `change`, `edit` (`CBC_edit`), `links_by_emoji` (`CBC_links`), `link_has_place` (D-CBC-20) (Content, D-BOT-10, D-BOT-12, D-CBC-18); привод (D-AS-53): `command_of`, `answer_of`, `find_runs` (рассылки по номеру или названию, завершённые тоже) | бот, AS 1.0 (`AS_drive`, `AS_cli`) |
| informator | `IF_contract.py` | `store` (черновик, группы, `create`), `players` (разбор списка игроков), `text`, `Group`; разовая отправка одному игроку: `send_to_user`, `cancel_send`, `PENDING`, `DELIVERED` | бот (`BOT_informator.py`); orders (реквесты, D-ORDERS-28) |
| quickkast | `QK_contract.py` | `Catalog`, `Resolved`, `shared` | QK2 |
| pdf_reader | `PDFR_contract.py` | `to_text`, `to_document`, `PdfDocument`, `PdfError` | AS 1.0, Check Reader |
| cashcard | `CK_contract.py` | `units`, `duration`, `link`, `slot_now`, `working`; `fail` — сбойчеки: чтения и `act` (D-CK-24) | бот (табло задач); сайт (`fail`, D-WEB-16) |

Импорт классов чужих модулей вне тестов — нет (шаг 4 ТЗ-15: при инвентаризации не найдено).

## Реестр переключателей ядра (D-CORE-1, 2026-12-21)

Таблица `switches` (ядро, `033_switches.sql`) — не данные модуля: модули к ней обращаются только через
`Services.switches` (`register`, `is_on`, `since`, `set`, `listen`; `autocash/core/switches.py`), SQL к ней в модулях
нет. Вне Autocash пишет только сайт касс — функцией `autocash.core.switches.write(con, name, on, "site:<логин>")`
(строка с `site = true`), читает — `SELECT … FROM switches`. Имена: `rq` (orders), `qk`, `qk2`, `web`, `drive` (AS 1.0), `cbcaddr` (CBC).
Хук ядра `Module.delete_path` / `deleted()` (D-FC-10) — каждое удаление сообщения, как хук реакций.


