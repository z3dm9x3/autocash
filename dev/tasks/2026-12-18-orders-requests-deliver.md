@dev/prefix/writer.md
@dev/prefix/code.md

# Task: orders-requests-deliver (2026-12-18)

## Goal
Deliver the finished, uncommitted work in this worktree: the previous docs task (dev/) and orders requests
(D-ORDERS-28, see `dev/tasks/2026-12-18-orders-requests.md` in the live folder). No new features. Git is now
allowed in this session.

## Files
- dev/architect.md
- dev/prefix/common.md
- dev/prefix/writer.md
- dev/task-template.md
- dev/state.md
- dev/tasks/2026-12-18-architect-only-writes-tasks.md
- CHANGELOG.md
- config.example/autocash.yaml
- knowledge/contracts.md
- knowledge/decisions.md
- autocash/modules/autosup_1_0/AS_contract.py
- autocash/modules/autosup_1_0/AS_readme.md
- autocash/modules/cashcard/CK_ok.py
- autocash/modules/informator/IF_contract.py
- autocash/modules/informator/IF_readme.md
- autocash/modules/orders/orders_module.py
- autocash/modules/orders/orders_readme.md
- autocash/modules/orders/orders_requests.py
- autocash/modules/orders/orders_migrations/023_requests.sql
- autocash/modules/orders/orders_tests/orders_test_requests.py

## Steps
1. `git merge --ff-only dev` — the live `dev` has one new commit 25e136b (only
   `dev/tasks/2026-12-18-architect-only-writes-tasks.md`); it must apply over the uncommitted changes. If it
   does not, stop and write REPORT.md.
2. Run `powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\check.ps1` — must print OK.
3. Full test run in the background (`.\.venv` of the live folder, `pytest -q -p no:cacheprovider`, ~10 min,
   with an outer time limit) — must be green. The previous full run started before the last edit.
4. If 2 or 3 fail: fix only what the failure needs (inside Files), repeat 2–3. Three failed attempts — stop,
   REPORT.md.
5. Commit A (explicit paths): `dev/architect.md dev/prefix/common.md dev/prefix/writer.md dev/task-template.md`
   — message `dev/: the Architect - closed list of actions`.
6. Commit B (explicit paths): all other files of Files — message
   `orders: requests to players (D-ORDERS-28): capture, watchdog AS -> Informator, bot, dove reaction`.
   Never commit `CLAUDE.md`, `REPORT.md`, secrets.

## Deliver (only if steps 2 and 3 are green)
1. Live folder `C:\Users\user\remote-project\Autocash 1.1` (branch `dev`): uncommitted changes of others →
   `git stash push -m orq-<time>` and `git stash pop` after; `git merge --ff-only writer`;
   `git push origin dev` (retry network errors up to 4 times). Never touch `tested`, `stable`, `main`.
2. `deploy\windows\autocash-backup.ps1 -Kind daily` (migration 023).
3. Restart: stop both `python.exe` with `autocash.cli.run` in the command line, start
   `deploy\windows\autocash-watch.ps1`. After ~2 min: `data\run.log` — started, migration 023 applied, no
   tracebacks; table `errors` (read only, `SET default_transaction_read_only = on`) — no new rows.
4. No Telegram actions beyond the restart (no test requests in live groups).

## Do not touch
- Anything outside Files; no new features or refactoring.

## Module rules
- Same as the previous task (orders / AS / IF); see the archived task.

## Tests
- autocash/modules/orders/orders_tests/orders_test_requests.py

## Docs to update
- None new; if a fix in step 4 changes behaviour — the matching readme and CHANGELOG.

## Done when
- check.ps1 OK, full run green, commits A and B in `dev` on GitHub, Autocash restarted without errors.
- REPORT.md (overwrite): commit hashes, check/test results, restart log lines, errors rows (count).
