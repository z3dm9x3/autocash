# ТЗ-11. Linux: одна структура, разный подход по платформе

Источник: ревью 2026-12-10, пункт 11 (🟠). Часть А — код (можно делать сейчас, Windows не ломается); Часть Б —
шаги переезда (выполняются, когда будет сервер). Б зависит от А.

## Принцип (решение заказчика)
Процессы можно дублировать отдельно для Windows и Linux, если расхождения принципиальные, **но лучше — одна
абстракция и разные реализации**: код вызывает одну функцию, а что она делает на Windows и на Linux — решает
платформенный слой.

## Решено
1. `/rac` на Linux — завершить процесс, systemd поднимает (`Restart=always`); на Windows — как сейчас.
2. Пути записи (память скана SS, папки `Send` Saved Sync) по умолчанию — от папки данных `--data`.
3. Коллация БД при переезде — `ru_RU.UTF-8` (или C/ICU) + переиндексация + проверка.
4. Машинозависимые пути — в отдельный файл конфига `config/90-host.yaml`.
5. Мелочи: `.gitattributes`, тест «чистая БД + все модули», полный прогон тестов на Linux.

---

## Часть А. Код

**А-1. Платформенный слой** (`autocash/platform/`: `__init__.py`, `PLT_windows.py`, `PLT_linux.py`)
- Интерфейс (один для всех): `restart(reason)` — перезапуск процесса; `data_dir()` — папка данных по умолчанию;
  `service_notify(...)` — сигналы менеджеру служб (READY / WATCHDOG / STOPPING); `lock_file(path)` — блокировка
  «один процесс» (перенести из `core/pool/sessions.py` `SessionLock`).
- Выбор реализации — один раз по `sys.platform`; остальной код не проверяет платформу сам (поиск `sys.platform`,
  `os.name`, `msvcrt`, `fcntl`, `powershell` вне `autocash/platform/` — пусто).
- `core/watchdog.py` (`SystemdNotifier`) → `PLT_linux.service_notify`; на Windows — no-op (как сейчас).

*Ожидаемый результат:* платформенные различия — только в `autocash/platform/`.

**А-2. `/rac`** (`cli/run.py:86-96` → `platform.restart`)
- Windows: как сейчас — отсоединённый PowerShell ждёт выхода и запускает `autocash-watch.ps1`; метка `rac.mark`.
- Linux: метка `rac.mark` в `--data`, остановка App, выход с кодом 0; systemd `Restart=always` поднимает за
  `RestartSec=3`. Карточка «Autocash перезапущен» после старта — как сейчас, по метке.

*Ожидаемый результат:* `/rac` работает на обеих платформах одной командой.

**А-3. Пути данных от `--data`**
- `silent_seeker.memory_dir` пусто → `<data>/ss_cache` (было: папка модуля `SS_cache`).
- `saved_sync.root` пусто → `<data>/accounts` (сейчас на Windows это и есть `data\accounts` — путь не меняется).
- Перенос существующей памяти SS: при старте, если `<data>/ss_cache` пуст, а `autocash/modules/silent_seeker/SS_cache`
  не пуст, — однократно переместить файлы (журнал: что перенесено). Скан, идущий в момент выпуска, продолжается.
- Проверка: в коде нет записи в файлы под `Path(__file__)` (поиск).

*Ожидаемый результат:* процесс пишет только в `--data`; на Windows поведение и пути для пользователя те же.

**А-4. Конфиг хоста**
- `config/` — каталог: `autocash.yaml` (общий) + `90-host.yaml` (машинозависимое: `pool.sessions_dir`,
  `saved_sync.root`, `silent_seeker.memory_dir`, `web.host/port`, пути `accounts_dir`). Слияние по имени файла уже
  есть (`read_raw`).
- `config.example/90-host.windows.yaml` и `90-host.linux.yaml` — образцы.
- Живой Windows-конфиг: вынести `sessions_dir` и прочие пути в `config/90-host.yaml` (бекап `autocash.yaml` в
  `data/backup/` перед правкой).

*Ожидаемый результат:* `autocash.yaml` одинаковый на обеих машинах.

**А-5. `.gitattributes`** — `*.sh text eol=lf`, `*.service text eol=lf`, `*.ps1 text eol=crlf`, `*.cmd text eol=crlf`,
`*.py text eol=lf`, `*.sql text eol=lf`, `*.md text`.

**А-6. Тест «чистая БД + все модули»** (`tests/acceptance/test_fresh_install.py`)
- Пустая база тестового кластера → `Database.migrate` со всеми модулями из `AVAILABLE` → без ошибок;
  второй прогон — ничего не применяет. Проверяет и порядок межмодульных миграций.

**А-7. Тесты платформенного слоя** — `restart` (Linux: выход и метка; Windows: команда запуска сформирована, без
реального запуска), `lock_file` (второй захват не удаётся), пути по умолчанию от `--data`.

**А-8. Документация** — `knowledge/ops.md` (платформенный слой, `90-host.yaml`), `AGENTS.md` (правило: платформа —
только через `autocash.platform`), `CHANGELOG.md`, `knowledge/decisions.md` (D-PLT-1).

---

## Часть Б. Переезд (когда будет сервер)

**Б-1. Сервер** — Ubuntu 24.04 (Python 3.12), PostgreSQL 16, пользователь `autocash`, `/opt/autocash` (код),
`/var/lib/autocash` (данные), `/etc/autocash/` (конфиг, `autocash.env`, ключ сессий как systemd credential).

**Б-2. База со сменой коллации**
- На сервере: `CREATE DATABASE autocash ENCODING 'UTF8' LC_COLLATE 'ru_RU.UTF-8' LC_CTYPE 'ru_RU.UTF-8' TEMPLATE
  template0` (или ICU).
- Свежий дамп с Windows (ТЗ-01) → `pg_restore --no-owner -d autocash` → `REINDEX DATABASE autocash` → `ANALYZE`.
- Проверка: число строк ключевых таблиц совпадает с исходной; выборки, где важна сортировка/сравнение текста
  (кассы по имени, `orders_bank_aliases`, `rm_users.username`, поиск `ILIKE`), дают те же результаты, что на
  Windows (сравнить выгрузки).

**Б-3. Сессии и секреты** — `.session.enc` в `/var/lib/autocash/sessions` (0600, владелец `autocash`); ключ —
`AUTOCASH_SESSION_KEY_FILE` (credential); DSN — `/etc/autocash/autocash.env`. **Одна сессия — один процесс:**
Autocash на Windows остановлен и сторож снят **до** запуска на сервере (AUTH_KEY_DUPLICATED).

**Б-4. Служба** — `deploy/systemd/autocash.service`; `ReadWritePaths=/var/lib/autocash`; проверить READY и
WATCHDOG (`systemctl status`), `/rac`.

**Б-5. Бекапы** — `deploy/backup/pg_dump.sh` + cron по схеме ТЗ-01.

**Б-6. Проверка** — полный pytest на сервере; 24 ч наблюдения: отчёт 00:00, карточки, приём из групп касс, ответы
бота.

## Критерии приёмки
- А: платформенные различия только в `autocash/platform/`; `/rac` работает на обеих ОС; запись только в `--data`;
  тест чистой БД зелёный; на Windows поведение не изменилось.
- Б: на сервере те же данные, тот же результат сравнений текста, служба под systemd, бекапы по расписанию.
