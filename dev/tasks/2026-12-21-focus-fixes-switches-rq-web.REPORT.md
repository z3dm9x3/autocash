# REPORT — focus-fixes + switches-rq-web (2026-12-21)

## Status
- **Part A (focus-fixes): done.** All six items are in place. Tests pass, including the full FC and AS 1.0 folders.
- **Part B (switches-rq-web): done.** The registry, `/rq on|off`, the site tab and counter, and the docs rule are in place. Tests pass.
- **check.ps1: does not print OK.** The three FAILs are all outside my code; details below.

## Part A — what was done
1. `FCConfig.groups = ["dop","ww","polygon","sup"]`: a tag or a reply counts only in a group with one of these roles.
2. `FC_module._human(event, origin, rt)`, used by both the tag path and the reply path. It rejects:
   - `origin == "system"`, forwarded, anonymous, or no sender;
   - any pool account (`svc.accounts()`, `svc.usernames()`, chat members);
   - `sender_bot` or `directory.bots`, and `defaults.senders`.
3. Missed 💀 (`FC_text.MISSED`):
   - In `_tick` under the lock (`_missed()`), every open request with `shift_date <= last_over(now)` becomes `missed`. `last_over(now)` is the last day whose counted window (23:55 MSK) is over.
   - `wait_s` stays NULL, the journal records `missed`, and the notice is deleted as for any closed request.
   - Board line: `N. <group> HH:MM — 💀`. The footer always has `Пропущено: N`.
4. A reply now goes through the same `_answer(ev, received, polled, kind)` as a reaction, with `closed_kind='reply'`:
   - the author's own reply does not count;
   - a reply that tags someone answers the old request and can open a new one.
5. AS 1.0: `kpi_roles` default is now `[]`. The tests that expect the line in focus set `kpi_roles: ["focus"]`. There is a new test that nothing goes to focus by default, and the ❗ logs card is asserted (player, appeal number, case type).
6. Deleted ✅ (`FC_text.DELETED`):
   - Core hook: `Module.delete_path` / `Module.deleted`, plus `Gateway.delete_hooks`. They are called for every `delete` event before scope and policy, each in try/except, and registered in `App.add_module`.
   - FC closes only an open request:
     - supergroup: by `chat_id` + key "0";
     - basic group: by `msg_ids ->> <account>`.
   - It sets `closed_kind`/`mark` to `deleted`, keeps `wait_s` NULL, and the journal records `deleted`.
   - `_poll` fallback (supergroup), for an account in `seen_by` whose `read()` succeeded:
     - Telethon `get_messages(ids=[…])` returns `None` / `MessageEmpty` for a missing id, and the client leaves those out of the returned events;
     - a failed read raises and is skipped (`continue`), so it is never taken for a deletion.

   Missed and deleted are both out of the median. `/fc close N` on them still makes 🤖.

## Part B — what was done
- **Switch registry** (D-CORE-1):
  - `autocash/core/switches.py`, table `switches` (core migration `033_switches.sql`), `Services.switches`.
  - API: `register`, `is_on`, `since`, `get`, `all`, `set`, `listen`, `refresh`, plus `write()` for the site.
  - Cached in memory. The core re-reads it every 5 s (a change applies in ≤ 10 s). A change from outside sends the same logcard, with `who = site:<login>`.
- **Moved switches** (command and default kept, existing state migrated through `initial`):

  | Switch | Default | Taken over from |
  |---|---|---|
  | `/rq` (new) | off | — |
  | `/qk` | on | `qk_settings.enabled` |
  | `/qk2` | on | `qk2_settings.enabled` |
  | `/web` | off | the file `web.on` exists (`site=false`: shown on the site, cannot be switched from it) |

  - `/as on|off` does not exist anymore: Autosup 0.5 was removed (D-AS-50), and AS 1.0 has no global switch.
  - CBC has no global on|off.
  - Per-group switches stay as they are: `/ck`, `/fc off|on`, `/asd`.
- **`/rq on|off`, `/rq`** (D-ORDERS-29):
  - Admin and dev; works in logs, `command` groups and readable groups. Off by default. On/off sends an `[Orders]` card ✅/⚠️ with who switched it.
  - When off: no capture and the watchdog sends nothing.
  - A request is taken only for an order first seen (earliest message: for a deposit any of its messages, for a withdrawal the card or its main twin) at or after the last `/rq on`.
  - It is never taken from a bot (`sender_role == "bot"`, `cfg.bots` including 7185799444, `directory.bots`, `defaults.senders`) or from a pool account.
  - Migration `orders_migrations/024_requests_switch.sql`: rows in `waiting` → `done`, `closed_at = now()`.
- **Kassa site** (D-WEB-3):
  - Tab «Переключатели»: sorted by title, showing on/off, since when and by whom, with a toggle per row (`POST /api/switch`, JSON, behind the login).
  - `/web` cannot be switched from the site: the server answers 409.
  - Counter of the MSK day: deposits (success / rejected+cancelled / open+receipt) and withdrawals (twins counted once), from `orders_v_*` only.
- The docs rule was added verbatim to `dev/prefix/common.md` and `dev/prefix/code.md`.

## Changed files
New:
- `autocash/core/switches.py`
- `autocash/core/switches_readme.md`
- `autocash/core/storage/migrations/033_switches.sql`
- `autocash/modules/orders/orders_migrations/024_requests_switch.sql`
- `autocash/modules/web_site/WEB_tests/WEB_test_switches.py`

Changed:
- Core: `autocash/core/app.py`, `autocash/core/gateway/gateway.py`, `autocash/modules/api.py`
- Focus: `focus/FC_module.py`, `FC_text.py`, `FC_readme.md`, `FC_tests/FC_test_focus.py`, `FC_tests/FC_test_text.py`
- AS 1.0: `autosup_1_0/AS_module.py`, `AS_readme.md`, `AS_tests/AS_test_how2dop.py`
- Orders: `orders/orders_module.py`, `orders_requests.py`, `orders_readme.md`, `orders_tests/orders_test_requests.py`
- QK and QK2: `quickkast/QK_module.py`, `QK_readme.md`, `QK_tests/QK_test_quickkast.py`; `quickcast2/QK2_module.py`, `QK2_readme.md`, `QK2_tests/QK2_test_quickcast2.py`
- Web module: `web_site/WEB_module.py`, `WEB_readme.md`, `WEB_tests/WEB_test_web.py`
- Kassa site: `web/kassa_site/data.py`, `server.py`, `static/app.js`, `static/board.html`, `static/style.css`, `README.md`, `test_kassa_site.py`
- Config and docs: `config.example/autocash.yaml`, `CHANGELOG.md`, `dev/state.md`, `dev/prefix/common.md`, `dev/prefix/code.md`, `dev/prefix/modules/FC.md`, `knowledge/decisions.md` (D-FC-10, D-ORDERS-29, D-CORE-1, D-WEB-3), `knowledge/contracts.md`

## Tests
- `ruff check autocash`: All checks passed.
- `mypy autocash`: Success, 340 files.
- pytest, one combined run (FC, AS 1.0, `orders_test_requests`, web_site, kassa_site, quickkast, quickcast2):
  - Everything passed except `test_credentials_are_read_from_the_file` (environmental, see below) and two parametrized cases of the AS test `test_trouble_or_yes_on_the_extra_question_goes_to_the_operator`.
  - Those two failed because of a race in my new assertion: the logs card can arrive after the focus line. The test now waits for the card.
  - AS 1.0 folder re-run: 64 passed, exit 0.

## check.ps1 output (summary)
```
FAIL files outside the list Files
  autocash/modules/api.py
  autocash/modules/autosup_1_0/AS_readme.md
  autocash/modules/focus/FC_readme.md
  autocash/modules/quickcast2/QK2_readme.md
  autocash/modules/quickcast2/QK2_tests/QK2_test_quickcast2.py
  autocash/modules/quickkast/QK_readme.md
  autocash/modules/quickkast/QK_tests/QK_test_quickkast.py
  CHANGELOG.md
  dev/prefix/modules/FC.md
  dev/state.md
  knowledge/contracts.md
  knowledge/decisions.md
Test-Path : Путь содержит недопустимые знаки.   (check.ps1:76, :78)
FAIL tests not found
  autocash/modules/focus/FC_tests/FC_test_text.py: missed and deleted marks out of the median; …
  autocash/modules/focus/FC_tests/FC_test_focus.py:
  a tag in a group with the role `other` … (the descriptive sub-items of «Tests»)
  autocash/modules/autosup_1_0/AS_tests/AS_test_how2dop.py (updated as in step 6).
  Any core test of the Gateway hooks next to the reaction hook tests, if there are such.
  the tests of AS 1.0 / QK / QK2 switches that move to the registry
  a core test of the registry (default, set, re-read of an outside change)
FAIL pytest
  1 failed: autocash/web/kassa_site/test_kassa_site.py::test_credentials_are_read_from_the_file
  FileNotFoundError: no folder data/accounts/8201927395* in C:\Users\user\remote-project\autocash-writer
```
Why each FAIL appears:
- **Files:**
  - Every listed path is in the task: the «Docs to update» sections, the Part A Files line `autocash/modules/api.py (a new hook …)`, and «the tests of … QK / QK2 switches» in Part B Tests.
  - check.ps1 reads only the «## Files» list and only bare paths. Text after a path, or a doc file, counts as «outside».
- **Tests not found:** the «## Tests» items of CLAUDE.md are descriptions, not paths. check.ps1 passes them to `Test-Path`, which raises the PowerShell error. The files themselves exist and pass.
- **pytest:**
  - The one failure is environmental: `auth.drop_dir()` needs the account folder `data/accounts/8201927395*`. The worktree has no `data/`, and I must not create account data here.
  - The test and `auth.py` are not changed by this task. It passes in the live folder.

## Open
- Where the registry test lives: `tests/` is not in Files, so the core registry test is in `autocash/modules/web_site/WEB_tests/WEB_test_switches.py`. It runs on real PostgreSQL.
- `qk_settings.enabled` and `qk2_settings.enabled` are read once as the starting value. `QK_catalog.py` is not in Files, so the columns stay in place unused.
- The missed test is skipped between 00:00 and 00:02 MSK (the counted window `00:00-00:01` would not be over yet).
- After rollout `/rq` is **off**: requests stop until someone sends `/rq on`. After the restart, open Focus requests of past shifts are closed as missed 💀 at the first pass, as expected.
- The site process has to be restarted (`/web off`, `/web on`) to get the new tab.
- No commits, no push.
