# DRP — Drop (`modules/drop/`, D-DRP-1; бывший Saved Sync, SVS, D-SVS-1)

У каждого пользовательского аккаунта пула папка `data\accounts\<TGID Имя>\Send\` ↔ «Избранное» аккаунта в обе стороны.

- **ПК → Telegram:** файл в Send (размер и время не менялись между двумя осмотрами, раз в `poll_s`) → Outbox `send` + `file_path`, приоритет 10, привязан к аккаунту.
- **Telegram → ПК:** файл или фото в «Избранном» (`private_dialogs`) → скачивается в Send.
- **ТЗ:** текст «тз …» в «Избранном» → `knowledge\tasks\tz-N.txt`.

**Таблицы:** `drp_files`, `drp_tz` (`DRP_migrations/001_drp.sql` переименовал таблицы SVS).
**Конфиг:** `modules.drop.config`. У ботов «Избранного» нет — папки нет.
