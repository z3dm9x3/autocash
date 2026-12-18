# CK — Cashcard (`modules/cashcard/`)

Карточка тикета для кассы. Заявка `[ДЕПОЗИТ…]`, пересланная в группу `failcheck` → короткая карточка (MelID, TGID, успешных депозитов, касса, заявка-ссылка, сумма, причина), исходная удаляется (D-CK-1…5).

**Реакции на заявках:** 👀 аккаунта пула → карточка в sup (вывод тоже, D-CK-6/7), сняли — удаляется; 💔 → failcheck (D-CK-15); 👌 — снять 👀 и 💔 всех аккаунтов (D-CK-18); 👍/👎 на `[ДЕПОЗИТ]` Top Pay по итогу (D-CK-12).
**sup кассы:** `/grole <ID> sup <КАССА>` — заявки кассы в её sup, остальные — в общую (D-RM-29, D-CK-11).
**Ответы на карточку:** причина; «+» (manager+) — закрыть.
**Табло:** sup — 07:00, 12:00, 17:00, 22:00 МСК, правки до 24:00, закреплено одно; failcheck (D-CK-9). Отчёт sup в 00:00 в группу `ts`.
**Команды:** `/ck` (персонал), `/ck on|off` (manager+, в группе), `/ck report`, `/ck refail` (D-CK-16); `/stat sup` — в ORS.
**Таблицы:** `ck_cards`, `ck_trash`, `ck_boards`, `ck_reports`, `ck_groups`, `ck_journal`, `ck_topay`, `ck_topay_since`.
**Контракт:** `ck_v_cards` (для ORS); `CK_contract.py`: `units`, `duration`, `link`, `slot_now`, `working` (бот). Чужое — `orders_v_*`, `rm_v_*`, `TS_contract` (флаг 👀 = manual).
**Подводные камни:** `default_on`: sup — вкл., failcheck — выкл.; двойники выводов обычных групп — одна карточка (D-CK-13).
