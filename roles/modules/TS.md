# TS — Ticket System (`modules/ticket_system/`)

С ТЗ-13 — **хранилище обращений и тикетов** (D-TS-17/18). Обращения ведут AS 1.0 и бот (botsup); TS в Telegram не пишет. Разделы readme про C-тикет и стадии 0.5 — история (0.5 удалён, D-AS-50, архив `ts_legacy_*`).

**Файлы:** `TS_store.py`, `TS_flags.py`, `TS_codes.py` (вывод по коду), `TS_ticket.py`, `TS_contract.py`, `TS_migrations/`, `TS_readme.md`.
**Таблицы (внутренние):** `ts_appeals` (категория, класс, тип кейса, статус open/operator/closed/merged, этап, стадия, предмет, `origin` pool/bot, `debug`), `ts_appeal_channels` (TGID + аккаунт/бот; `active`, `open`), `ts_appeal_messages`, `ts_journal`, `ts_tickets`, `ts_ticket_proofs`, `ts_ticket_deposits`, `ts_order_marks`, `ts_legacy_*` (только чтение).
**Контракт:** `ts_v_tickets`, `ts_v_appeals`, `ts_v_appeal_channels`, `ts_v_appeal_messages`; SQL `ts_open`, `ts_find_open`, `ts_take`, `ts_update`, `ts_merge`; `TS_contract.py`: `find_open`, `open`, `take`, `said`, `update`, `close`, `merge`, `mark`, `AUTO`, `MANUAL`, `deposit_key`, `withdrawal_key`, `find`, `Withdrawal`, `code_candidates`. Вызывают AS 1.0, Cashcard.

**Флаг обращения заявки** (D-TS-16): `ts_order_marks` → `appeal_flag` в orders: нет / `manual` (👀) / `auto` / `solved`.
**Тикет вывода** (D-TS-8): TicketID `DDMM-GHHMM-SW`, пост в группе `ts`; пруф — ответ с TicketID → протокол `ticket.proof`.
**Термины** (D-TS-10, `knowledge/cases.md`): обращение, кейс = категория + класс + тип кейса, тикет, этап 1–7, стадия.

**Недоделки:** D-TS-18 (attach, player_id по заявке, исходящие).
**Подводные камни:** одно открытое обращение на канал (игрок + аккаунт, D-TS-15); писать только функциями TS в транзакции вызывающего.
