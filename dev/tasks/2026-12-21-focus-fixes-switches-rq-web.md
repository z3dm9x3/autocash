@dev/prefix/writer.md
@dev/prefix/code.md

# Task: focus-fixes + switches-rq-web (2026-12-21)

Two parts in one task. **Part A** - six fixes of Focus (sections below up to «Part B»). **Part B** - the switch
registry, `/rq on|off` and the site tab (the task of 2026-12-19, brought back; its step «cherry-pick stable» is
already done - `dev` contains `stable`). Do Part A first, then Part B. One REPORT.md for both.

# Part A - focus-fixes

## Goal
Six fixes of the module Focus (FC) asked by the customer on 2026-12-21:
1. Tags are requests only in groups with the role dop, ww, polygon or sup.
2. Only a tag written by a human counts: not by a bot, not by an account of the pool / Autocash.
3. A request not answered by the end of its shift is closed as missed 💀; it is not in the median (KPI) and the
   board has a separate line «Пропущено: N».
4. A reply to the tagged message answers the request exactly as a reaction does.
5. (Autosup 1.0) The line «игроку … нужна помощь в обращении #N …» no longer goes to the group focus; the operator
   handover is shown only in `logs` (the ❗ card «требуется помощь оператора» is already there).
6. A tagged message deleted for everyone closes its request with ✅; not in the median (KPI).

## Files
- autocash/modules/focus/FC_module.py
- autocash/modules/focus/FC_text.py
- autocash/modules/focus/FC_tests/FC_test_focus.py
- autocash/modules/focus/FC_tests/FC_test_text.py
- autocash/modules/api.py (a new hook `delete_path` / `Module.deleted`)
- autocash/core/gateway/gateway.py (`delete_hooks`)
- autocash/core/app.py (register the hook)
- autocash/modules/autosup_1_0/AS_module.py
- autocash/modules/autosup_1_0/AS_engine.py
- autocash/modules/autosup_1_0/AS_tests/AS_test_how2dop.py
- tests/ fake Telegram — only if it cannot yet emit a "delete" event to the Gateway

## Steps
1. **Groups (item 1).** `FCConfig.groups: list[str] = ["dop", "ww", "polygon", "sup"]`. In `express()` a message is a
   tag only if `rt.group_role(chat) in cfg.groups` (the checks of logs/debug/focus/muted stay). The same filter in the
   reply path (step 4). Requests already stored stay as they are.
2. **Humans only (item 2).** In `express()` no request when the sender is: any account of the pool (not only the
   members of this chat: `self.svc.accounts()` and `self.svc.usernames()` keys, plus the chat members as now), a bot
   (`event.sender_bot` OR `event.sender_id in rt.directory.bots` - the flag is missing in "min" updates),
   `defaults.senders`, anonymous (`event.anonymous` or no sender), `origin == "system"`, forwarded. Put the test in one
   helper `_human(event, rt) -> bool` used by the tag path and the reply path.
3. **Missed (item 3).** New mark `MISSED = "missed"` in FC_text: emoji 💀, in `NOT_IN_MEDIAN`. New closed_kind
   `missed`, `wait_s` NULL. When: in the periodic work (inside `_tick` under the lock), every open request whose shift
   is over is closed: `closed_at = now()`, `closed_kind = 'missed'`, `mark = 'missed'`. «Shift is over» = now is past
   the end of the counted window (`counted`, 23:55 MSK by default) of the day `shift_date` - reactions up to 23:55 are
   still counted, so they must still be able to answer. Journal event `missed`. The notice is deleted as for any
   closed request (already done by `_notices`). Board line of a missed request: `N. <group> HH:MM — 💀` (no minutes).
   Board footer: after the median line, a line `Пропущено: N` - always shown, `Пропущено: 0` when none (one fixed
   format, easy to read). Open requests of past shifts that exist now are closed as missed at the first pass after
   the restart - expected.
4. **Reply (item 4).** In `express()`: if `event.reply_to` is set, the message is from a human (step 2) in a group of
   `cfg.groups`, and the sender is not the author of the request, look up the open request by the replied message
   (same lookup as `_answer`: `chat_id` + `msg_ids ->> key`, key "0" for supergroups, the account id for basic groups)
   and close it exactly like a reaction: same counted time, same mark, `closed_kind = 'reply'`, `answered_by` = the
   account that saw it. Refactor `_answer(ev, received, polled, kind="reaction")` so both use one code path. A reply
   that itself tags someone is both: it answers the old request and may open a new one.
5. **Deleted (item 6).** Core: a new hook like `reaction_path`: `Module.delete_path: ClassVar[bool] = False`,
   `Module.deleted(event: RawEvent, received: float) -> None` (sync, must not block); `Gateway.delete_hooks` called for
   every `ev.kind == "delete"` **before** the policy check (FC needs deletions of any group), each in try/except like
   the reaction hooks; registered in `App.add_module`. The storing of the delete record by the Gateway is unchanged.
   FC: `delete_path = True`; `deleted()` spawns a task that closes the open request of that message:
   supergroup - `chat_id` + key "0"; basic group (Telegram gives no chat id: `chat_id is None`) - any request whose
   `msg_ids ->> <account_id>` equals the msg_id. Close: `closed_at = now()`, `closed_kind = 'deleted'`,
   `mark = 'deleted'`, `wait_s` NULL. New mark `DELETED = "deleted"`: emoji ✅, in `NOT_IN_MEDIAN`, board line
   `N. <group> HH:MM — ✅`. Only open requests (an answered request stays answered). Journal event `deleted`.
   Fallback in `_poll` (D-FC-9): for a supergroup, when `read()` succeeded, a requested id that is not among the
   returned events is a deleted message → close it the same way. Check first what `client.get_messages` returns for a
   missing id (Telethon gives `None`/`MessageEmpty`) and make sure an absent message is told apart from a failed read;
   if that cannot be told reliably, skip the fallback and say so in REPORT.md.
6. **Autosup 1.0 (item 5).** `kpi_roles` default → `[]` (comment: customer 2026-12-21 - the line is not sent to focus,
   the handover is in `logs`). Keep `kpi()` working for a configured role (no dead code removal needed beyond that).
   Make sure the ❗ card «требуется помощь оператора» in `logs` carries the player (`User`), the appeal number and the
   case type - it does now (`notify`), add a test assertion if none. Update AS_test_how2dop.py: the tests that wait for
   the line in the group focus set `kpi_roles: ["focus"]` explicitly in their config, plus one test that by default
   nothing goes to the focus group.

## Do not touch
- Other modules' code and tables; existing migrations (new migration = new file only - none is expected: `closed_kind`
  and `mark` are free text).
- The Outbox; how the Gateway stores delete records; the reaction hook.
- Cashcard files (`autocash/modules/cashcard/`) - someone else's uncommitted work lives in the live folder.

## Module rules
- FC: express hook of the Gateway (every live group message before the buffer); reaction hook `reaction_path`
  (D-FC-2); open requests re-read every 2 min (D-FC-9). The group focus has the policy `presence` (not read).
- One request per message: unique `ukey` (`chat:msg` in supergroups, `chat:sender:date` in basic groups);
  `msg_ids` maps account → msg id ("0" for a shared id). Every close updates the row only `WHERE closed_at IS NULL`.
- Board text is rebuilt from the DB every time; a change in the requests is picked up by `_tick()` → `_boards()`.
- Marks: ⚡🟢🟡🟠🔴💀 by counted minutes, 🔵 outside counted time, 🤖 `/fc close`. 🔵 🤖 and the new missed 💀 and
  deleted ✅ are not in the median. `/fc close N` on a missed or deleted request still makes it 🤖.
- FC never writes to Telegram itself: Outbox tasks only.
- AS 1.0: the KPI line is `AS_engine.Engine.kpi()`; the logs card is `Engine.notify()` (logcard, D-LOG-1).

## Tests
- autocash/modules/focus/FC_tests/FC_test_text.py: missed and deleted marks out of the median; board lines `— 💀`,
  `— ✅`; footer `Пропущено: N`.
- autocash/modules/focus/FC_tests/FC_test_focus.py:
  - a tag in a group with the role `other` (or no role) - no request; in dop / ww / polygon / sup - a request;
  - a tag by a bot (in `directory.bots`, `sender_bot` false) and by a pool account that is not a member of the chat -
    no request;
  - a reply by a human to the tagged message closes it (mark by counted time, closed_kind `reply`); a reply by the
    author or by a bot does not;
  - a "delete" event of the tagged message closes it ✅, not in the median; a delete of an answered one changes nothing;
  - an open request after the end of the counted window of its shift becomes missed 💀, the board shows
    `Пропущено: 1`, the notice is deleted.
- autocash/modules/autosup_1_0/AS_tests/AS_test_how2dop.py (updated as in step 6).
- Any core test of the Gateway hooks next to the reaction hook tests, if there are such.

## Docs to update
(The Developer updates these in this task; the Architect only checks them.)
- autocash/modules/focus/FC_readme.md - groups, humans only, reply, deleted ✅, missed 💀 and «Пропущено», the hook
  `delete_path` in «Зависимости», config `groups`
- autocash/modules/autosup_1_0/AS_readme.md - the KPI line no longer goes to focus by default
- dev/prefix/modules/FC.md - one-line update (groups, reply, deleted, missed); drop the AS 1.0 pitfall line
- CHANGELOG.md («Не выпущено»), knowledge/decisions.md - a new D-FC-10 (all six items, the 23:55 choice for «end of
  shift», the author's own reply not counting), knowledge/contracts.md - if affected
- dev/state.md

## Done when (Part A)
- The tests above pass; the full FC and AS 1.0 test folders pass.

# Part B - switches-rq-web

## Goal
1. Requests (D-ORDERS-28) get a switch `/rq on|off`, **off by default**, and work only for orders that appeared
   after the switch was turned on; a request is taken only from a human with role casher or higher.
2. A common switch registry: every global `/<name> on|off` of Autocash is a row the kassa site can show and flip.
3. The kassa site gets a tab «Переключатели» (the switches) and an orders counter.
4. A new rule in the docs: a new large feature ships off, with `/<name> on|off`.
Decisions: D-ORDERS-29 (rq), D-CORE-… (switch registry, next free number), D-WEB-3 (tab, counter).

## Files
- autocash/core/
- autocash/modules/orders/
- autocash/modules/web_site/
- autocash/web/kassa_site/
- autocash/modules/autosup_1_0/AS_module.py
- autocash/modules/quickkast/QK_module.py
- autocash/modules/quickcast2/QK2_module.py
- autocash/modules/combinator/CBC/CBC_module.py (only if it has a global on|off)
- config.example/autocash.yaml
- dev/prefix/common.md
- dev/prefix/code.md

## Steps
1. **`/rq on|off`, `/rq`** (orders; admin and dev; logs group, `command` groups, readable groups — as `/web`).
   State in the registry (step 4), default **off**. Off: no capture, the watchdog sends nothing (rows stay).
   `on` / `off` — a logcard `[Orders]` ✅/⚠️ with who switched. `/rq` — state and since when.
2. **Only new orders.** A request is taken only if the order (deposit or withdrawal) was first seen
   (its earliest stored message) at or after the moment `/rq` was last turned on. Older orders — silently nothing.
   New migration `orders_migrations/024_*.sql` (023 is the last now): the rows of `orders_requests` in `waiting`
   from the first rollout → status `done`, `closed_at = now()` (no reactions touched).
3. **Who.** Capture already checks the role (casher, casher_polygon, support, manager, admin, dev). Add: the sender
   must not be a bot — RM mark `is_bot`, accounts of the pool, the platform bot 7185799444 — for every type,
   «реквизиты» included (the bot's «Реквизиты успешно отправлены…» must never be a request). Test it.
4. **Switch registry** (core). PG table `switches(name PK, on bool, changed_at, changed_by, title)` + a small API
   (`register(name, title, default)`, `is_on(name)`, `set(name, on, who)`), cached in memory, re-read every ≤10 s so a
   change made outside Autocash (the site) applies without restart; on a change from outside — the same logcard as
   the command, `who` = `site:<login>`. Move every **global** `on|off` switch to it, keeping its command and
   default: `/rq`, `/as`, `/qk`, `/qk2`, `/web` (and any other global one you find — list them in REPORT).
   Per-group / per-account switches stay as they are: `/ck` per group, `/asd …`, and **`/fc off|on`** (it is per
   group, `fc_mute`; Focus has no global switch - do not add one).
   Existing state is migrated, not reset (a switch that is on now stays on).
5. **Site tab «Переключатели»** (`kassa_site`, behind the existing login): list of the registry — title, command,
   on/off, since when, by whom; a toggle per row that writes via the registry API (`who` = `site:<login>`).
   `/web` is shown but cannot be turned off from the site (it would cut the site itself). Sort by title.
6. **Site counter of orders**: deposits and withdrawals of the current MSK day (count; deposits also split by
   final status success / rejected / in work), live as the other site data; from `orders_v_*` only.
7. **Docs rule** — add to `dev/prefix/common.md` (section «Решения и документы») and to `dev/prefix/code.md`
   (section «Модуль»), verbatim:
   «Новая крупная функция (новая разработка, новый способ, метод или флоу — не доработка и не исправление) по
   умолчанию выключена и имеет команду `/<имя> on|off` в реестре переключателей.»

## Do not touch
- Existing migrations; other modules' tables.
- The live folder (`Autocash 1.1`) and git; Telegram (fake only in tests).
- Cashcard files.

## Module rules
- orders: own tables `orders_*`, others read `orders_v_*`; requests code — `orders_requests.py`, readme «Реквесты».
- Site: separate process, reads PG directly (see its README); writes only through the registry table.
- Rights of switch commands — as they are now per command; the site — anyone with the site login (admin level).

## Tests
- autocash/modules/orders/orders_tests/orders_test_requests.py
- autocash/modules/web_site/WEB_tests/WEB_test_web.py
- autocash/web/kassa_site/test_kassa_site.py
- the tests of AS 1.0 / QK / QK2 switches that move to the registry
- a core test of the registry (default, set, re-read of an outside change)

## Docs to update
- `orders_readme.md` (Реквесты: switch, only new orders, who), `WEB_readme.md`, `kassa_site/README.md`, readme of
  every module whose switch moved, core readme of the registry, `knowledge/decisions.md`, `knowledge/contracts.md`
  (registry API), CHANGELOG «Не выпущено», `dev/state.md`.

# Done when (whole task)
- check.ps1 prints OK.
- Parts A and B tests pass.
- REPORT.md: status of each part, changed files, the list of moved switches, check.ps1 output, anything left open.
- No commits, no push: the Architect commits, merges into `dev` and restarts.
