# ТЗ-02. Открытые сессии и секреты в папке `accounts/`

Источник: ревью 2026-12-10, пункт 2 (🔴). Независимое.

## Проблема
В `accounts/acc_8201927395 Dmitry RUCASH/` и `accounts/acc_8052249908 Alex Support/` лежат незашифрованные
Telethon-сессии `session.session`, у Alex — `secrets.txt`, у обоих — `account.env` (API ID / hash, телефон).
Нарушен инвариант 9 (сессии только зашифрованные и вне проекта). Рабочий пул их не использует (берёт
`secrets\AutoCash Secrets\sessions\*.session.enc`); это остатки старого способа входа.

## Решено
1. Проверка — делаем (без вывода секретов).
2. `session.session` — удаляем.
3. `secrets.txt` — удаляем.
4. `account.env` — переносим в `secrets\`, **только если это не требует переавторизации**.
5. Старый способ входа — удаляем.
6. Предупреждение при старте Autocash — не делаем.

## Шаги

**Шаг 1. Проверка (только чтение)**
- Скрипт в scratchpad: для каждого аккаунта сравнить ключ авторизации `session.session` (SQLite Telethon) с ключом
  из соответствующего `.session.enc` (расшифровка ключом из `session.key`). Печатать только «тот же» / «другой» /
  «нет файла». Ключи, DSN, телефоны не выводить.
- `rg` по коду и скриптам: кто читает `session.session`, `secrets.txt`, `account.env`, `accounts/login*.py`,
  `add_account.py`, `autocash/tg_client.py`, `autocash/accounts.py`.
- Убедиться, что `python -m autocash.cli.login` создаёт сразу `.session.enc` и не оставляет открытого файла.

*Ожидаемый результат:* таблица «аккаунт → ключ тот же / другой» и список пользователей каждого файла.
Если ключ **другой** — это отдельное устройство в Telegram: сообщить пользователю (завершить его в «Настройки →
Устройства» делает пользователь), файл удаляется только после этого.

**Шаг 2. Удаление сессий** — `accounts/*/session.session` (и `*.session-journal`, если есть).
*Ожидаемый результат:* в `accounts/` нет `*.session*`; пул Dmitry / Alex / бот остаётся `active` (проверка по
`accounts` в БД и `data\run.log`).

**Шаг 3. Удаление `secrets.txt`** — `accounts/acc_8052249908 Alex Support/secrets.txt` (содержимое не читается и не
выводится; если пользователь захочет сохранить — до удаления сам переносит).
*Ожидаемый результат:* файла нет.

**Шаг 4. Перенос `account.env`**
- Условие: перенос не требует переавторизации. API ID / hash — параметры приложения, не авторизация; рабочие
  сессии (`.session.enc`) содержат их сами, поэтому пул не затрагивается. Если проверка шага 1 покажет иное —
  шаг не выполняется, вопрос возвращается пользователю.
- Новое место: `secrets\AutoCash Secrets\accounts\<имя папки аккаунта>\account.env`.
- Кто читает `account.env` (по шагу 1, ожидается `autocash/accounts.py` → `BOT_config.load_credentials`): путь
  берётся из конфига (`bot.accounts_dir` / общий ключ), дефолт — новое место.
- `accounts/<папка>/account.yaml` (рабочие часы) остаётся на месте.
- Тесты `BOT_tests` (`test_*credentials*`) — обновить под новый путь.

*Ожидаемый результат:* в `accounts/` только `account.yaml` (+ `account_example`); бот после перезапуска стартует
(карточка «Бот запущен»), `BOT_login` находит API ID / hash.

**Шаг 5. Удаление старого способа входа**
- Удалить: `accounts/login.py`, `accounts/login_code.py`, `accounts/add_account.py`, `accounts/add account [win].cmd`,
  `accounts/add account [lin].sh`, `accounts/login code [win].cmd`, `accounts/acc_8052249908 Alex Support/login.cmd`,
  `autocash/tg_client.py`, папку `accounts/account_example — копия`.
- `autocash/accounts.py` — оставить, если после шага 4 он нужен только для чтения `account.env`; иначе удалить.
- Обновить `README.md`, `knowledge/ops.md`: новый аккаунт — только `python -m autocash.cli.login`.

*Ожидаемый результат:* `ruff`, `mypy`, тесты `BOT_tests` зелёные; поиск по проекту не находит ссылок на удалённое.

**Шаг 6. Документация** — `CHANGELOG.md` («Не выпущено»), `knowledge/decisions.md` (D-SEC-1), CONTEXT.md §2
(строка «Пул»: путь `account.env`).

## Критерии приёмки
1. В папке проекта нет открытых сессий и `secrets.txt`.
2. Пул после работ — те же 3 аккаунта `active`, переавторизация не понадобилась.
3. Бот стартует с API ID / hash из нового места.
4. Ни один секрет не выведен в консоль, журнал или отчёт.

## Не входит
Предупреждение при старте Autocash о найденных сессиях (решено: не нужно).
