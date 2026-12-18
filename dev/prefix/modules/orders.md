# orders — заявки и кассы (`modules/orders/`, префикс = имя модуля; подмодуль ORS)

Депозиты, выводы, выданные реквизиты, кассы (CassaID) и кассиры. Форматы — `knowledge/deposits.md`, `withdrawals.md`.

**Приём:** живой (`orders_live.py`, группы dop/ww, шаблон `kassa_cards`: `orders.card`, `orders.requisite`) и скан SS — одной SQL `orders_take_card`; старая версия карточки не заменяет новую; пересланная копия — не карточка. Разбор в SQL: `orders_parse`. С 2026-11-26 `TG` = TGID, `ID` = MelID (D-ORDERS-12, понимает оба).
**Кассир** — автор сообщения, на которое бот ответил «Реквизиты успешно отправлены…» (D-ORDERS-10) → `rm_auto_role`.

**Таблицы (внутренние):** `orders_deposits`, `orders_deposit_messages`, `orders_withdrawals`, `orders_requisites`, `orders_kassas`, `orders_kassa_senders`, `orders_settle`, `orders_banks`, `orders_bank_aliases`, `orders_match_settings`, `orders_cassa*`, `orders_geo`.
**Контракт:** `orders_v_deposits`, `_deposit_messages`, `_withdrawals`, `_kassas`, `_requisites`, `_kassa_cashiers`, `_kassa_senders`, `_paid`, `_cassa`, `_cassa_sheet`; `orders_contract.py`: `cashiers`, `find_kassa`, `media_name`, `settle_cards`.

**Команды:** `/dev dep|ww mel|tg|player`, `/orders banklist` (logs), `/ors` = `/stat [касса] [период] [global]` (admin/dev, ORS, D-ORDERS-18), `/stat sup` (через `ck_v_cards`).

**Процессы:** сопоставление выводов раз в минуту, 💯 на оплаченный (`orders_paid.py`, D-ORDERS-16); журнал закрытых выводов в `wwlogs` (D-ORDERS-17/24); банки с алиасами (D-ORDERS-13); `appeal_flag` ставит только TS (D-ORDERS-19); кассы CassaID RC/AC (D-ORDERS-20); синк Google-таблицы касс, вкладка «Все кассы» (`orders_sheet.py`, D-ORDERS-21/25/26/27).

**Подводные камни:** в обычных группах номер сообщения у каждого аккаунта свой (ключ `(chat_id, msg_id)` → двойники, D-ORDERS-19); тексты скана не хранятся; Top Pay не сопоставляется; `orders_readme.md` большой — читать по разделу.
