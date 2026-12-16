"""IF: the draft of the dialog and the creation of a mailing (D-IF-1).

The dialog is the bot's (BOT_informator.py), the sending is the module's (IF_module.py). Here: what the dialog keeps
and how a draft becomes a mailing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from autocash.core.config.loader import bare_group_id
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.informator import IF_players as P
from autocash.modules.informator import IF_text as T

Entities = list[dict[str, Any]]
FLAG_ROLES = ("dop", "ww")  # the groups whose flag `active` Role Manager keeps (D-RM-25); sup has none: all are shown


@dataclass(frozen=True, slots=True)
class Group:
    chat_id: int
    bare: int
    title: str
    active: bool


# ---- the draft -----------------------------------------------------------------------------------------------------
async def draft(pool: Any, tg_id: int) -> dict[str, Any] | None:
    row = await pool.fetchrow("SELECT * FROM if_drafts WHERE tg_id = $1", tg_id)
    return dict(row) if row is not None else None


async def start(pool: Any, tg_id: int) -> None:
    """A new draft: the dialog waits for the text."""
    await pool.execute(
        "INSERT INTO if_drafts (tg_id, step) VALUES ($1, 'text') ON CONFLICT (tg_id) DO UPDATE SET step = 'text', "
        "category = NULL, active_only = true, page = 0, groups = '{}', who = NULL, players = '[]', missing = '{}', "
        "plain = NULL, entities = '[]', media_type = NULL, cbc_pic = NULL, updated_at = now()", tg_id)


async def drop(pool: Any, tg_id: int) -> None:
    await pool.execute("DELETE FROM if_drafts WHERE tg_id = $1", tg_id)


async def _set(pool: Any, tg_id: int, **values: Any) -> None:
    sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(values))
    await pool.execute(f"UPDATE if_drafts SET {sets}, updated_at = now() WHERE tg_id = $1", tg_id, *values.values())


async def set_text(pool: Any, tg_id: int, plain: str, entities: Entities, *, media: tuple[int, int, str] | None,
                   bot_id: int) -> bool:
    """The text (with its formatting) and, if one came, the picture: it becomes a picture of CB Content, the card in
    cbcdb is made by CBC and groups get it from there. False - no text, the dialog asks again."""
    if not plain.strip():
        return False
    pic = None
    if media is not None:
        chat, msg, media_type = media
        pic = await C.add_pic(pool, author=tg_id, bot_id=bot_id, chat=chat, msg=msg, media_type=media_type)
    await _set(pool, tg_id, plain=plain, entities=json.dumps(entities, ensure_ascii=False), step="category",
               media_type=media[2] if media else None, cbc_pic=pic)
    return True


async def set_category(pool: Any, tg_id: int, category: str) -> None:
    if category not in T.CATEGORIES:
        return
    await _set(pool, tg_id, category=category, step="players" if category == "player" else "groups", page=0,
               groups=[], who=None, players="[]", missing=[])


async def back(pool: Any, tg_id: int) -> None:
    await _set(pool, tg_id, step="category", category=None, groups=[], who=None, players="[]", missing=[], page=0)


async def confirm(pool: Any, tg_id: int) -> None:
    """The groups are chosen: the summary with «Отправить» (customer 2026-12-16)."""
    await _set(pool, tg_id, step="confirm")


async def toggle_active(pool: Any, tg_id: int) -> None:
    await pool.execute("UPDATE if_drafts SET active_only = NOT active_only, page = 0, updated_at = now() "
                       "WHERE tg_id = $1", tg_id)


async def set_page(pool: Any, tg_id: int, page: int) -> None:
    await _set(pool, tg_id, page=max(0, page))


async def toggle_group(pool: Any, tg_id: int, bare: int) -> None:
    await pool.execute(
        "UPDATE if_drafts SET groups = CASE WHEN $2 = ANY(groups) THEN array_remove(groups, $2) "
        "ELSE array_append(groups, $2) END, updated_at = now() WHERE tg_id = $1", tg_id, bare)


async def toggle_all(pool: Any, tg_id: int, listed: list[Group]) -> None:
    """«Всем»: every group of the list; when all of them are chosen already - none."""
    row = await draft(pool, tg_id)
    if row is None:
        return
    ids = [g.bare for g in listed]
    chosen = set(row["groups"])
    await _set(pool, tg_id, groups=[] if ids and set(ids) <= chosen else sorted(chosen | set(ids)))


async def set_players(pool: Any, tg_id: int, who: str, players: list[P.Player], missing: list[str]) -> None:
    await _set(pool, tg_id, who=who, step="confirm", missing=missing,
               players=json.dumps([{"ref": p.ref, "tg": p.tg} for p in players]))


# ---- the groups ----------------------------------------------------------------------------------------------------
async def groups(pool: Any, svc: Any, category: str, active_only: bool) -> list[Group]:
    """The groups of the category the pool is in (all of them, or those with the flag active), by title."""
    role = T.GROUP_ROLES[category]
    rt = svc.runtime()
    rows = {int(r["group_tg_id"]): r for r in await pool.fetch(
        "SELECT group_tg_id, title, active FROM rm_v_groups WHERE role = $1", role)}
    out: list[Group] = []
    for chat, (accounts, title) in svc.chats().items():
        if chat >= 0 or not accounts or rt.group_role(chat) != role:
            continue
        bare = bare_group_id(chat)
        row = rows.get(bare)
        active = bool(row is not None and row["active"])
        if active_only and role in FLAG_ROLES and not active:
            continue
        out.append(Group(chat, bare, (row["title"] if row is not None else None) or title or str(chat), active))
    return sorted(out, key=lambda g: (g.title.lower(), g.chat_id))


def info_chat(svc: Any) -> int | None:
    """The group info (role info) with an account of the user kind of the pool in it."""
    rt, accounts = svc.runtime(), svc.accounts()
    for chat, (members, _) in sorted(svc.chats().items()):
        if chat < 0 and rt.group_role(chat) == T.INFO_ROLE and any(accounts.get(a) == "user" for a in members):
            return int(chat)
    return None


# ---- a draft becomes a mailing -------------------------------------------------------------------------------------
async def create(pool: Any, svc: Any, tg_id: int, bot_id: int) -> tuple[int | None, str | None]:
    """(the number of the mailing, None) or (None, why not). The draft goes when the mailing is made."""
    row = await draft(pool, tg_id)
    if row is None or row["category"] is None or row["step"] not in ("groups", "confirm"):
        return None, T.EXPIRED
    entities = row["entities"] if isinstance(row["entities"], str) else json.dumps(row["entities"])
    if row["category"] == "player":
        return await _create_players(pool, svc, row, entities, bot_id)
    listed = await groups(pool, svc, row["category"], row["active_only"])
    chosen = [g for g in listed if g.bare in set(row["groups"])]
    if not chosen:
        return None, T.NOTHING_CHOSEN
    if row["cbc_pic"] is not None and await C.pic_card(pool, int(row["cbc_pic"])) is None:
        return None, T.PIC_WAIT  # the card of the picture in cbcdb is not made yet
    async with pool.acquire() as conn, conn.transaction():
        mid = await _mailing(conn, row, entities, bot_id, None)
        for g in chosen:
            await conn.execute("INSERT INTO if_items (mailing_id, kind, chat_id, title, dedup_key) "
                               "VALUES ($1, 'group', $2, $3, $4)", mid, g.chat_id, g.title, f"if:{mid}:g:{g.bare}")
        await conn.execute("DELETE FROM if_drafts WHERE tg_id = $1", tg_id)
    return mid, None


async def _create_players(pool: Any, svc: Any, row: dict[str, Any], entities: str,
                          bot_id: int) -> tuple[int | None, str | None]:
    chat = info_chat(svc)
    if chat is None:
        return None, T.NO_INFO
    who = row["who"]
    players = json.loads(row["players"]) if isinstance(row["players"], str) else list(row["players"])
    if who != "all" and not players:
        return None, T.NO_PLAYERS
    async with pool.acquire() as conn, conn.transaction():
        mid = await _mailing(conn, row, entities, bot_id, chat)
        if who == "all":
            await conn.execute("INSERT INTO if_items (mailing_id, kind, ref, dedup_key) VALUES ($1, 'all', $2, $3)",
                               mid, T.EVERYONE, f"if:{mid}:all")
        for n, p in enumerate(players, 1):
            await conn.execute("INSERT INTO if_items (mailing_id, kind, tg_id, ref, dedup_key) "
                               "VALUES ($1, 'player', $2, $3, $4)", mid, int(p["tg"]), str(p["ref"]), f"if:{mid}:p:{n}")
        for ref in row["missing"]:
            await conn.execute("INSERT INTO if_items (mailing_id, kind, ref, state, reason) "
                               "VALUES ($1, 'player', $2, 'failed', 'TGID не найден')", mid, ref)
        await conn.execute("DELETE FROM if_drafts WHERE tg_id = $1", row["tg_id"])
    return mid, None


async def _mailing(conn: Any, row: dict[str, Any], entities: str, bot_id: int, info: int | None) -> int:
    return int(await conn.fetchval(
        "INSERT INTO if_mailings (author, bot_id, category, who, plain, entities, cbc_pic, info_chat) "
        "VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8) RETURNING id",
        row["tg_id"], bot_id, row["category"], row["who"], row["plain"], entities, row["cbc_pic"], info))
