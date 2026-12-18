# IX — Index (`modules/index/`)

Карточки в группе с ролью `index` (политика `presence`, команды ловит экспресс-хук): `u <ID>` — пользователь (сначала MelID, затем TGID), `p <ID>` — игрок, `g <ID группы>` — группа; без «/». Только чтение (D-IX-1…3).

**Права:** manager, admin, dev (`directory.MANAGERS`); иначе — отказ в logs.
**Читает:** `orders_v_*`, `players_v_*`, `rm_v_users`, `rm_v_groups`, `ts_v_tickets`.
**Таблиц нет.** Метки VIP и scamer в карточке (D-RM-20, D-RM-21).
**Файлы:** `IX_module.py`, `IX_readme.md` (форматы карточек).
