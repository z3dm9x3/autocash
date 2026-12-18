# CORE — ядро (`autocash/core/`)

Gateway → Extractor → SQLite (WAL) → Uploader → PG `messages` → sorter → queue → модули → Outbox. `/status`, `/accounts` — без PG.

| Пакет | Что |
|---|---|
| `gateway` | события пула; хуки `express` (QK, CBC, IX, FC), `draft` (QK2), `callback` (бот), `reaction_path` (FC) |
| `extractor`, `buffer`, `uploader` | признаки; буфер; пачки в PG (D-UPL-2) |
| `sorter` | `msg_type`: `defaults.template_by_role` (dop/ww → `kassa_cards`), `defaults.senders` |
| `queue` | очереди в памяти; повтор 10 с → 60 с → 5 мин (D-QUEUE-1) |
| `pool` | аккаунты, лимитер, членство, `hours.py`, протокол `pool.account_added` |
| `protocols.py` | `emit(conn, protocol, subject, data)` |
| `commands` | `/trace /stuck /retry /cancel /queue /accounts /coverage /status /reload /metrics /backfill /obx` |
| `directory.py` | роли RM в памяти; `STAFF`, `MANAGERS` |
| `storage` | asyncpg: пулы ядро 6 / модули 10 (≤4) / отчёты 2 (D-DB-1); пакетный писатель; `storage/migrations/` |
| `errors.py`, `logcard.py` | журнал `errors` + отчёт 00:00 (D-ERR-1); карточки logs (D-LOG-1) |
| `telegram` | абстракция клиента; фейк — `tests/fake_telegram/server.py` |

**Outbox** (`OBX_readme.md`): `OutboundDraft` — `send/pin/delete/forward/edit/react/invite/read`, `chain`, `via_account`, `sender` user/bot/any (D-OBX-16), `not_before_s`, `dedup_key`, `markup`. Лимит 20 записей/мин на аккаунт, 1 в 2 с на чат; FloodWait — ×½…×⅛ на 15 мин (D-OBX-14). Непривязанная задача — наименее загруженному (D-OBX-17). Доставлено = `delivered_msg_id`; `random_id` до отправки. Экспресс-полоса `OBX_express.py`; bufferbox (D-OBX-10).

**API модуля** (`modules/api.py`): `Module` — `retry_safe`, `subscriptions`, `commands`, `commands_logs_chat`, `commands_any_chat`, `private_dialogs`, `config_model`, `migrations`, `periodic()`, `handle(event, ctx)`, `on_protocol()`. `Services`: `db`, `runtime()`, `notify`, `outbox`, `read_history`, `chats()`, `error()`.

**Политика групп** (`rm_roles.policy`): `full` — в конвейер; `presence` — не читается. «Модуль не видит сообщение» — сначала роль группы.
**Камни:** на пути входящего нет вызовов Telegram (А-8); `flood_sleep_threshold=0`; Outbox не проверяет, что сообщение ещё в чате.
