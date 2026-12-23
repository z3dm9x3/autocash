# RM — Role Manager (`modules/role_manager/`)

Пользователи, группы, роли, права. По роли группы ядро решает, читать ли её; по роли пользователя — какие команды доступны. Справочник ролей — `knowledge/roles.md`.

**Файлы:** `RM_module.py`, `RM_ids.py`, `RM_cli.py`, `RM_contract.py`, `RM_migrations/`, `RM_readme.md`.
**Таблицы (внутренние):** `rm_users`, `rm_groups`, `rm_roles` (`policy` full/presence), `rm_permissions`, `rm_history`, `rm_managers`, `rm_sup_kassas`.
**Контракт:** `rm_v_users`, `rm_v_groups`, `rm_v_roles`, `rm_v_sup_kassas`; SQL `rm_register_user(tg, source, username)`, `rm_auto_role(tg, role, source, from[])`; Python `RM_contract.py`: `bare`, `SERVICE_USERS`. Роли в памяти — `core/directory.py`.

**Команды:** `/urole <TGID> [роль|scamer|-scamer|bot|-bot|content|-content]`, `/urole add <код>`; `/grole [<ID>] [роль|-роль]` (без ID — текущая группа, D-RM-28), `/grole add <код> [политика]`; `/grole <ID> sup <КАССА> [<КАССА> …]` (D-RM-29, D-RM-34); `/grole … manager <код>` (D-RM-32); `/rm set|?|id`.

**Роли пользователей:** `user` (по умолчанию, `source` dm/cards), `user_vip`, `casher`, `casher_polygon`, `support`, `manager`, `admin`, `dev`. Плеер — не роль, а PlayerID (players, D-RM-18). Метки: `scamer` (D-RM-21), `is_bot` (D-AS-16), `content` (D-BOT-10).
**Роли групп:** other, tech, dop, ww, polygon, cbc, cbcdb, cbc_design, focus, command, ts, sup, info, failcheck, bufferbox, wwlogs, index, asdebug, bot*.

**Решения:** D-RM-7 (PG — единственный источник), D-RM-8 (отказ в logs), D-RM-18, D-RM-25 (active групп по заявкам 14 дней), D-RM-26 (все DOP-группы касс — dop), D-RM-30 (протоколы контакта упразднены), D-RM-31/32 (менеджеры по коду).

**Подводные камни:** смена политики роли — только миграцией RM; новый человек из лички — только запись `user`; кассир автоматически — через `rm_auto_role` из orders, не при наличии PlayerID.
