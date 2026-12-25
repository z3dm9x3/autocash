"""CBC: «Актуал матч» (D-CBC-19, D-CBC-22) - the pictures of the group with the role cbc_design.

The designers post pictures there as files, a day or two ahead; the name says the day and the series:
«2512-ru-rucash.png» - RUCASH for 25.12, «2512-ru-vip.png» - VIP. Every such file becomes a picture of CBC
(`how = 'design'`) whose card in cbcdb is a photo, not a file. A mailing keeps the series, not a picture: each send
takes the picture of its own day, as many times as it is sent that day; there is none - it is waited for and told about.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from autocash.core.telegram.api import RawEvent

ROLE = "cbc_design"
HOW = "design"  # cbc.pics.how
SERIES = ("VIP", "RUCASH")
_NAME = re.compile(r"^(\d{2})(\d{2})[-_ ]ru[-_ ](rucash|vip)(?![a-z0-9]).*\.(?:png|jpe?g|webp)$", re.IGNORECASE)

_FREE_PIC = ("coalesce((SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM cbc.pics WHERE id = 1)), "
             "(SELECT min(t.id) + 1 FROM cbc.pics t "
             "WHERE NOT EXISTS (SELECT 1 FROM cbc.pics u WHERE u.id = t.id + 1)))")


def title(series: str) -> str:
    return f"Актуал матч {series}"


def file_for(series: str, day: date) -> str:
    """The name the designers give to the picture of this day."""
    return f"{day:%d%m}-ru-{series.lower()}"


def parse(file_name: str | None, media_type: str | None, posted: date) -> tuple[str, date] | None:
    """(the series, the day) of a file of the group; None - not a picture of «Актуал матч». The name has no year: it is
    the one that brings the day nearest to the publication."""
    m = _NAME.match(file_name or "") if media_type == "document" else None
    if m is None:
        return None
    days = []
    for year in (posted.year - 1, posted.year, posted.year + 1):
        try:
            days.append(date(year, int(m.group(2)), int(m.group(1))))
        except ValueError:  # no such day (in this year)
            continue
    return (m.group(3).upper(), min(days, key=lambda d: abs((d - posted).days))) if days else None


async def store(pool: Any, ev: RawEvent, series: str, day: date) -> int | None:
    """A file becomes a picture of CBC: its number. None - the same publication again (every account of the pool sees
    it, in a basic group under its own number). A file posted again under the same name replaces the first."""
    assert ev.date is not None
    name = str(ev.file_name)
    async with pool.acquire() as conn, conn.transaction():
        old = await conn.fetchrow("SELECT * FROM cbc.design_files WHERE name = $1 FOR UPDATE", name.lower())
        if old is not None and old["actual"] is None:  # stored before the days were read from the names
            await conn.execute("UPDATE cbc.design_files SET actual = $2, series = $3 WHERE id = $1", old["id"], day,
                               series)
        if old is not None and (ev.date <= old["posted_at"]
                                or (ev.media_ref is not None and ev.media_ref == old["media_ref"])):
            return None
        pic_id = await conn.fetchval(
            "INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, src_account, title) "
            f"SELECT {_FREE_PIC}, 'photo', $1, $2, $3, $4, $5, $6 RETURNING id",
            ev.chat_id, ev.msg_id, ev.sender_id or 0, HOW, ev.account_id, name)
        await conn.execute(
            "INSERT INTO cbc.design_files (name, file_name, series, media_ref, posted_at, pic_id, actual) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (name) DO UPDATE SET file_name = EXCLUDED.file_name, "
            "series = EXCLUDED.series, media_ref = EXCLUDED.media_ref, posted_at = EXCLUDED.posted_at, "
            "pic_id = EXCLUDED.pic_id, actual = EXCLUDED.actual",
            name.lower(), name, series, ev.media_ref, ev.date, pic_id, day)
        return int(pic_id)


async def of_day(pool: Any, series: str, day: date) -> dict[str, Any] | None:
    """The picture of the day (the last one posted); its `card_msg` is None while the card is on its way to cbcdb."""
    row = await pool.fetchrow(
        "SELECT d.*, p.card_chat, p.card_msg FROM cbc.design_files d JOIN cbc.pics p ON p.id = d.pic_id "
        "WHERE d.series = $1 AND d.actual = $2 ORDER BY d.posted_at DESC, d.id DESC LIMIT 1", series, day)
    return dict(row) if row is not None else None


async def ready(pool: Any, since: date) -> list[dict[str, Any]]:
    """The pictures of the days from `since` on whose cards are in cbcdb: the last one posted for each day."""
    return [dict(r) for r in await pool.fetch(
        "SELECT DISTINCT ON (d.series, d.actual) d.series, d.actual, d.file_name, d.pic_id, p.created_at, p.card_chat, "
        "p.card_msg FROM cbc.design_files d JOIN cbc.pics p ON p.id = d.pic_id WHERE d.actual >= $1 "
        "AND p.card_msg IS NOT NULL ORDER BY d.series, d.actual, d.posted_at DESC, d.id DESC", since)]


async def nearest(pool: Any, series: str, day: date) -> dict[str, Any] | None:
    """What a preview shows: the picture of the day, else the next one, else the last one before."""
    row = await pool.fetchrow(
        "SELECT d.*, p.card_chat, p.card_msg FROM cbc.design_files d JOIN cbc.pics p ON p.id = d.pic_id "
        "WHERE d.series = $1 AND d.actual IS NOT NULL AND p.card_msg IS NOT NULL "
        "ORDER BY d.actual < $2, abs(d.actual - $2), d.posted_at DESC, d.id DESC LIMIT 1", series, day)
    return dict(row) if row is not None else None


async def retry(pool: Any, pic_id: int, today: date, every: datetime) -> bool:
    """The card of a picture still needed was not made: a new moment of adding gives it a new key of the Outbox."""
    return await pool.fetchval(
        "UPDATE cbc.pics p SET created_at = now() WHERE p.id = $1 AND p.created_at < $3 AND EXISTS (SELECT 1 FROM "
        "cbc.design_files d WHERE d.pic_id = p.id AND d.actual >= $2) RETURNING 1", pic_id, today, every) is not None
