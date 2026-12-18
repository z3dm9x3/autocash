# AW — away (`modules/autosup_1_0/AW/`, модуль `away`)

Ответ игроку в нерабочее время аккаунта, один раз за нерабочий период. Не зависит от включения AS (D-AS-19).

**Кому:** личное сообщение роли user / user_vip; не персонал, не бот, не служебный аккаунт; не в диалоге с `/asd` и не на `/asd` (D-AS-30); не аккаунтам из `away.skip_accounts` (Alex — тестовый игрок, D-AS-34).
**Рабочее время:** `account.yaml` аккаунта (`core/pool/hours.py`, `pool.accounts_dir`); читается при старте и по протоколу `pool.account_added`.
**Конфиг** (`modules.away.config`): `away_text`, `skip_accounts`; `accounts_dir` устарел.
**Таблица:** `as1_away` (`AW_migrations/001_aw_away.sql`). Ключ задачи Outbox — `autosup:away:<TGID>:<аккаунт>:<начало периода>`.
**Пишет:** только игроку, через Outbox.
**Файлы:** `AW_module.py`, `AW_readme.md`, `AW_migrations/`; импорт чужого — `RM_contract.py`.
