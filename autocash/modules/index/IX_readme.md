# IX — Index

Карточки пользователей, игроков и групп в группе с ролью `index`. Модуль только читает данные: в базу он ничего не пишет.
Решения: `knowledge/decisions.md`, D-IX-1…D-IX-3, D-RM-20, D-RM-21.

## Группа

Роль группы `index` выдаётся так: `/grole <ID группы> index` (миграция `RM_migrations/011_rm_vip_scamer_index.sql`). Политика роли — `presence`: ядро такую группу не читает. Команды пишутся без `/`, поэтому их забирает экспресс-хук Gateway (`express_path`). Команды в других группах не работают.

## Права

Команды доступны только персоналу уровня manager и выше: роли `manager`, `admin`, `dev` (`directory.MANAGERS`). Если команду дал кто-то другой, в чат ничего не уходит, а отказ пишется в `logs` (D-RM-8).

## Команды

### `u <ID>` — пользователь

Число сначала ищется как MelID (в `players_links` или `orders_deposits`), затем как TGID (в `rm_users` или `players_links`).

```
MELID
@Username TGID
Успешных депозитов: N            — если N > 0
Успешных выводов: N              — если N > 0
Тикетов: T1, T2, T3 и ещё N      — если есть
Casher <касса>                   — роль casher
Staff                            — роль support, manager, admin или dev
VIP                              — роль user_vip
SCAMER!                          — у юзера метка scamer
Мультиаккаунт: <PlayerID>        — у PlayerID больше одного MelID
```

- Если искали по MelID, TGID берётся из связи с этим MelID: сначала активная связь, затем та, у которой больше успешных депозитов на этом MelID, затем самая свежая.
- Если искали по TGID, MelID — это MelID его связей с наибольшим числом успешных депозитов.
- Депозиты считаются по `orders_deposits` со статусом `success`, выводы — по `orders_withdrawals` с результатом `success`. Оба числа считаются по MelID.

### `p <ID>` — игрок

PlayerID, MelID и TGID ищутся одновременно, а результат берётся в порядке PlayerID → MelID → TGID. Старый номер склеенного игрока ведёт на текущий.

```
PlayerID N
Основа: <MelID с наибольшим числом успешных депозитов>
Использует так же: <остальные MelID>                — первые 20, дальше «и ещё N»
Известен под: @username (TGID)                     — TGID с наибольшим числом успешных депозитов
Так же известен: @username (TGID), (TGID) …
VIP                                                — у одного из TGID роль user_vip
SCAMER!                                            — у одного из TGID метка scamer
Casher <касса>                                     — кассир среди TGID игрока или в staff-связях его MelID
```

Связи кассиров имеют состояние `staff` и в `players_nodes` не попадают. Поэтому кассир ищется ещё и среди staff-связей MelID этого игрока.

### `g <ID группы>` — группа

ID принимается в любой из четырёх форм (D-RM-3).

```
Название (как его видит пул, иначе rm_groups или orders_kassas)
TGID (без минуса и без 100)
Role <роль>                — other, если роли нет
Cassa <касса>              — если группа есть в orders_kassas
```

### Тикеты

Тикеты берутся из `ts_tickets` (TicketID, D-TS-8) по MelID или TGID, новые первыми. Пока есть только тикеты выводов. Ссылка ведёт на пост тикета в группе `ts`: это последняя доставленная отправка или правка Autosup (`outbound_tasks`, `autosup:wwticket:<id>:post…`). У неопубликованного тикета ссылки нет.

## Обратная связь (AGENTS.md, правило 9)

| Случай | Что |
|---|---|
| команда от manager и выше | карточка ответом на команду, в ту же группу, через Outbox (`kind = command_reply`, аккаунт, увидевший команду) |
| нет совпадения | «Не найдено: …» тем же ответом |
| ошибка при чтении | «Ошибка: … — не выполнено», подробности в журнале |
| нет прав | в чат ничего; отказ в `logs` |

Одну и ту же команду видят все аккаунты пула, но ответ уходит один раз: это обеспечивают память модуля и `dedup_key` вида `index:<чат>:<сообщение>`.

## Зависимости

- Ядро: `core/directory.py` (`MANAGERS`, `USER_VIP`), `core/commands/rights.py` (`deny`), Gateway (express-хук), Outbox (`services.outbox`).
- Таблицы других модулей, только чтение: `rm_users` (role, scamer, username), `rm_groups`, `players`, `players_nodes`, `players_links`, `players_names`, `orders_deposits`, `orders_withdrawals`, `orders_kassas`, вид `orders_kassa_cashiers`, `ts_tickets`, `outbound_tasks`.

## Файлы

| Файл | Что |
|---|---|
| `IX_module.py` | экспресс-хук, права, ответ через Outbox |
| `IX_cards.py` | запросы и тексты карточек u / p / g |
| `IX_tests/IX_test_cards.py` | карточки, порядок поиска, ссылки тикетов, scamer, права |

Тесты: `timeout 900 python -m pytest -q autocash/modules/index`.
