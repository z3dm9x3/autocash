# Autocash

Обработчик сообщений Telegram для платёжных касс. Пул аккаунтов читает группы касс (DOP — депозиты, WW — выводы) и личные диалоги игроков: заявки на депозит и вывод, выданные реквизиты, кассиры, игроки (связи TGID—MelID), тикеты обращений. Ответы и действия в Telegram — только через очередь исходящих (Outbox) с антифлудом.

Конвейер: приём → SQLite-буфер → PostgreSQL → сортировка → модули → Outbox.

| Документ | Что |
|---|---|
| [`knowledge/CONTEXT.md`](knowledge/CONTEXT.md) | **карта разработки**: машина, эксплуатация, ядро, модули, таблицы, процессы, состояние, открытые задачи |
| [`AGENTS.md`](AGENTS.md) | правила работы, принципы, глоссарий (`CLAUDE.md` подключает его и CONTEXT) |
| [`knowledge/decisions.md`](knowledge/decisions.md) | решения с номерами D-… |
| [`knowledge/`](knowledge) | форматы сообщений касс: депозиты, выводы, кассиры, тикеты |
| [`knowledge/ops.md`](knowledge/ops.md) | эксплуатация (сервер и Windows-машина) |
| [`knowledge/TZ.md`](knowledge/TZ.md), [`knowledge/acceptance/`](knowledge/acceptance) | ТЗ и приёмка этапов |
| [`CHANGELOG.md`](CHANGELOG.md) | изменения |

## Что НЕ лежит в git

| Что | Где на старой машине | Как перенести |
|---|---|---|
| Ключ шифрования сессий | `Documents\AutoCash Secrets\session.key` | отдельно от сессий (менеджер паролей, флешка) |
| Зашифрованные сессии | `Documents\AutoCash Secrets\sessions\*.session.enc` | любым способом: без ключа не читаются |
| Рабочая конфигурация | `config/` (пример — `config.example/`) | создать заново из примера |
| Данные аккаунтов `account.env` (API ID / hash, телефон) | `AutoCash Secrets\accounts\<папка аккаунта>\account.env` | вместе с секретами; в проекте — только `accounts/<папка>/account.yaml` (часы работы), D-SEC-1 |

Одну сессию нельзя запускать в двух процессах или на двух машинах одновременно: перед запуском на новой машине остановите Autocash на старой.

## Запуск на новой машине

Нужны Python 3.12, PostgreSQL 16+ (для тестов — бинарники `initdb`/`pg_ctl`), git.

```bash
git clone <URL репозитория> autocash && cd autocash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt          # Windows: .venv\Scripts\pip ...
```

1. Скопируйте `session.key` и каталог `sessions/` из «AutoCash Secrets» в каталог вне репозитория
   (на сервере — `/etc/autocash/session.key` с правами `600` и `/var/lib/autocash/sessions`, см. `knowledge/ops.md`).
2. Конфигурация: `cp -r config.example config` и поправьте `config/autocash.yaml`:
   `pool.sessions_dir` — путь к каталогу сессий, при необходимости `web.enabled: true`.
   Пользователи, группы и роли — в PostgreSQL (модуль RM): первого Dev занесите `python -m autocash.modules.role_manager.RM_cli user <TGID> dev`, дальше — `/urole`.
3. База — отдельная, не общая с другими проектами: `createdb autocash` (схема создаётся миграциями при старте).
   На Windows-машине разработки — свой сервер на порту 5434: `deploy/windows/autocash-pg.ps1 start` (knowledge/ops.md).
4. Переменные окружения (не в git):
   ```bash
   export AUTOCASH_PG_DSN='postgresql://<user>:<password>@127.0.0.1:5432/autocash'
   export AUTOCASH_SESSION_KEY_FILE=/путь/к/session.key
   ```
5. Запуск: `python -m autocash.cli.run --config config --data data` (буфер SQLite — в `data/`; на сервере — systemd,
   `deploy/systemd/autocash.service`). `main.py` — старый прототип, не для работы.
6. Админка (по желанию): `python -m autocash.cli.webuser set <Telegram ID>`, затем http://127.0.0.1:8088.

Новый аккаунт — только `python -m autocash.cli.login --sessions <каталог сессий> --name <имя>` (или `--from-account <папка>`: API ID / hash и телефон из `account.env` в секретах). Сразу пишется зашифрованный `.session.enc`; открытых сессий и секретов в проекте нет (ТЗ-02, D-SEC-1).

## Модули

Каждый модуль — папка `autocash/modules/<имя>/` с префиксом в именах файлов и своим `<ПРЕФИКС>_readme.md` (AGENTS.md, правило 11).

| Модуль | Префикс | Что делает |
|---|---|---|
| `role_manager` | `RM` | пользователи, группы, роли и права: `/urole`, `/grole`, `/rm set|?|id`; протоколы первого и второго контакта |
| `players` | `players` | PlayerID — один человек за многими TGID и MelID: связи, склейка, `/player`, `/unlink`, `/relink` |
| `orders` | `orders` | депозиты, выводы, выданные реквизиты, кассы и кассиры; живой приём карточек групп dop/ww; `/dev` |
| `silent_seeker` | `SS` | тихий скан истории групп DOP/WW в orders: `/ss scan [full]`, `/ss stop`; память скана переживает перезапуск |
| `ticket_system` | `TS` | тикеты игроков: тип D/WW/Q (C-ticket), этапы кейса, поиск вывода по коду |
| `autosup` | `AS` | общение с игроком: ID, часы работы, ответ в нерабочее время, флоу WW-тикета; `/as on|off|?` |
| `quickkast` | `QK` | триггер оператора в личке → шаблон за < 0,5 с |
| `quickcast2` | `QK2` | шаблон по облачному черновику `ТРИГГЕР\` |
| `combinator` | `CB` | `/cb` — цепочка действий из аргументов |
| `combinator/CBC` | `CBC` | CB Content: пост канала в шаблоне текста → боту по расписанию с командой рассылки |
| `focus` | `FC` | теги аккаунтов пула → уведомление и табло обращений в группе focus, время реакции |
| `deposits`, `demo` | — | черновики ранних этапов, не используются |

Отправку в Telegram делает только Outbox ядра (`autocash/core/outbox/`, префикс `OBX`). Связи между модулями, таблицы и протоколы — `knowledge/CONTEXT.md`.

## Проверка

```bash
timeout 1800 python -m pytest -q          # тестовый PostgreSQL поднимается сам; путь к бинарникам — AUTOCASH_PG_BIN
ruff check autocash tests && mypy autocash
```

Один тест — не дольше 5 минут (pytest-timeout); долгие прогоны — в фоне. Три теста скорости
(p95 задержки, `/status` во время backfill, изоляция медленного модуля) на перегруженной машине не проходят —
проверять на целевом сервере.

## Состояние (2026-11-27)

Работает на живом Telegram с 2026-11-18 (один аккаунт пула). Включены RM, players, Autosup (с 2026-11-27 снова), orders (живой приём), SS (скан истории идёт), TS, QK, CB, CBC. Подробно и открытые задачи — `knowledge/CONTEXT.md`, §7.

Autocash независим от Cash Monitor Dev — это старая модель (AGENTS.md, D-INDEP-1). Единственный источник
данных — Telegram; историю групп касс в заявки заносит Silent Seeker (`/ss scan`).
