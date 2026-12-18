# SS — Silent Seeker (`modules/silent_seeker/`)

Тихий скан истории групп DOP/WW в orders: от старых сообщений к новым, страницами по 100, доля `share` от лимита чтений. Только карточки бота платформы (не пересланные). Итог (юзеры, пары players) — в конце запуска (`settle`, D-SS-5).

**Файлы:** `SS_module.py`, `SS_check.py` (ночная проверка границ), `SS_history.py` (`/history`), `SS_cli.py`, `SS_cache/` (память скана, вне git), `SS_migrations/`, `SS_readme.md`.
**Таблицы (внутренние):** `ss_runs` (kind scan/back), `ss_chats` (`last_msg_id`, `covered_from/to`, `older_from`), `ss_checks`. Чужое — `orders_v_*`, `rm_v_*`, `orders_contract.py`.

**Команды:** `/ss scan [full] [dop|ww]`, `/ss scan back`, `/ss stop`, `/ss` (logs); `/scan [all|роль] [full]` — любые роли кроме other, не кассы — в `messages` (D-SS-11); `/history <TGID> [N]` — диалог файлом (D-SS-13). Без Telegram: `SS_cli scan|status|get` (ставит в очередь работающему Autocash).

**Границы (D-SS-10):** у чата даты прочитанного; 00:00 МСК проверка старше границы (50 сообщений на запрос, служебные отбрасываются); нашлось — дочитывание назад (после 07:00 — `back_day_share` 0,10).

**Решения:** D-SS-1…13, D-ORDERS-8 (вложения).

**Подводные камни:** упор — лимит чтений Telegram; обычные группы дочитывает только их аккаунт (свои номера сообщений); память скана переживает `Stop-Process`; скан идёт сам после перезапуска (D-SS-8).
