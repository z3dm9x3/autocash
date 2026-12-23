"""CBC: «Актуал матч» (D-CBC-19) - the pictures of the group with the role cbc_design.

The designers post pictures there as files; the name says the series: «38291_RU_RUCASH.png» - RUCASH, a name with VIP
- VIP. Every such file becomes a picture of CBC (`how = 'design'`) whose card in cbcdb is a photo, not a file. A
mailing keeps the series, not a picture: at the time of each send it takes the newest file of the series, if that one
was never used. A file name used once is banned; an older file is never taken instead - the next one is waited for.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from autocash.core.telegram.api import RawEvent

ROLE = "cbc_design"
HOW = "design"  # cbc.pics.how
SERIES = ("VIP", "RUCASH")  # looked for in the name in this order: a name with both is VIP
IMAGES = (".png", ".jpg", ".jpeg", ".webp")

_FREE_PIC = ("coalesce((SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM cbc.pics WHERE id = 1)), "
             "(SELECT min(t.id) + 1 FROM cbc.pics t "
             "WHERE NOT EXISTS (SELECT 1 FROM cbc.pics u WHERE u.id = t.id + 1)))")


def title(series: str) -> str:
    return f"Актуал матч {series}"


def series_of(file_name: str | None, media_type: str | None) -> str | None:
    """The series of a file of the group; None - not a picture of «Актуал матч»."""
    if media_type != "document" or not file_name or not file_name.lower().endswith(IMAGES):
        return None
    upper = file_name.upper()
    return next((s for s in SERIES if s in upper), None)


async def store(pool: Any, ev: RawEvent, series: str) -> int | None:
    """A file becomes a picture of CBC: its number. None - nothing new: the name was used already, or it is the same
    publication (every account of the pool sees it, in a basic group under its own number)."""
    assert ev.date is not None
    name = str(ev.file_name)
    async with pool.acquire() as conn, conn.transaction():
        old = await conn.fetchrow("SELECT * FROM cbc.design_files WHERE name = $1 FOR UPDATE", name.lower())
        if old is not None and (old["used_run"] is not None or ev.date <= old["posted_at"]
                                or (ev.media_ref is not None and ev.media_ref == old["media_ref"])):
            return None
        pic_id = await conn.fetchval(
            "INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, src_account, title) "
            f"SELECT {_FREE_PIC}, 'photo', $1, $2, $3, $4, $5, $6 RETURNING id",
            ev.chat_id, ev.msg_id, ev.sender_id or 0, HOW, ev.account_id, name)
        await conn.execute(
            "INSERT INTO cbc.design_files (name, file_name, series, media_ref, posted_at, pic_id) "
            "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (name) DO UPDATE SET file_name = EXCLUDED.file_name, "
            "media_ref = EXCLUDED.media_ref, posted_at = EXCLUDED.posted_at, pic_id = EXCLUDED.pic_id",
            name.lower(), name, series, ev.media_ref, ev.date, pic_id)
        return int(pic_id)


async def fresh(pool: Any, series: str) -> dict[str, Any] | None:
    """The newest file of the series with its card, if it was never used. A file whose picture was deleted by hand
    (/cbc delpic) before it was used does not count."""
    row = await pool.fetchrow(
        "SELECT d.*, p.card_chat, p.card_msg FROM cbc.design_files d LEFT JOIN cbc.pics p ON p.id = d.pic_id "
        "WHERE d.series = $1 AND (d.pic_id IS NOT NULL OR d.used_run IS NOT NULL) "
        "ORDER BY d.posted_at DESC, d.id DESC LIMIT 1", series)
    return dict(row) if row is not None and row["used_run"] is None else None


async def latest(pool: Any, series: str) -> dict[str, Any] | None:
    """The newest file of the series that has a card, used or not: what a preview shows when there is no fresh one."""
    row = await pool.fetchrow(
        "SELECT d.*, p.card_chat, p.card_msg FROM cbc.design_files d JOIN cbc.pics p ON p.id = d.pic_id "
        "WHERE d.series = $1 AND p.card_msg IS NOT NULL ORDER BY d.posted_at DESC, d.id DESC LIMIT 1", series)
    return dict(row) if row is not None else None


async def claim(pool: Any, series: str, run_id: int, at: datetime) -> dict[str, Any] | None:
    """The file for the send of `at`: the one this send has already, else the fresh one, which becomes used. None -
    there is none yet (or its card is not in cbcdb yet)."""
    row = await pool.fetchrow(
        "SELECT d.*, p.card_chat, p.card_msg FROM cbc.design_files d JOIN cbc.pics p ON p.id = d.pic_id "
        "WHERE d.used_run = $1 AND d.used_for = $2", run_id, at)
    if row is not None:
        return dict(row)
    found = await fresh(pool, series)
    if found is None or found["card_msg"] is None:
        return None
    done = await pool.fetchval("UPDATE cbc.design_files SET used_run = $2, used_for = $3, used_at = now() "
                               "WHERE id = $1 AND used_run IS NULL RETURNING id", found["id"], run_id, at)
    return found if done is not None else None


async def release(pool: Any, run_id: int, at: datetime, keys: list[str]) -> None:
    """A send that did not go gives its file back, unless one of its posts (`keys` of the Outbox) was delivered."""
    await pool.execute(
        "UPDATE cbc.design_files SET used_run = NULL, used_for = NULL, used_at = NULL WHERE used_run = $1 "
        "AND used_for = $2 AND NOT EXISTS (SELECT 1 FROM outbound_tasks WHERE dedup_key = ANY($3) "
        "AND status = 'delivered')", run_id, at, keys)


async def used_name(pool: Any, run_id: int, at: datetime) -> str | None:
    value = await pool.fetchval("SELECT file_name FROM cbc.design_files WHERE used_run = $1 AND used_for = $2",
                                run_id, at)
    return str(value) if value is not None else None
