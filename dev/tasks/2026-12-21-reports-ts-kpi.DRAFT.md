@dev/prefix/writer.md
@dev/prefix/code.md

# Task: reports-ts-kpi (2026-12-21)

## Goal
Customer, 2026-12-21:
1. The Cashcard report in the group `ts` («TS SUP») also shows how many appeals (sup cards, 👀) were closed and how
   long each took **from the creation of the order** to the close, by buckets with emojis like Focus. It is sent
   daily at **22:45 MSK** (instead of 24:00) and by the command `/ck report` (exists).
2. A new daily report at **22:45 MSK** into the group(s) with a new group role **`kpi`**: appeals of the day by pool
   account, messages, dynamics by 2-hour slots, operator messages, tickets 👀 set / solved / unsolved today / open now.

## Files
- autocash/modules/cashcard/CK_module.py
- autocash/modules/cashcard/CK_text.py
- autocash/modules/cashcard/CK_tests/CK_test_text.py
- autocash/modules/cashcard/CK_tests/CK_test_cashcard.py
- autocash/modules/cashcard/CK_migrations/
- autocash/modules/autosup_1_0/EW/
- autocash/modules/role_manager/RM_module.py
- autocash/modules/role_manager/RM_tests/RM_test_grole.py
- autocash/modules/role_manager/RM_migrations/
- autocash/modules/orders/orders_migrations/
- autocash/modules/orders/orders_contract.py
- config.example/autocash.yaml
- autocash/modules/cashcard/CK_readme.md
- autocash/modules/role_manager/RM_readme.md
- CHANGELOG.md
- knowledge/decisions.md
- knowledge/contracts.md
- knowledge/open_questions.md
- dev/state.md

## Steps
Definitions used by both reports (put them in one place, `EW/EW_kpi.py`, and let CK use its own copy of the bucket
logic in `CK_text.py` - modules do not import each other):
- **Ticket** = a card of `ck_cards` with `role = 'sup'` (not failcheck). **Set** = `created_at`. **Closed** = the
  earliest of `closed_at` («+») and `removed_at` (👀 taken off, 👌); open = both NULL.
- **Order created** = the earliest stored message of the order (deposit: by Deposit ID; withdrawal: the card / its
  main twin), the same notion as D-ORDERS-29 «впервые увидена». Read it only through an orders view; if no view gives
  it, the owner (orders) adds `orders_v_first_seen` (new migration in `orders_migrations/`, `knowledge/contracts.md`).
  No order found for a card - fall back to the card `created_at` and count it (say so in the readme).
- **Buckets** (config, P-2; defaults - OPEN, the customer will confirm): `⚡ < 15 мин`, `🟢 < 1 ч`, `🟡 < 3 ч`,
  `🟠 < 6 ч`, `🔴 < 12 ч`, `💀 24+ ч` and the 12–24 h gap → `🔴` too until the customer answers
  (`# OPEN-QUESTION: buckets of the ts report, customer 2026-12-21`). Config: list of `{below_s, emoji, label}`.
- Day = MSK day; «today» windows end at the moment of the report.

1. **CK report in `ts`** (`CK_text.report`, `CK_module`):
   - `report_at` config, default `"22:45"` (was `work_to` 24:00); one report per day as now (`ck_reports`); the day
     is today 00:00 → now. `/ck report` unchanged (today, now).
   - Keep the current lines. Add after «Нерешено»:
     ```
     Закрыто: 12
     ⚡ до 15 мин: 3
     🟢 до 1 ч: 4
     🟡 до 3 ч: 2
     🟠 до 6 ч: 1
     🔴 до 12 ч: 0
     💀 24+ ч: 2
     ```
     «Закрыто» - tickets closed today (any creation day); each by its time order-created → closed. A zero line is
     shown (fixed format). The existing «Решено» («+» today) stays as is.
2. **New group role `kpi`** in Role Manager (like `focus`: known, not read; `/grole <ID> kpi`). Update the roles list
   and the test `RM_test_grole.py`.
3. **KPI report** (module `endwork`, new file `EW/EW_kpi.py`; switch `/kpi on|off` in the registry, **default off**
   - a new large feature; `/kpi` - state; `/kpi report` - the report now into the `kpi` groups; rights manager,
   admin, dev, as `/endwork`). Daily at `kpi_at` = `"22:45"` MSK into every group with role `kpi`, by a pool account
   in that group (Outbox, `kind="notify"`, `dedup_key` = `ew:kpi:<date>:<chat>`). No `kpi` group - nothing (no logs
   card). Text (counts of today 00:00 → now MSK):
   ```
   KPI 21.12.2026
   Обращений: 169
   На Alex Support: 115 · сообщений 640
   На Dmitry: 54 · сообщений 210
   Утром: 65
   10–12: 35
   12–14: 20
   14–16: 18
   16–18: 12
   18–20: 9
   20–22: 7
   22–22:45: 3
   Сообщений оператора: 412
   Тикетов: 14
   Решено тикетов: 11
   Не решено за сегодня: 3
   Актуальных тикетов: 11
   ```
   - «Обращений», «На <аккаунт>» - `count_day` of EW as is (appeal = private chat of a player answered today).
     «сообщений» next to an account - messages of players to that account today (`messages`, `chat_id > 0`,
     `sender_id = chat_id`, `event = 'new'`, players only - same `not_players` filter as `count_day`).
   - Dynamics: each appeal of the day is put in the slot of the **first message of the player** that day.
     «Утром» - first message before 10:00 (the night and the morning, as the customer reads it at 9:55); then
     2-hour slots from 10:00, the last slot cut at the report time (`22–22:45`). Slots are config (`kpi_slots_from`
     `"10:00"`, `kpi_slot_h` 2). The slot lines sum to «Обращений».
   - «Сообщений оператора» - `origin = 'human'`, `sender_id = account_id`, `event = 'new'`, private chats with
     players, today.
   - «Тикетов» - tickets set today; «Решено тикетов» - tickets closed today; «Не решено за сегодня» - set today and
     still open; «Актуальных тикетов» - all open now, any day (the same number as the board «Висящие тикеты» of the
     common sup).
   - Tickets are read through `ck_v_cards` (CK view, already a contract). Nothing else of CK.
4. The 16:45 / 22:45 `/endwork` reports in `logs` stay unchanged.

## Do not touch
- Other modules' tables; existing migrations (new = new file).
- Focus (FC), its marks and thresholds: only the emojis are reused, in CK and EW's own text.
- The kassa site (a Support-tab view of KPI is a later task).

## Module rules
- CK: tables `ck_cards`, `ck_reports`; report sending `CK_module` (periodic), texts `CK_text.py`; the ts group is the
  first group with role `ts` (there are two now; unchanged).
- EW: `count_day(pool, start, end, schedule)` and `report_text` are shared with the site (Support tab) - keep their
  signatures; add, do not change.
- Times in the DB are UTC; slot bounds and the day are MSK.

## Tests
- autocash/modules/cashcard/CK_tests/CK_test_text.py
- autocash/modules/cashcard/CK_tests/CK_test_cashcard.py
- autocash/modules/autosup_1_0/EW/EW_tests
- autocash/modules/role_manager/RM_tests/RM_test_grole.py

## Docs to update
(The Developer updates these in this task; the Architect only checks them.)
- autocash/modules/cashcard/CK_readme.md (Отчёт: 22:45, «Закрыто» and buckets)
- autocash/modules/autosup_1_0/EW/EW_readme.md (KPI report, `/kpi`)
- autocash/modules/role_manager/RM_readme.md (role `kpi`)
- CHANGELOG.md («Не выпущено»), knowledge/decisions.md (D-CK-…, D-EW-…, next free numbers; the definitions above),
  knowledge/contracts.md (if an orders view is added), knowledge/open_questions.md (buckets)
- dev/state.md

## Done when
- check.ps1 prints OK.
- Tests: CK report text with «Закрыто» and every bucket (incl. 24+ and the card without an order); the report goes
  at 22:45 once a day; RM accepts `/grole <ID> kpi`; KPI text on a seeded day (two accounts, appeals in «Утром» and
  in two slots, operator messages, tickets set/closed/open today and an old open one); `/kpi` off by default - no
  report; `/kpi on` - the report goes into the `kpi` group at 22:45 once.
