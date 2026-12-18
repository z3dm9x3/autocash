"""orders: the Google sheet of the kassas (D-ORDERS-21) - read every `sheet_every_min` minutes as CSV.

The sheet is open by its link: the CSV export of one tab (`sheet_tab`, «Все кассы» - all the kassas)
is read without a key;
a tab name that is not there gives the first tab without an error (D-ORDERS-26).
Its rows replace `orders_cassa_sheet`; the manager of a row goes to `orders_cassa.manager` of the kassa with the same
name. The bot takes the kassa and the manager of a cashier from it by his TGID (D-BOT-8). A failed read keeps the last
rows and goes to the journal `errors`.
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.directory import CASHER_POLYGON, USERS

if TYPE_CHECKING:
    from autocash.modules.api import Services

log = logging.getLogger(__name__)

URL = "https://docs.google.com/spreadsheets/d/{id}/gviz/tq?tqx=out:csv&sheet={tab}"
# The columns (D-ORDERS-25). Named by the English code of the header (exactly, or the code and a title after a space:
# «cash_name Название кассы»); `manager_name` of the sheet is another column, not the manager.
CODES = {"name": "cash_name", "city": "cash_city", "cashier_tg": "cashier_tg_id"}
OPTIONAL = {"contact": "cash_work_tg_account"}  # the contact of the kassa (D-BOT-11): no column - no contact
# Since 15.12 the sheet has no header over these three (customer: the sheet stays as it is): by the old Russian title,
# else by the place - the structure and the kassa are the first two columns, the manager is just left of cash_city.
TITLES = {"structure": "Структура", "epos": "Касса", "manager": "Менеджер"}


def _columns(head: list[str]) -> dict[str, int]:
    def coded(code: str) -> int | None:
        return next((i for i, h in enumerate(head) if h == code or h.startswith(code + " ")), None)

    index: dict[str, int] = {}
    for key, code in CODES.items():
        found = coded(code)
        if found is None:
            raise ValueError(f"в таблице касс нет столбца «{code}»")
        index[key] = found
    for key, code in OPTIONAL.items():
        found = coded(code)
        if found is not None:
            index[key] = found
    places = {"structure": 0, "epos": 1, "manager": index["city"] - 1}
    for key, title in TITLES.items():
        found = next((i for i, h in enumerate(head) if h.startswith(title)), None)
        if found is None:
            place = places[key]
            if place < 0 or head[place] or place in index.values():
                raise ValueError(f"в таблице касс нет столбца «{title}» (и пустого заголовка на его месте)")
            found = place
        index[key] = found
    return index


# The geo (orders_geo) by the start of «Структура»: «Россия RUB», «RU / Москва», «KG / Ош», «УЗБ» … (D-BOT-14).
GEO = {"россия": "Россия", "ru": "Россия", "rub": "Россия", "кыргызстан": "Кыргызстан", "kg": "Кыргызстан",
       "бишкек": "Кыргызстан", "узб": "Узбекистан", "узбекистан": "Узбекистан", "uz": "Узбекистан",
       "азербайджан": "Азербайджан", "az": "Азербайджан", "таджикистан": "Таджикистан", "tj": "Таджикистан",
       "тж": "Таджикистан", "казахстан": "Казахстан", "kz": "Казахстан", "туркменистан": "Туркменистан",
       "tm": "Туркменистан",
       "мд": "Молдова", "md": "Молдова", "молдова": "Молдова"}


def geo_of(structure: str) -> str | None:
    """The geo of a kassa; None - the cell is empty or the word is not known."""
    words = structure.replace("/", " ").split()
    return GEO.get(words[0].lower()) if words else None


@dataclass(frozen=True, slots=True)
class Row:
    row_no: int
    structure: str
    epos: str
    name: str
    manager: str
    city: str
    cashier_tg: int | None
    contact: str = ""


def parse(text: str) -> list[Row]:
    """The rows of the CSV with a name of a kassa; the header finds the columns."""
    reader = list(csv.reader(io.StringIO(text)))
    if not reader:
        return []
    head = [h.strip() for h in reader[0]]
    index = _columns(head)
    rows = []
    for n, raw in enumerate(reader[1:], start=2):
        def cell(key: str, raw: list[str] = raw) -> str:
            i = index.get(key)
            return raw[i].strip() if i is not None and i < len(raw) else ""
        name = cell("name")
        if not name:
            continue
        tg = cell("cashier_tg")
        rows.append(Row(n, cell("structure"), cell("epos"), name, cell("manager"), cell("city"),
                        int(tg) if tg.isdigit() else None, cell("contact")))
    return rows


def _fetch(url: str, timeout_s: float) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "autocash"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data: bytes = resp.read()
    return data.decode("utf-8")


async def sync(svc: Services, sheet_id: str, tab: str, timeout_s: float = 30.0) -> int:
    """Read the sheet and replace its rows; the managers of the kassas. The number of rows."""
    url = URL.format(id=sheet_id, tab=urllib.parse.quote(tab))
    rows = parse(await asyncio.to_thread(_fetch, url, timeout_s))
    if not rows:
        raise ValueError("таблица касс пуста")
    pool = svc.db.pool
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("DELETE FROM orders_cassa_sheet")  # one tab is read: a renamed one goes too
        await conn.executemany(
            "INSERT INTO orders_cassa_sheet (row_no, tab, structure, epos, name, manager, city, cashier_tg, contact, "
            "geo, cassa_id) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, "
            "(SELECT cassa_id FROM orders_cassa_names WHERE key = orders_cassa_key($5)))",
            [(r.row_no, tab, r.structure, r.epos, r.name, r.manager or None, r.city, r.cashier_tg, r.contact or None,
              geo_of(r.structure))
             for r in rows])
        changed: Any = await conn.execute(
            "UPDATE orders_cassa c SET manager = s.manager, updated_at = now() FROM ("
            "SELECT DISTINCT ON (cassa_id) cassa_id, manager FROM orders_cassa_sheet "
            "WHERE tab = $1 AND cassa_id IS NOT NULL AND manager IS NOT NULL ORDER BY cassa_id, row_no) s "
            "WHERE c.cassa_id = s.cassa_id AND c.manager IS DISTINCT FROM s.manager", tab)
        await conn.execute(
            "UPDATE orders_cassa c SET geo = s.geo, updated_at = now() FROM ("
            "SELECT DISTINCT ON (cassa_id) cassa_id, geo FROM orders_cassa_sheet "
            "WHERE cassa_id IS NOT NULL AND geo IS NOT NULL ORDER BY cassa_id, row_no) s "
            "WHERE c.cassa_id = s.cassa_id AND c.geo IS DISTINCT FROM s.geo")
    log.info("orders: the sheet of the kassas: %d rows, managers changed: %s", len(rows), changed)
    await _roles(svc, rows)
    return len(rows)


async def _roles(svc: Services, rows: list[Row]) -> None:
    """A cashier of the sheet is casher_polygon (customer 2026-12-17, D-ORDERS-27): only from no role or user /
    user_vip - a casher and the personnel given by hand stay. One card in `logs` for the pass."""
    ids = sorted({r.cashier_tg for r in rows if r.cashier_tg is not None})
    given = []
    async with svc.db.pool.acquire() as conn, conn.transaction():
        for tg_id in ids:  # the function of Role Manager (TZ-14): it locks, writes the history
            if await conn.fetchval("SELECT rm_auto_role($1, $2, 'sheet', $3::text[])", tg_id, CASHER_POLYGON,
                                   sorted(USERS)) is not None:
                given.append(tg_id)
    if not given:
        return
    for tg_id in given:
        svc.runtime().directory.set_user(tg_id, CASHER_POLYGON)
    shown = ", ".join(str(t) for t in given[:10]) + (f" и ещё {len(given) - 10}" if len(given) > 10 else "")
    svc.notify(logcard.card("orders", "Кассиры из таблицы касс: роль casher_polygon", logcard.SUCCESS)
               .row("людей", str(len(given))).row("TGID", shown))


_REFRESH_GAP_S = 120.0
_last_refresh = 0.0


async def refresh(svc: Services, gap_s: float = _REFRESH_GAP_S) -> bool:
    """The sheet now, out of turn - a cashier is not in it, the sheet may have got him since the last read (the bot,
    D-BOT-11). Not more often than once in `gap_s`; True - read. A failure - `errors`, False."""
    global _last_refresh
    now = time.monotonic()
    mod = svc.runtime().config.modules.get("orders")
    config: dict[str, Any] = (mod.config if mod is not None else None) or {}
    sheet_id = str(config.get("sheet_id") or "")
    if not sheet_id or now - _last_refresh < gap_s:
        return False
    _last_refresh = now
    try:
        await sync(svc, sheet_id, str(config.get("sheet_tab") or "Все кассы"))
    except Exception as exc:
        log.warning("orders: the sheet of the kassas (out of turn): %r", exc)
        svc.error("orders.sheet", exc=exc)
        return False
    return True
