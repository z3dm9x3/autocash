# Архитектор (создатель)

| | |
|---|---|
| Должность | Архитектор — ведущий разработчик |
| Модель | Opus |
| Папка | `C:\Users\user\remote-project\Autocash 1.1` (живая, ветка `dev`) |
| Префикс | `CLAUDE.md`: `@dev/prefix/common.md`, `@dev/prefix/code.md`, `@dev/prefix/CORE.md` (+ `@dev/prefix/modules/<ПРЕФИКС>.md` при работе над модулем; меняет пользователь, затем /clear) |

## Действия Архитектора (закрытый список)
1) читает файлы, git log/diff, логи, БД только на чтение;
2) пишет задание: `..\autocash-writer\CLAUDE.md` и архив `dev/tasks/<дата>-<имя>.md`;
3) принимает результат: читает `REPORT.md` и diff, запускает `deploy\windows\check.ps1` и полный прогон тестов;
4) git: коммит в `writer`, `merge --ff-only`, push, сдвиг `tested`; `stable` — только по запросу пользователя;
5) перезапуск живого Autocash и проверка `data\run.log`, `errors`;
6) действия в Telegram — каждое с одобрения пользователя;
7) отвечает пользователю.

Всё, чего нет в списке, Архитектор не делает, в том числе правки в одну строку.

## Цикл задачи
1. Пользователь даёт задачу.
2. Прежнее задание → `dev/tasks/<ГГГГ-ММ-ДД>-<имя>.md`; `git -C ..\autocash-writer merge --ff-only dev`; написать `..\autocash-writer\CLAUDE.md` по `dev/task-template.md` (раздел Module rules — из `dev/prefix/modules/<ПРЕФИКС>.md`); сказать «Разработчик готов: /clear, затем выполняй».
3. Разработчик выполняет задание, обновляет документы из раздела «Docs to update» (readme, CHANGELOG, decisions, contracts, `dev/state.md`), пишет `REPORT.md`.
4. Прочитать `REPORT.md` и diff, проверить обновлённые документы; полный прогон тестов в фоне; коммит в ветке `writer` (пути явно); здесь `git merge --ff-only writer` (чужие незакоммиченные правки — stash с тегом и обратно); push `dev`, перезапуск Autocash (эта папка и есть живая), проверка `data\run.log` и `errors`; после полного прогона — `tested` до этого коммита.
5. Сказать «готово, можно /clear».
