# IF — Informator (`modules/informator/`, D-IF-1)

Рассылки из бота: «ℹ️ Informator ℹ️» (admin / dev). Текст (можно с картинкой) один раз → категория: DOP / WW / SUP (переключатель «Активные ⇄ Все», «Всем», выбор групп) или Player (список MelID/TGID, «Всем», «VIP»).

**Как отправляет:** группам — текст с картинкой (через карточку cbcdb); игрокам — текст один раз в группу с ролью `info`, затем `/send_to_user <TGID>` ответом по одному («Всем» — `/mailing`); приоритет 7, `sender any`. Отчёт «Рассылка №N …» — автору в бот и, для игроков, в info.
**Диалог:** `autocash/bot/BOT_informator.py`; движок — этот модуль.
**Таблицы:** `if_drafts`, `if_mailings`, `if_items` (`IF_migrations/`); роль группы `info` — `RM/032_rm_info_role.sql`.
**Контракт:** `IF_contract.py`: `store` (черновик, группы, `create`), `players` (разбор списка), `text`, `Group`.
**Конфиг:** `modules.informator.config` (всё необязательно).
**Состояние:** «Не выпущено» (2026-12-16) — сверить CHANGELOG.
