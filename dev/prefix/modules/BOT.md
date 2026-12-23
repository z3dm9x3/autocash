# BOT — бот Autosup (`autocash/bot/`, модуль `bot`; подмодуль botsup BS)

Бот — аккаунт пула вида `bot` (`python -m autocash.bot.BOT_login`). Лички — через конвейер (`private_dialogs`), кнопки — хук `callback` Gateway, всё исходящее — Outbox (`via_account`, `markup`). Поведение — по роли RM (своих пользователей нет, D-BOT-3).

**Файлы:** `BOT_module.py`, `BOT_router.py` (роль → флоу `data/<роль>/`), `BOT_menu.py`, `BOT_card.py` (карточка обращения), `BOT_tasks.py` + `BOT_board.py` (задачи кассиров, D-BOT-8/11), `BOT_content.py` («⭐ Content», D-BOT-10/12), `BOT_mailing.py` (Content 4.0, D-BOT-16), `BOT_edit.py` (лист рассылок с кнопками, D-BOT-17), `BOT_informator.py` (IF), `BOT_users.py`, `BOT_config.py`, `BOT_phrases.py`, `botsup/` (BS: «Вопрос по депозиту / выводу» на движке AS 1.0, D-BOT-5/6).
**Роли → флоу:** `user_vip` → user, `casher_polygon` → casher; manager (admin/dev берут его же). `/bot role [<роль>]` — вид (admin/dev, `bot_views`).
**Таблицы:** `bot_views`, `bot_tasks`, `bot_task_drafts`, `bot_boards`, `bot_inbox` и др. (`BOT_migrations/`).
**Чужое:** `AS_contract.py`, `CBC_contract.py`, `IF_contract.py`, `CK_contract.py`, `RM_contract.py`, `*_v_*`.
**Пишет:** личка бота; `botincome` — карточки обращений; logs `[Бот]`; Content — список в cbc.
**Роли групп:** `botincome`, `bothold`, `botsup` (full), `botlog` (presence) (D-RM-27).

**Подводные камни:** `.env` с `BOT_TOKEN` — секрет; медиа с кнопками — `reply_markup` (исправлено); код бота часто правит параллельная сессия — не трогать её незакоммиченное.
