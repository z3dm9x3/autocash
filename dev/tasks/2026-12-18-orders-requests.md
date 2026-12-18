@dev/prefix/writer.md
@dev/prefix/code.md

# Task: orders-requests (2026-12-18)

## Goal
A user with role casher or higher answers (reply) any message of an order (deposit or withdrawal) in any group
with a phrase containing a request word (видео, выписка, чек, почта, разделение чека, реквизиты). orders
records a request on the order; a watchdog sends the player the request template: first via Autosup (DM of a
pool account), on failure via Informator (`/send_to_user`); in parallel via the bot. After a successful
send the request is «ожидание <тип>» and the order message gets 🕊️. Removing 🕊️ closes the request.
Decision: D-ORDERS-28.

## Files
- autocash/modules/orders/orders_requests.py (new: capture, watchdog, closing)
- autocash/modules/orders/orders_migrations/023_requests.sql (new)
- autocash/modules/orders/orders_module.py, orders config model (hook in capture, periodic, reaction)
- autocash/modules/autosup_1_0/AS_contract.py (+ AS side function to send a template in DM)
- autocash/modules/informator/IF_contract.py (+ function: one-off send to one player)
- autocash/bot/ (only a contract entry point to send a text to a user, if none exists)
- config: `modules.orders.config.requests` (aliases, templates)
- tests: orders_tests/orders_test_requests.py

## Steps
0. **Before you start:** the working tree has the finished, uncommitted result of the previous task
   (`dev/architect.md`, `dev/prefix/common.md`, `dev/prefix/writer.md`, `dev/task-template.md`; see the
   archived `REPORT.md` in `dev/tasks/2026-12-18-architect-only-writes-tasks.md`). Commit exactly these four
   files in branch `writer` as a separate commit «dev/: the Architect - closed list of actions», then `rm REPORT.md`.

1. **Types and words.** Types: `video`, `statement` (выписка), `receipt` (чек), `mail` (почта),
   `split_receipt` (разделение чека), `requisites` (реквизиты). Config `requests.aliases.<type>: [..]`
   (start: видео/видос/видеозапись; выписка; чек; почта; разделение чека/разделить чек; реквизиты).
   Normalize: lowercase, ё→е; whole-word match with re2; «разделение чека» must not also give `receipt`
   (longest match wins). Several types in one phrase → several requests.
2. **Capture** (live path, no Telegram calls): a message in any group that is a reply to a known message of a
   deposit (`orders_deposit_messages`) or withdrawal (twins D-ORDERS-19 included). Author role from
   `core/directory.py`: casher, casher_polygon, support, manager, admin, dev; anyone else → ignored silently
   (no logs). Insert into `orders_requests`: id, kind (dep/ww), order id, type, status, requested_at,
   requested_by (TGID), chat_id, msg_id (the replied message), seen_by (account), sent_via, sent_to (TGID),
   sent_at, closed_at. Partial unique index on (kind, order, type) for active statuses
   (`requested`, `sending`, `waiting`): a repeat of an active type changes nothing (`ON CONFLICT DO NOTHING`).
   A new request of the same type after `done`/`failed` is a new row.
3. **Targets.** First the TGID of the order's author (the order's TG). Then the other TGIDs of the same PlayerID
   (`players_v_links`, staff links excluded), in any stable order.
4. **Autosup leg** (watchdog = `periodic()` of orders, state in DB, survives restart). For each target TGID:
   accounts of the pool (kind user) that received a DM from this TGID in the last 24 h, ordered by the time of
   that TGID's last DM, newest first. For each: AS contract function sends the template (`via_account`,
   priority 6, dedup_key `orq:<id>:<account>`). Wait 5 min for `delivered_msg_id` (timer per request,
   `not_before`/timestamps in DB). Delivered → success. Not delivered → cancel that draft in the Outbox
   (it must never go out late = no double send), then the next account, then the next TGID.
5. **Bot leg**, at the start of sending, independent: if the TGID (author) ever wrote to the bot, send the
   same template from the bot. Its result does not count for success and does not block anything.
6. **Informator leg**: no AS account fits or all failed → via IF contract: template once into the group with
   role `info` and an answer `/send_to_user <TGID>` (author TGID), priority 6. Delivered in 5 min → success;
   else → `failed`. No IF mailing report.
7. **Success**: status `waiting`, `sent_via` (`as:<account>` / `info`), `sent_at`; put 🕊️ on the replied order
   message with the account `seen_by`, keeping all other reactions. Check CK 👌 (`CK_ok.py`, D-CK-18) does not
   take 🕊️ back (it must take only 👀 and 💔); if it would, exclude 🕊️ there.
   **Failed**: status `failed`, no 🕊️.
8. **Closing**: 🕊️ disappears from that message (reaction hook / `reactions` field, D-ORDERS-23) → status
   `done`, `closed_at`. Nothing else closes a request for now.
9. **Templates**: config `requests.templates.<type>`, for now `реквест <тип по-русски>` (e.g. «реквест видео»).
10. **Logs** (logcard, `[Orders]`): ⚠️ Реквест <тип> — order, `User(tg)` who asked, `Msg`;
    ✅ Реквест отправлен — channel (AS account / Informator), to `User(tg)`, bot yes/no;
    ❌ Реквест не отправлен — what was tried; ✅ Реквест закрыт — order, type.
11. `/dev dep|ww` shows the order's requests (type, status, times).
12. Contract view `orders_v_requests` (read for others) + `knowledge/contracts.md`.

## Do not touch
- Other modules' tables; existing migrations.
- Bot code not committed by a parallel session (`autocash/bot/`): add only what step 5 needs.
- Telegram: no real accounts; fake Telegram only.

## Module rules
- orders: own tables `orders_*`; others read `orders_v_*`; parse in SQL where orders does now.
- Order message ids are per account in ordinary groups (D-ORDERS-19): 🕊️ is put by `seen_by` on its own id.
- AS: DM sending belongs to AS (`AS_contract.py`), dialog lock D-AS-47 respected; AS readme is big — read by section.
- IF: `/send_to_user` mechanics as in `IF_module.py` (info group, answer to the text).
- Writes outside `handle` — only idempotent (`ON CONFLICT`); Outbox via `services.outbox`.

## Tests
- orders_tests/orders_test_requests.py: word matching (aliases, several types, «разделение чека»);
  role filter; repeat of active type = no-op; AS order by last DM; 5-min timeout → cancel + next account;
  fallback to Informator; bot leg independent; 🕊️ put on success, not on failure; 👌 keeps 🕊️;
  removing 🕊️ → done; restart in the middle keeps the state.

## Docs to update
- `orders_readme.md` (section «Реквесты»), AS/IF readme (new contract functions), `knowledge/decisions.md`
  (D-ORDERS-28), `knowledge/contracts.md`, CHANGELOG «Не выпущено», `dev/state.md`.

## Done when
- check.ps1 prints OK; the tests above pass; the full test run (background, ~10 min) is green.

## Deliver (only if ALL checks above are green; otherwise stop and write REPORT.md with the failures)
1. Commit in branch `writer` with explicit paths (code, migration, tests, config, docs; no `REPORT.md`,
   no `CLAUDE.md`, no secrets). Message: `orders: requests to players (D-ORDERS-28) ...`.
2. Live folder `C:\Users\user\remote-project\Autocash 1.1` (branch `dev`): if it has uncommitted changes of
   others — `git stash push -m orq-<time>` and restore after; then `git merge --ff-only writer`;
   `git push origin dev` (retry network errors up to 4 times). Never touch `tested`, `stable`, `main`.
3. Migration 023 is new: before the restart run `deploy\windows\autocash-backup.ps1 -Kind daily`.
4. Restart: stop both `python.exe` whose command line has `autocash.cli.run`, then start
   `deploy\windows\autocash-watch.ps1`. After ~2 min check `data\run.log` (start, migration 023 applied, no
   tracebacks) and the table `errors` (read only, `SET default_transaction_read_only = on`) for new rows.
5. No Telegram actions beyond the restart itself (no test requests in live groups).
6. REPORT.md: files, commit hashes, test results, restart result (log lines, errors), anything left open.

---
# REPORT
# REPORT — orders-requests (D-ORDERS-28), 2026-12-18

## Status
**Code: done. Delivery: blocked** (nothing committed, pushed, merged or restarted).

Why delivery is blocked:
1. Step 0 commit (`dev/: the Architect - closed list of actions`) was denied by the permission system of the
   session; the four `dev/` files stay uncommitted, the old REPORT.md was overwritten by this one.
2. `check.ps1` prints FAIL on «files outside the list Files» and «tests not found»: the bullets of `## Files` and
   `## Tests` in CLAUDE.md have text after the path (e.g. `AS_contract.py (+ AS side function…)`,
   `orders_tests/orders_test_requests.py: word matching …`), so no path matches. Not a code failure. CLAUDE.md was
   not edited.

## Checks (run directly)
- ruff on all changed .py — OK
- mypy autocash — OK (338 files)
- `orders_tests/orders_test_requests.py` (8 tests) + `tests/unit/test_module_contracts.py` — all pass
- orders, cashcard, informator suites + contracts — 94 passed
- full run `pytest -q` — exit 0, all passed (1 skipped). Note: started just before the last small edit
  (try/except around the requests tick in `periodic`); that edit was re-checked by ruff/mypy.

## Changed files
- new: `autocash/modules/orders/orders_requests.py`, `orders_migrations/023_requests.sql`,
  `orders_tests/orders_test_requests.py`
- `autocash/modules/orders/orders_module.py` — config `requests`, capture in `handle`/`wants`, watchdog in
  `periodic` (now every 10 s; sheet / new cassa / paid sweep still every 60 s), reaction hook, `/dev dep|ww` lines
- `autocash/modules/autosup_1_0/AS_contract.py` — `send_template` (under the dialog lock D-AS-47),
  `template_state`, `cancel_template`
- `autocash/modules/informator/IF_contract.py` — `send_to_user`, `cancel_send` (no mailing, no report)
- `autocash/modules/cashcard/CK_ok.py` — 👌 does not take back the 🕊 (step 7 requires it; not in Files)
- `config.example/autocash.yaml` — commented `requests` block (live `config/` not touched)
- docs: `orders_readme.md` («Реквесты»), `AS_readme.md`, `IF_readme.md`, `knowledge/decisions.md` (D-ORDERS-28),
  `knowledge/contracts.md`, `CHANGELOG.md`, `dev/state.md`
- bot code: not changed — the bot leg is a plain Outbox draft (`sender="bot"`, `via_account=<bot>`).

## Open points
- Premium accounts: 👌 skips «take back all» for `seen_by` on that message, so its 👀/💔 there (if any) stay.
- Basic groups: the replied message is looked up by (chat, msg) as the receiving account numbers it.
- AS dedup key for a non-author TGID is `orq:<id>:<account>:<tg>` (spec: `orq:<id>:<account>`) to avoid a collision.
- Informator «delivered» = the `/send_to_user` command delivered; the platform's «не найден» answer is not read.

## To deliver
Commit step 0 and the files above (or allow commits here and fix the Files/Tests bullets to plain paths), then the
Deliver steps: merge into `dev`, push, `autocash-backup.ps1 -Kind daily`, restart, check `run.log` and `errors`.
