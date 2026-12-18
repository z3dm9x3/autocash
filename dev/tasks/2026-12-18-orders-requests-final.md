@dev/prefix/writer.md
@dev/prefix/code.md

# Task: orders-requests-final (2026-12-18)

## Goal
A request on a deposit (`orders_requests.kind = 'dep'`) is successful — closed with status `done` — when its
deposit reaches a final status (success, rejected, cancelled) after the request was made. Customer 2026-12-18:
«реквест по депозитам считается успешным если заявка в финальном статусе». Decision: D-ORDERS-29.

## Files
- autocash/modules/orders/orders_requests.py
- autocash/modules/orders/orders_module.py
- autocash/modules/orders/orders_tests/orders_test_requests.py
- autocash/modules/orders/orders_readme.md
- knowledge/decisions.md
- CHANGELOG.md
- dev/state.md

## Steps
1. In the orders watchdog (`periodic`, the same loop as the requests now, state in DB): active deposit
   requests (`requested`, `sending`, `waiting`) whose deposit (`orders_deposits`, `deposit_id = order_id`) has
   `final_at IS NOT NULL AND final_at >= requested_at` → one idempotent
   `UPDATE … SET status = 'done', closed_at = now(), note = 'final:<deposit status>' WHERE id = $1 AND status IN (…)`.
   A deposit that was already final when the request was made does not close it (the cashier asked on purpose);
   such a request lives as now (🕊 removal).
2. A request in `sending` closed this way: cancel its pending Outbox draft (the same cancel as the 5-min
   timeout: AS `cancel_template` / IF `cancel_send` by `try_key`), so nothing goes out after the close.
3. The 🕊 on the order message stays (no Telegram action on this close).
4. Log card as for the 🕊 close: ✅ Реквест закрыт — order, type, field «причина: заявка в финале (<status>)»;
   dedup key `orq:<id>:done` (one card whichever way it closed).
5. Withdrawal requests (`kind = 'ww'`) — unchanged.
6. `/dev dep` shows the close reason (the `note`).

## Do not touch
- Other modules' code and tables; existing migrations (no new migration is needed: `note` exists).
- The capture, the sending legs, the 🕊 close.

## Module rules
- orders: own tables `orders_*`; others read `orders_v_*`.
- Writes outside `handle` — only idempotent; Outbox via `services.outbox`.
- Final status of a deposit = `orders_deposits.final_at` set (✅ / ❌ / the cancel), see `TS_search.Deposit.final_at`.

## Tests
- autocash/modules/orders/orders_tests/orders_test_requests.py

Cases: waiting request + deposit becomes success → done, note `final:success`, one log card, 🕊 kept;
rejected and cancelled → done; deposit final before the request → stays waiting; request in `sending` + deposit
final → done and its draft cancelled (never delivered later); withdrawal request + final withdrawal → unchanged;
a second watchdog pass changes nothing.

## Docs to update
- autocash/modules/orders/orders_readme.md (section «Реквесты»: closing)
- knowledge/decisions.md (D-ORDERS-29)
- CHANGELOG.md («Не выпущено»)
- dev/state.md

## Done when
- check.ps1 prints OK.
- The tests above pass.
- REPORT.md written (files, test results). Do not commit, merge or restart — the Architect does it.
