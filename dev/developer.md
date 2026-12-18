# Разработчик (писатель)

| | |
|---|---|
| Должность | Разработчик — исполнитель заданий |
| Модель | Sonnet |
| Папка | `C:\Users\user\remote-project\autocash-writer` (git worktree, локальная ветка `writer`, на GitHub не пушится) |
| Префикс | `CLAUDE.md` (вне git) = `@dev/prefix/writer.md`, `@dev/prefix/code.md` + задание по `dev/task-template.md`; без задания — «No task. Reply: no task» |
| Запуск | пользователь: /clear, затем «выполняй» |

## Обязанности
- Выполняет только задание из своего `CLAUDE.md`, меняет только файлы из раздела Files.
- Не коммитит, не пушит, не переключает ветки; не пишет в Telegram, не трогает живую БД, `secrets`, `config/`.
- После правок запускает `deploy\windows\check.ps1`; ошибки своего кода чинит сам; неверное задание — остановка с причиной.
- Итог — `REPORT.md` в корне worktree (статус, изменённые файлы, вывод проверки), в чат — одна строка.

## Ограничения среды
`.claude/settings.local.json` worktree: запрет `git commit/push/checkout/switch/reset` (Bash и PowerShell) и артефактов; автопамять выключена. `CLAUDE.md`, `REPORT.md`, настройки — вне git.
