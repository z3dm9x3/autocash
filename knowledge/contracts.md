# Контракты данных между модулями (ТЗ-14, D-ARCH-1)

Модуль читает чужие данные только через представления владельца `<владелец>_v_*` и пишет только через функции
владельца. Сторож — `tests/unit/test_module_contracts.py` (разбор SQL-строк модулей); его список `EXCEPTIONS` —
ещё не переведённые обращения, он только сокращается.

## Контракты владельцев

| Владелец | Представления (чтение) | Функции (запись и сложные операции) |
|---|---|---|
| orders | `orders_v_deposits`, `orders_v_deposit_messages`, `orders_v_withdrawals`, `orders_v_kassas`, `orders_v_requisites`, `orders_v_kassa_cashiers`, `orders_v_kassa_senders` (миграция `orders/016_contracts.sql`) | `orders_take_card`, `orders_set_appeal_flag`, `orders_parse`, `orders_ww_main`, `orders_kassa_name`, `orders_add_requisites`, `orders_apply`, `orders_deposit_files`, `orders_deposit_recompute`, `orders_set_file` |
| role_manager | `rm_v_users`, `rm_v_groups`, `rm_v_roles` (`RM/028_rm_contracts.sql`) | `rm_register_user(tg, source, username)` — человек, увиденный другим модулем; `rm_auto_role(tg, role, source, from[])` — автоматическая роль (кассир) (`RM/029_rm_functions.sql`) |
| players | `players_v_players`, `players_v_links`, `players_v_nodes`, `players_v_names` (`players/002_players_contracts.sql`) | функции `players_store` (вызов из Python) |
| cashcard | `ck_v_cards` (`CK/006_ck_contracts.sql`) — для ORS `/stat sup` до ТЗ-13 | — |
| ticket_system | `ts_v_tickets` (`TS/017_ts_contracts.sql`); `ts_v_appeals`, `ts_v_appeal_channels` — ТЗ-13 ч. 3 | `orders_set_appeal_flag` (флаг обращения у заявки) |

Представления — `SELECT *` на момент миграции: PostgreSQL фиксирует список колонок, новые колонки таблицы в
представление сами не попадают; изменение колонки, которую видит представление, требует правки представления в той
же миграции владельца (иначе миграция упадёт — изменение не пройдёт молча).

## Потребители (инвентаризация 2026-12-14)

| Потребитель | Чужие объекты | Состояние |
|---|---|---|
| cashcard | orders: deposits, deposit_messages, withdrawals, kassas; rm: groups, roles; функции `orders_parse`, `orders_ww_main` | **переведён** (только чтение) |
| index | orders: deposits, withdrawals, kassas, requisites, kassa_cashiers; players: players, links, names, nodes; rm: users, groups; ts: tickets | **переведён** |
| orders/ORS | cashcard: `ck_cards` (`/stat sup`) | **переведён** на `ck_v_cards`; после ТЗ-13 — `ts_v_*` |
| autosup_1_0 | orders (чтение и запись: deposits, withdrawals, deposit_messages, paid), players, rm_users, ts_* | вместе с ТЗ-13 |
| bot | as1_* (через AS1), orders, players, rm_users | вместе с ТЗ-13 |
| ticket_system | orders, players, rm_users (запись!) | вместе с ТЗ-13 |
| role_manager | orders (чтение), players_nodes | **переведён** (выпуск 2) |
| silent_seeker | orders (чтение) + функции orders; rm_groups, rm_users | **переведён** (выпуск 2) |
| orders | players_links (чтение), rm_groups (чтение); пользователи и роль кассира — `rm_register_user`, `rm_auto_role` | **переведён** (выпуск 2) |
| players | — (в коде чужих таблиц нет; `rm_*` только в миграции переноса 001) | без нарушений |
| quickkast, quickcast2 | — (ложное срабатывание первого скана) | без нарушений |
| combinator (CBC) | rm_users (чтение) | **переведён** (выпуск 2) |
