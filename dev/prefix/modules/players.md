# players — Players (`modules/players/`, префикс = имя модуля, D-PLAYERS-5)

Один человек за многими TGID и MelID. Игрок (PlayerID) — связная группа пар TGID–MelID; чужой TGID с тем же MelID — склейка в меньший номер. Плеер — не роль RM (D-RM-18).

**Файлы:** `players_module.py`, `players_store.py` (`resolve`, `player_of`, `staff_links`), `players_contract.py`, `players_migrations/`, `players_readme.md`.
**Таблицы (внутренние):** `players`, `players_links`, `players_nodes` (индекс узел → игрок), `players_journal`, `players_names`, `players_marks`.
**Контракт:** `players_v_players`, `players_v_links`, `players_v_nodes`, `players_v_names`; `players_contract.py`: `add_link`, `note_name`, `idents`, `resolve`, `heal`. Вызывают orders, AS 1.0.

**Команды:** `/player <TGID|MelID|#N>`, `/unlink`, `/relink`.

**Правила:** юзер стал персоналом — раз в 30 с его связи → `staff` (не склеивают), PlayerID остаётся; пары скана SS разносятся в конце запуска (`orders_settle_cards`), живого приёма — сразу; `casher_polygon` — персонал, но связи входят в PlayerID (D-RM-22).

**Решения:** D-PLAYERS-1…5, D-RM-18, D-RM-22.

**Подводные камни:** склейка без порогов — ошибочная пара склеит чужих игроков (разрыв — `/unlink`); поиск `resolve`: `tg:…`, `mel:…`, `#N`, без префикса — оба вида.
