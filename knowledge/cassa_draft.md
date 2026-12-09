# Черновик: кассы (Cassa) — раскладка групп по кассам

Черновик к плану структуры «Касса» (2026-12-09). Источник — `orders_kassas` (192 группы), `rm_groups`,
`knowledge/cashiers.md` §2, §6–§9. Применено миграцией `orders/014_cassa.sql` (D-ORDERS-20): нумерация — в конце файла. Решения заказчика по ❓: Blade Reserv — отдельная касса; Полигон — не касса; BlackSea пропущена; Support WW и «Решеные выводы TN» — не кассы; The Notorious 1 и FastCash — отдельные (своя WW).

Метки: ✅ пара сходится по имени; 🔗 склейка разных имён (регистр, пробел, опечатка, справочник cashiers.md);
❓ нужно ваше решение; ⚠️ группа кассы не в системе (нет роли dop — заявки не собираются).
Активность — по последней карточке группы (`last_at`), точный ACTIVE считается по заявкам за 30 дней.

## RC — кассы с персональными группами

### Активные (карточки в последние 30 дней)

| Касса (Name) | DOP | WW | SUP | Метка |
|---|---|---|---|---|
| Blade | Blade Dop | Blade WW | — | ✅ |
| Blade Reserv | Blade Reserv DOP | Blade Reserv WW | — | ❓ отдельная касса (своя WW) или часть Blade (cashiers.md §2) |
| Boltik | Boltik DOP | Boltik WW | — | ✅ |
| BunnyPay | BunnyPay DOP | — | — | ❓ без WW; магазин BunnyPay есть в Полигоне |
| Falcone Cash | Falcone Cash DOP | Falcone Cash WW (2 группы: старая и новая) | — | ✅ |
| Favorit | Favorit Cash DOP, Favorit-2 DOP, Favorit-3 DOP, Favorit PRESET DOP | Favorit Cash WW | — | 🔗 cashiers.md |
| Flow Pay | FlowPay DOP | Flow Pay WW | — | 🔗 пробел |
| Gogen | ⚠️ Gogen Cash (нет в системе) | Gogen WW | — | ⚠️ |
| HEETSPAY | HEETSPAY DOP, REIGNCASH SERVICE DOP | HEETSPAY WW | — | 🔗 cashiers.md |
| Hermes Cash | Hermes Cash DOP, Ghost Cash DOP | Hermes Cash WW | — | 🔗 cashiers.md |
| Kamelot | Kamelot DOP | Kamelot WW, ❌Kamelot WW (старая) | — | ✅ |
| MB Service | MB SERVICE (DOP) | Выводы MB SERVICE | — | ✅ |
| Misuta | Misuta DOP | Misutaaa WW | — | 🔗 опечатка |
| Monetra | Monetra DOP | Monetra WW | — | ✅ |
| MONGI | MONGI DOP (2 группы) | MONGI WW | sup MONGI | ✅ |
| Nurison | Nurison Kassa DOP | Nurison Withdraw | — | 🔗 лишнее слово |
| Paytronix | PAYTRONIX DOP, Pay T (reserv) DOP | PAYTRONIX WW | — | 🔗 cashiers.md |
| Premier | Premier DOP | Premier Withdraw | — | ✅ |
| Pulpy | ⚠️ Pulpy CASH (нет в системе) | Выводы Pulpy | — | ⚠️ |
| Queen Cash, Amun Pay, Fast Cash | Queen Cash DOP, Amun Pay DOP, Fast Cash DOP | Queen Cash WW | sup Queen Cash | 🔗 cashiers.md (одна касса, 3 имени) |
| RedWine Cash | RedWine Cash DOP | RedWine Cash WW | — | ✅ |
| Sigiz | ⚠️ Sigiz CASH (нет в системе) | Sigiz WW | — | ⚠️ |
| Spider Team | Spider DOP | Spider Team WW | — | 🔗 лишнее слово |
| SportLive | ⚠️ Sportlive CASH (нет в системе) | Выводы SportLive | — | ⚠️ |
| SprintPay | SprintPay DOP, Sprint Pay PRESET DOP | SprintPay WW | — | 🔗 |
| Stars Pay | STARS PAY DOP | STARS PAY WW | — | ✅ |
| Top Pay #1 | Top pay #1 DOP | Top Pay #1 WW | — | 🔗 регистр |
| Trust Cash | Trust Cash DOP | Trust Cash WW | — | ✅ |
| Wolf Cash | Wolf CASH (DOP) | Wolf Cash WW | — | 🔗 регистр |

### Неактивные (последняя карточка старше 30 дней)

| Касса (Name) | DOP | WW | Метка |
|---|---|---|---|
| Advenhers Pay | Advenhers Pay DOP | Advenhers Pay WW | ✅ |
| BadaBingCash | BadaBingCash DOP | BadaBingCash WW | ✅ |
| Baks Pay | Baks Pay DOP | Baks Pay WW | ✅ |
| Express cash | Express cash DOP | Express cash WW | ✅ |
| FASTBET | FASTBET DOP | FASTBET Withdraw | ✅ |
| FastCash | Fastcash Money DOP | FastCash WW | ❓ отдельная касса (янв. 2026) или Queen Cash / Fast Cash |
| Fissure Trust | Fissure Trust DOP | Fissure Trust WW | ✅ |
| Game Pay | GamePay DOP | Game Pay WW | 🔗 пробел |
| Gold Pay | Gold Pay DOP | Gold Pay WW | ✅ |
| Karolina | Karolina DOP | Karolina WW (2 группы) | ✅ |
| Localexchange | Localexchange DOP | Localexchange WW | ✅ |
| Lucky Pay | Lucky Pay DOP, Lucky Pay DOP C2C | Lucky Pay WW | 🔗 C2C |
| Meltown | MELTOWN DOP | Meltown WW | 🔗 регистр |
| Monte | Monte DOP | Monte WW | ✅ |
| MoPay | MoPay DOP | MoPay WW | ✅ |
| Nordem | NORDEM DOP | Nordem WW | 🔗 регистр |
| OnlyPays | OnlyPays CASH DOP | OnlyPays CASH WW | ✅ |
| Panther | Panther DOP, Panther DOP C2C | Panther WW | 🔗 C2C |
| Pavidla | Pavidla DOP | Pavidla WW | ✅ |
| PayWay | PayWay Money DOP | PayWay WW | 🔗 лишнее слово |
| Professor Pay | Proffesor Pay DOP | Professor Pay WW | 🔗 опечатка |
| Royal Swap | Royal Swap DOP | Royal Swap WW | ✅ |
| SBP service | SPB service DOP | SBP service WW | 🔗 опечатка |
| SendPay | SendPay DOP | SendPay WW | ✅ |
| StormCash | Stormcash DOP | StormCash WW | 🔗 регистр |
| SurikatPay | SurikatPay DOP | SurikatPay WW | ✅ |
| The Notorious | The Notorious DOP | The Notorious WW | ✅ |
| The Notorious 1 | The Notorious 1 DOP | The Notorious 1 WW | ❓ отдельная касса (своя WW) или часть The Notorious |
| Tokyo | Tokyo DOP | Tokyo WW | ✅ |
| Trust Money | Trust Money DOP | Trust Money WW | ✅ |
| Wakayama | Wakayama DOP | Wakayama WW | ✅ |

### Только DOP (WW-группы нет) — каждая отдельной кассой

ALL_HAQQI, Anhil, Barbie Change, Beton lei, Bingo Cash, Brabus pay, CryptoFly, Digital Money, FamEx, Fast Obmen Money,
Flypay, Gama, KomPay, Kupura, Langepas Pay, Largus, Lumen Cards, Lucky Win, Manager Pay, NovaPay, ORELCASH, PEAKY CASH,
Pink Panther, PlatinaPay, ROAD PAY, SevenDep, Shoma Monety, Simbylya, Suba Money, Token Trade, Top Cash, Tortik Exchange,
Trust Pay #1, Utsypay, Zeland pay — все неактивны.
Без названия `-1002696189397` (0 карточек) — ❓ удалить из касс.

### Только WW (DOP-группы нет в системе)

ADMIN77 KG (❓ гео KG), BEEPcash, Boston Limb, Gigant, Mevrik, Murphy — неактивны.
BlackSea — WW `BlackSea WW` + DOP `BlackSea DOP ПОЛИГОН` (роль polygon) — ❓ RC или AC.

### Не кассы

- `Support WW` — сборная группа выводов без кассы (cashiers.md §6) — ❓ служебная запись или вне касс.
- `Решеные выводы TN` (0 карточек) — ❓.

## AC — кассы Полигона (роль polygon, только DOP)

Полигон DOP, Полигон main / newbie / Start / Blue / Green / Red / Yellow / Black DOP, Polygon Reserv DOP,
Polygon Supervisor DOP, Polygon Polkovnik Shop DOP, Polygon Auto Newbie Dop, Polygon TEST DOP,
Polygon KG Glusha Cash DOP, Polygon Superviser KG DOP, BlackSea DOP ПОЛИГОН, без названия `-1005030236117`.
❓ Одна касса «Полигон» со всеми группами или каждая группа — своя касса AC.
Активны: Полигон DOP, main, newbie, Start, Blue, Green, Red, Yellow, Reserv, Supervisor.

## SUP

Группы sup: MONGI, Queen Cash, ещё одна без кассы (`5986435302`); failcheck — общая, не касса.

## Нумерация CassaID (2026-12-09)

1–28 — активные на 09.12 (заявки за 30 дней), дальше остальные; внутри — по имени.

| CassaID | Касса | Другие имена |
|---|---|---|
| 1 | Blade | — |
| 2 | Blade Reserv | — |
| 3 | Boltik | — |
| 4 | Falcone Cash | — |
| 5 | Favorit | Favorit Cash, Favorit-2, Favorit-3, Favorit PRESET |
| 6 | Flow Pay | — |
| 7 | Gogen | Gogen Cash |
| 8 | HEETSPAY | REIGNCASH SERVICE |
| 9 | Hermes Cash | Ghost Cash |
| 10 | Kamelot | — |
| 11 | MB Service | — |
| 12 | Misuta | Misutaaa |
| 13 | Monetra | — |
| 14 | MONGI | MONGI PAY |
| 15 | Nurison | Nurison Kassa |
| 16 | Paytronix | Pay T (reserv) |
| 17 | Premier | — |
| 18 | Pulpy | Pulpy CASH |
| 19 | Queen Cash | Amun Pay, Fast Cash |
| 20 | RedWine Cash | — |
| 21 | Sigiz | Sigiz CASH |
| 22 | Spider Team | Spider |
| 23 | SportLive | Sportlive CASH |
| 24 | SprintPay | Sprint Pay PRESET |
| 25 | Stars Pay | — |
| 26 | Top Pay #1 | — |
| 27 | Trust Cash | — |
| 28 | Wolf Cash | Wolf |
| 29 | ADMIN77 KG | — |
| 30 | Advenhers Pay | — |
| 31 | ALL_HAQQI | — |
| 32 | Anhil | — |
| 33 | BadaBingCash | — |
| 34 | Baks Pay | — |
| 35 | Barbie Change | — |
| 36 | BEEPcash | — |
| 37 | Beton lei | — |
| 38 | Bingo Cash | — |
| 39 | Boston Limb | — |
| 40 | Brabus pay | — |
| 41 | BunnyPay | — |
| 42 | CryptoFly | — |
| 43 | Digital Money | — |
| 44 | Express cash | — |
| 45 | FamEx | — |
| 46 | Fast Obmen Money | — |
| 47 | FASTBET | — |
| 48 | Fastcash Money | — |
| 49 | Fissure Trust | — |
| 50 | Flypay | — |
| 51 | Gama | — |
| 52 | Game Pay | — |
| 53 | Gigant | — |
| 54 | Gold Pay | — |
| 55 | Karolina | — |
| 56 | KomPay | — |
| 57 | Kupura | — |
| 58 | Langepas Pay | — |
| 59 | Largus | — |
| 60 | Localexchange | — |
| 61 | Lucky Pay | Lucky Pay C2C |
| 62 | Lucky Win | — |
| 63 | Lumen Cards | — |
| 64 | Manager Pay | — |
| 65 | Meltown | — |
| 66 | Mevrik | — |
| 67 | Monte | — |
| 68 | MoPay | — |
| 69 | Murphy | — |
| 70 | Nordem | — |
| 71 | NovaPay | — |
| 72 | OnlyPays CASH | — |
| 73 | ORELCASH | — |
| 74 | Panther | Panther C2C |
| 75 | Pavidla | — |
| 76 | PayWay | PayWay Money |
| 77 | PEAKY CASH | — |
| 78 | Pink Panther | — |
| 79 | PlatinaPay | — |
| 80 | Professor Pay | Proffesor Pay |
| 81 | ROAD PAY | — |
| 82 | Royal Swap | — |
| 83 | SBP service | SPB service |
| 84 | SendPay | — |
| 85 | SevenDep | — |
| 86 | Shoma Monety | — |
| 87 | Simbylya | — |
| 88 | StormCash | — |
| 89 | Suba Money | — |
| 90 | SurikatPay | — |
| 91 | The Notorious | — |
| 92 | The Notorious 1 | — |
| 93 | Token Trade | — |
| 94 | Tokyo | — |
| 95 | Top Cash | — |
| 96 | Tortik Exchange | — |
| 97 | Trust Money | — |
| 98 | Trust Pay #1 | — |
| 99 | Utsypay | — |
| 100 | Wakayama | — |
| 101 | Zeland pay | — |
