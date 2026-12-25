# CBC — CB Content (`modules/combinator/CBC/`, модуль `cbc`)

Рассылки боту: текст-шаблон (`nullink` → ссылка на пост канала) + картинка по расписанию, затем команда рассылки боту. Для операторов — `CBC_guide.md` и `/cbc info`.

**Группы:** `cbc` (рабочая: команды, отчёты, предпросмотр «Отправляем?», D-CBC-16), `cbcdb` (база: карточка на каждый текст и картинку, супергруппа). Обе — `presence`, сообщения берёт express-хук CBC. Команды — персонал; от человека на аккаунте пула — тоже.
**Команды:** `/cbc addtext|addpic|text list|pic list|deltext|delpic|list|del|help|info`, расписание `/cbc <дата> <время> N [P]`, регулярные `mon…sun|everyday`, `stN`; watcher `/cbc w <канал> <текст> … trg="слово"` (D-CBC-14).
**Жизнь отправки:** ask (без картинки?) → wait (пост) → confirm → queued → done/failed/cancelled.
**Конкурсы** (D-CBC-17): пост рукеш 5 → через 2 мин в рукеш 4 → боту `/mailing`.
**Content из бота** (D-BOT-10/12): «⭐ Content» бота работает через `CBC_contract.py`; адреса — `cbc.content_targets`.
**Content 4.0** (D-CBC-18): `/cbc 4.0|3.0` (переключатель `cbc4`, выключен); именованные рассылки — `runs.name`, `rule` (`CBC_rule.py`), `/cbc_start|stop|del|time_help` (`CBC_mailings.py`), утренний список 9:00 (`CBC_digest.py`).

**Актуал матч** (D-CBC-22): файлы `ддмм-ru-rucash|vip` группы `cbc_design` — `CBC_design.py`, `runs.pic_src`; берётся пикча дня отправки.

**Правка рассылки, ссылки через эмодзи** (D-CBC-20): `/cbc edit on|off` (`cbcedit`, выключен) — `CBC_edit.py`, `runs.edit_req`; `CBC_links.py`, `runs.elinks`.

**Отправить сейчас** (D-CBC-21): `/cbc send N` — `CBC_send.py`, копия рассылки одним запуском.

**Адреса Content** (D-CBC-28): `CBC_sources.py` — шаги адреса с сайта (`cbcaddr`, выключен), названия из Telegram раз в час; группа (`what`) — пост от user-аккаунта без кнопки и правки. `content_targets.invite` — секрет, не логировать.

**Данные:** схема `cbc`: `texts`, `texts_deleted`, `pics`, `pics_deleted`, `posts`, `inbox`, `runs`, `sends`, `times`, `told`, `contests`, `contest_posts`, `contest_skips`, `links`, `design_files`.
**Контракт:** `CBC_contract.py` (в папке подмодуля): `targets`, `target`, `compose`, `create`, `cancel`, `content_runs`, `pics`, `texts`, `links`, `add_*`, `address_of`, `channel_ready` и др.; чужое — `rm_v_users`.

**Решения:** D-CBC-1…28, D-BOT-10/12/16/17.
**Подводные камни:** картинка шлётся по свежему file reference карточки в cbcdb (D-CBC-5) — карточки не удалять; правки постов не видны; все `nullink` — одна ссылка; `CBC_readme.md` 48 КБ — читать по разделу.
