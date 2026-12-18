@dev/prefix/writer.md
@dev/prefix/code.md

# Task: architect-only-writes-tasks (2026-12-18)

## Goal
The Architect's role docs must state, without metaphors and without room for interpretation, the closed
list of what the Architect does. Everything outside that list the Architect does not do; it goes into a
task for the Developer.

## Files
- dev/prefix/common.md
- dev/architect.md
- dev/task-template.md, dev/prefix/writer.md (only if needed, step 4)

## Steps
1. `dev/prefix/common.md`, the line «Ты — Архитектор: …»: replace with this text, verbatim:
   «Ты — Архитектор. Ты выполняешь только действия из закрытого списка в `dev/architect.md` («Действия
   Архитектора»). Любое другое действие — изменение любого файла в репозитории (код, тесты, конфиги,
   миграции, документы, `dev/state.md`), запись в БД — ты не выполняешь, а пишешь на него задание
   Разработчику. Поручение пользователя «сделай X» означает: напиши задание Разработчику на X.»
   No metaphors (no «голова/руки» or similar).
2. `dev/architect.md`: replace section «Обязанности» with section «Действия Архитектора (закрытый список)»:
   1) читает файлы, git log/diff, логи, БД только на чтение;
   2) пишет задание: `..\autocash-writer\CLAUDE.md` и архив `dev/tasks/<дата>-<имя>.md`;
   3) принимает результат: читает `REPORT.md` и diff, запускает `deploy\windows\check.ps1` и полный прогон тестов;
   4) git: коммит в `writer`, `merge --ff-only`, push, сдвиг `tested`; `stable` — только по запросу пользователя;
   5) перезапуск живого Autocash и проверка `data\run.log`, `errors`;
   6) действия в Telegram — каждое с одобрения пользователя;
   7) отвечает пользователю.
   Then one line: «Всё, чего нет в списке, Архитектор не делает, в том числе правки в одну строку.»
   Remove the line «Сам код не пишет, кроме мелких правок».
3. `dev/architect.md`, «Цикл задачи», step 5 («Обновить документы и `dev/state.md`»): documents
   (readme, CHANGELOG, decisions, contracts, `dev/state.md`) are updated by the Developer inside the task;
   the Architect only checks them on acceptance. Move this into the Developer's part of the cycle.
4. Match `dev/prefix/writer.md` and `dev/task-template.md` to step 3 minimally: add a «Docs to update»
   section to the template.
5. Keep files short; no duplicated rules between common.md and architect.md beyond one reference.

## Do not touch
- Any code under `autocash/`, `tests/`, `config*`, `deploy/`.
- `dev/prefix/code.md`, `dev/prefix/CORE.md`, `dev/prefix/modules/*`.

## Module rules
- Docs only. Russian text in `dev/prefix/*` and `dev/architect.md`, as now.

## Tests
- None (docs only).

## Done when
- The files read consistently: Architect = tasks + acceptance + git/restart/Telegram; everything else = Developer.
- REPORT.md lists the changed lines.

---
# REPORT
# REPORT: architect-only-writes-tasks (2026-12-18)

## Status
done (check.ps1 reports two FAILs, both from how this task's CLAUDE.md is written, not from the edits; see below)

## Changed files
- `dev/prefix/common.md`
  - line 4: «Ты — Архитектор: ставишь задания …» replaced with the verbatim text from step 1; the rest of the old line
    («Правила кода — … На границе задачи — «готово, можно /clear».») kept as a separate line 5.
  - «Решения и документы»: «После задачи обновить: readme …, `dev/state.md`.» → «Документы задачи (…) обновляет
    Разработчик по разделу «Docs to update» задания.» (otherwise it contradicted step 3).
- `dev/architect.md`
  - section «Обязанности» (4 lines, incl. «Сам код не пишет, кроме мелких правок» and «Держит в порядке `dev/prefix/` и
    `dev/state.md`») replaced with «Действия Архитектора (закрытый список)», items 1)–7) as in the task, then the line
    «Всё, чего нет в списке, Архитектор не делает, в том числе правки в одну строку.»
  - «Цикл задачи»: step 3 → the Developer also updates the docs from «Docs to update» (readme, CHANGELOG, decisions,
    contracts, `dev/state.md`); step 4 → «… проверить обновлённые документы»; step 5 → only «Сказать «готово, можно /clear».»
- `dev/task-template.md`: new section «## Docs to update» (before «Done when»): module readme; CHANGELOG «Не выпущено»,
  decisions, contracts if affected; `dev/state.md`.
- `dev/prefix/writer.md`: «Change only the files listed under Files» → «… under Files and Docs to update (new files too).
  Updating Docs to update is part of the task.»

## check.ps1 output
```
FAIL files outside the list Files
  dev/prefix/writer.md
  dev/task-template.md
FAIL tests not found
  None (docs only).
```
mypy and pytest (`tests/unit/test_module_contracts.py`) passed (no FAIL lines).

Both FAILs are because of the task's own format, not the edits:
- Files lists `dev/task-template.md, dev/prefix/writer.md (only if needed, step 4)` as one bullet; check.ps1 takes one
  path per bullet. Both files are in the task's Files list.
- Tests is `None (docs only).`; check.ps1 skips only `none` exactly.
Next time: one path per bullet, and `- none` under Tests.

## Notes for the Architect (not changed, outside the task)
- `dev/developer.md` («Обязанности» of the Developer) does not mention «Docs to update»; it was not in Files.
- `dev/prefix/common.md` still has «Перед миграцией данных — `deploy\windows\autocash-backup.ps1 -Kind daily`»;
  running the backup is not in the closed list (closest is item 5, the restart). Decide whether to add it to item 5 or
  hand it to the Developer.
