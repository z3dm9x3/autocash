# Bot — Telegram-бот Autosup (префикс BOT, D-BOT-1, D-BOT-2, D-BOT-5)

Модуль `bot`. Бот — **аккаунт пула вида `bot`** (зашифрованный файл сессии, как у любого аккаунта). Его личные диалоги
идут через общий конвейер (Gateway → … → модуль, `private_dialogs`), нажатия кнопок — через хук `callback` Gateway,
всё, что он пишет, — через Outbox от имени бота (`via_account`), кнопки тоже (`OutboundDraft.markup`). Поведение
зависит от роли того, кто пишет.

## Файлы

| Файл | Что |
|---|---|
| `BOT_module.py` | модуль: сообщения боту, нажатия кнопок, ответы через Outbox |
| `BOT_router.py` | сообщение / нажатие → роль RM → `/bot` или флоу активной роли; заглушка роли без флоу |
| `BOT_menu.py` | главное меню и подменю (`action: menu`), строка «« Назад» / «Позвать оператора» |
| `botsup/` | **Botsup** (BS, D-BOT-5): «Вопрос по депозиту / выводу» ведёт движок AS 1.0 с кнопками бота — `botsup/BS_readme.md` |
| `BOT_card.py` | карточка обращения в формате AS1 (logcard), текст игрока последним полем; отправка и правка |
| `BOT_users.py` | роль из Role Manager, вид бота (`bot_views`); метка scamer и MelID игрока (RM, players) |
| `BOT_config.py` | конфиг (`modules.bot.config`): меню, тексты, `.env` |
| `BOT_login.py` | вход по токену и файл сессии бота для пула |
| `data/<роль>/` | логика роли: пакет с `async def handle(msg: BotMessage)`; есть `user` и `casher` (D-BOT-7); `support`, `manager`, `admin`, `dev` — пустые |
| `.env` | `BOT_TOKEN` — из Cash Support Bot (aiogram), нужен только `BOT_login`; секрет, не выводить |
| `BOT_migrations/` | `001_bot_users.sql` (удалена в 002), `002_bot_rm_roles.sql` (`bot_views`) |
| `BOT_tests/` | `BOT_test_roles.py` (роутер на PG), `BOT_test_pipeline.py` (бот в пуле на фейковом Telegram) |

## Подключение

```
python -m autocash.bot.BOT_login --sessions "<каталог sessions пула>"
```
Токен — из `.env`, API ID / HASH — `BOT_API_ID` / `BOT_API_HASH` там же или аккаунта пула (`api_account`, пусто —
первый). Файл `bot_<TGID> <username>.session.enc` в каталоге сессий добавляет бота в пул без перезапуска. С тем же
токеном не должен работать другой процесс. Бота нужно добавить в группу `botincome`; пул узнаёт, что бот в группе, по событию «добавлен» или по первому
сообщению в ней (D-1b-5) — до этого карточкам некуда идти (⚠️ в logs).

Живой тест без человека: `MSYS_NO_PATHCONV=1 python -m autocash.modules.autosup_1_0.AS_cli say 8052249908 <TGID бота> "/start"`
(бот должен быть в `drive_accounts` AS 1.0 и в `testers`). Кнопки под сообщением так не нажать — только человеком.

## Роли (D-BOT-3)

Бот работает на общей БД Autocash: пользователи и роли — **Role Manager** (`rm_users`), своего списка у бота нет.
Кого RM не знает — `user` (RM сам заносит каждого, кто написал в личку аккаунта пула, D-RM-11). Роли RM приводятся к
папкам `data/`: `user_vip` → `user`, `casher_polygon` → `casher`. Уровни: `user` < `casher` < `support` < `manager` <
`admin` = `dev`. Выдать роль — только `/urole` в Autocash.
`bot_views` — только «вид»: admin / dev командой `/bot role <роль>` смотрят флоу другой роли; права — по роли RM.
Роль без флоу: `/start` → «Вы - <роль>» (`start_stub`), другое → `role_stub`, нажатия — ничего.

## Флоу user (D-BOT-2)

- Нет открытого обращения: на любое сообщение — `texts.menu` с кнопками под сообщением (`menu`). Видимость кнопки —
  `when`: пока одно правило `scamer` (метка у TGID или у любого TGID его игрока, D-RM-21). «Почему меня
  заблокировали?» — только scamer.
- `action: menu` — подменю (`items`) с последней строкой «« Назад» (меню выше) / «Позвать оператора»: «Вопрос по
  депозиту» → «Как пополнить», «Депозит не поступил»; «Вопрос по выводу» → «Как вывести», «Вывод не поступил».
- `action: flow` — botsup (D-BOT-5, `botsup/BS_readme.md`): обращение ведёт движок AS 1.0 с кнопками бота.
- Кнопка с `action: none` — ничего. `action: appeal` («Позвать оператора» — категория OTHER,
  «Почему меня заблокировали?» — BLOCK / BLOCK-GEN):
  - обращение AS 1.0 через `AS_api.open_bot`: `origin = bot`, аккаунт — бот, статус `operator`, стадия HANDOVER;
    одно открытое на игрока в боте (повтор — `appeal_exists`);
  - игроку `appeal_open` («Опишите ваш вопрос»; вне `botsup.operator_hours` + `off_hours`) с нижним меню «Закрыть обращение»;
  - «Позвать оператора» при открытом обращении botsup — оно само уходит оператору;
  - карточка (`BOT_card.py`, D-BOT-4) во все группы роли `card_role` (botincome), где есть бот; групп нет — ⚠️ в
    logs. Формат карточек AS1: `[Бот] ❗ Обращение #N — открыто`, строки игрок · бот / категория / тип кейса / стадия /
    кнопка / MelID / scamer / открыто, последняя — `текст` (все сообщения игрока в обращении).
- Обращение botsup (статус `open`): сообщения игрока читает движок AS1.
- Обращение у оператора: сообщения игрока — в `as1_messages`, меню не приходит, карточка правится (строка `текст`).
  «Закрыть обращение» → закрыто (`player`), `appeal_closed` с удалением нижнего меню, карточка — `— закрыто`.

## Флоу casher (D-BOT-7)

- Роль RM `casher` или `casher_polygon` (читается на каждое сообщение, в т. ч. `/start`) → `data/casher/`.
- Пока только вход: на любое сообщение — `casher_start` («Вы — кассир.»), кассиру Полигона — `casher_polygon_start`
  («Вы — кассир Полигона.»); нажатия — ничего. admin / dev с `/bot role casher` видят обычного кассира.
- Исходная роль RM — `BotUser.rm_role`. Меню кассира — следующий шаг.

## Команды (личка бота, только admin и dev по роли RM)

| Команда | Что |
|---|---|
| `/bot role` | роль RM, вид и список ролей |
| `/bot role <роль>` | смотреть бота как эта роль (своя роль — вернуться) |

Остальным на `/bot …` — текст `no_rights`.

## Что пишет и куда

- Личка бота: меню, ответы флоу и команд (Outbox, `kind client_reply`, правила `bot.*`); botsup — тексты стадий AS1
  (`bs.*`). Медиа сообщения (PDF чека) бот берёт из `messages`.
- Группы `botincome`: карточки обращений и их правка (`bot.card`, `bot.card.edit`; ключ `bot:card:<id>:<чат>`).
- `logs` (`[Бот]`): ⚠️ нет группы botincome; 🧱 ошибка нажатия.

## Конфиг

```yaml
modules:
  bot:
    config:
      env_file: autocash/bot/.env
      api_account: ""
      bot_account: null        # какой бот пула; null - любой
      card_role: botincome
      testers: [8052249908]   # аккаунты пула, которым бот отвечает как игрокам (тест: AS_cli say <Alex> <бот> ...)
      menu: [{code, title, action: none|appeal|menu|flow, items, stage, category, case_type, when: {scamer: true}}]
      operator_code: operator
      botsup: {operator_hours, bare, buttons}   # botsup/BS_readme.md
      texts: {...}
outbox.antiflood.bot          # лимиты бота: 300/мин, 1 с на чат, 20/мин в группу
```

## Зависимости

Ядро: `Module.stop()`, `Module.callback_path` / `callback()` (событие `callback`), `OutboundDraft.markup`
(миграция ядра `023_outbox_markup.sql`), `Services.outbox`, `chats`, `accounts`, `logcard`. AS 1.0: `AS_api`,
`as1_appeals.origin` (`AS1/010_as1_bot.sql`); botsup — движок AS1 (`AS_api.CHANNELS`, `bound()`, `Engine.press`). RM: `rm_users` (username, scamer); players: `players_nodes`. Away
пропускает аккаунты-боты.
