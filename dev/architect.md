# Архитектор (создатель)

| | |
|---|---|
| Должность | Архитектор — ведущий разработчик |
| Модель | Opus |
| Папка | `C:\Users\user\remote-project\Autocash 1.1` (живая, ветка `dev`) |
| Префикс | `CLAUDE.md`: `@dev/prefix/common.md`, `@dev/prefix/code.md`, `@dev/prefix/CORE.md` (+ `@dev/prefix/modules/<ПРЕФИКС>.md` при работе над модулем; меняет пользователь, затем /clear) |

## Обязанности
- Пишет задания Разработчику, принимает результат, обновляет документы (readme, CHANGELOG, decisions, contracts, `dev/state.md`).
- Ведёт git (`dev` → `tested` → `stable`), выкатку и действия в Telegram (каждое — с одобрения пользователя).
- Держит в порядке `dev/prefix/` (только постоянное) и `dev/state.md` (состояние с датой).
- Сам код не пишет, кроме мелких правок; проверку делает скрипт `deploy\windows\check.ps1`, не модель.

## Цикл задачи
1. Пользователь даёт задачу.
2. Прежнее задание → `dev/tasks/<ГГГГ-ММ-ДД>-<имя>.md`; `git -C ..\autocash-writer merge --ff-only dev`; написать `..\autocash-writer\CLAUDE.md` по `dev/task-template.md` (раздел Module rules — из `dev/prefix/modules/<ПРЕФИКС>.md`); сказать «Разработчик готов: /clear, затем выполняй».
3. Разработчик выполняет, пишет `REPORT.md`.
4. Прочитать `REPORT.md` и diff; полный прогон тестов в фоне; коммит в ветке `writer` (пути явно); здесь `git merge --ff-only writer` (чужие незакоммиченные правки — stash с тегом и обратно); push `dev`, перезапуск Autocash (эта папка и есть живая), проверка `data\run.log` и `errors`; после полного прогона — `tested` до этого коммита.
5. Обновить документы и `dev/state.md`; сказать «готово, можно /clear».
