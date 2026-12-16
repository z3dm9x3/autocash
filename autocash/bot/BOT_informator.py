"""«ℹ️ Informator ℹ️» of admin / dev (D-IF-1): the dialog of a mailing to groups and players in the bot.

    Введите текст                  the text as sent, with its formatting; a picture with a caption is the text too
    Выберете категорию получателя  DOP | WW | SUP | Player
    DOP / WW / SUP                 [🟢 Активные ⇄ ⚪️ Все] [Всем] and the groups one by one (a press marks the group),
                                   [Отправить] [Отмена]
    Player                         «Введите список игроков» [Всем] [VIP] or the numbers (MelID, then TGID) typed
    → a mailing of IF (IF_module.py): groups - the text with the picture, priority 7; players - the text once in the
      group info, then /send_to_user <TGID> as an answer to it for every player (/mailing for all).

The data of the buttons: `if:…`. The draft is kept in PostgreSQL (`if_drafts`); «Отмена» is at every step.
"""

from __future__ import annotations

import json
from typing import Any

from autocash.bot import BOT_content as content
from autocash.bot.BOT_router import BotMessage
from autocash.modules.informator import IF_contract as IF

PRESS = "if:"
PAGE = 40  # groups on a page of buttons (two in a row)
T = IF.text


def _b(text: str, data: str) -> dict[str, str]:
    return {"text": text, "data": PRESS + data}


def button() -> list[dict[str, str]]:
    return [_b(T.BUTTON, "m")]


def _cancel() -> list[dict[str, str]]:
    return [_b(T.CANCEL, "x")]


async def _draft(msg: BotMessage) -> dict[str, Any] | None:
    return await IF.store.draft(msg.pool, msg.user.tg_id)


# ---- the screens ---------------------------------------------------------------------------------------------------
async def ask_text(msg: BotMessage, edit: int | None, again: bool = False) -> None:
    await msg.send(T.TEXT_AGAIN if again else T.ASK_TEXT, markup={"inline": [_cancel()]}, edit=edit,
                   rule="bot.if.text")


async def ask_category(msg: BotMessage, edit: int | None) -> None:
    cats = [_b(title, f"c:{code}") for code, title in T.CATEGORIES.items()]
    await msg.send(T.ASK_CATEGORY, markup={"inline": [cats[:2], cats[2:], _cancel()]}, edit=edit,
                   rule="bot.if.category")


async def show_groups(msg: BotMessage, edit: int | None) -> None:
    d = await _draft(msg)
    if d is None or d["category"] is None:
        return
    listed = await IF.store.groups(msg.pool, msg.services, d["category"], d["active_only"])
    chosen = set(d["groups"]) & {g.bare for g in listed}
    pages = max(1, -(-len(listed) // PAGE))
    page = min(int(d["page"]), pages - 1)
    shown = listed[page * PAGE:(page + 1) * PAGE]
    everyone = bool(listed) and len(chosen) == len(listed)
    rows: list[list[dict[str, str]]] = []
    if d["category"] in ("dop", "ww"):  # the flag «активная» is of dop and ww only (customer 2026-12-16)
        rows.append([_b(T.ACTIVE_ON if d["active_only"] else T.ACTIVE_OFF, "a")])
    rows.append([_b(("✅ " if everyone else "") + T.EVERYONE, "all")])
    buttons = [_b(("✅ " if g.bare in chosen else "") + g.title[:40], f"g:{g.bare}") for g in shown]
    rows += [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if pages > 1:
        nav = ([_b("◀", f"pg:{page - 1}")] if page > 0 else []) + [_b(f"{page + 1}/{pages}", f"pg:{page}")]
        rows.append(nav + ([_b("▶", f"pg:{page + 1}")] if page < pages - 1 else []))
    rows.append([_b(f"{T.SEND} ({len(chosen)})", "s")])
    rows.append([_b(T.BACK, "b"), *_cancel()])
    head = T.GROUPS_HEAD.format(cat=T.CATEGORIES[d["category"]], chosen=len(chosen), total=len(listed),
                                mode=T.MODE_ACTIVE if d["active_only"] else T.MODE_ALL)
    await msg.send(head if listed else f"{head}\n{T.NO_GROUPS}", markup={"inline": rows}, edit=edit,
                   rule="bot.if.groups")


async def ask_players(msg: BotMessage, edit: int | None, again: bool = False) -> None:
    rows = [[_b(T.EVERYONE, "w:all"), _b(T.VIP, "w:vip")], [_b(T.BACK, "b"), *_cancel()]]
    await msg.send(T.PLAYERS_AGAIN if again else T.ASK_PLAYERS, markup={"inline": rows}, edit=edit,
                   rule="bot.if.players")


async def show_confirm(msg: BotMessage, edit: int | None) -> None:
    d = await _draft(msg)
    if d is None:
        return
    if d["category"] != "player":  # the groups: what goes where, then «Отправить»
        listed = await IF.store.groups(msg.pool, msg.services, d["category"], d["active_only"])
        names = [g.title for g in listed if g.bare in set(d["groups"])]
        mode = T.MODE_ACTIVE if d["active_only"] and d["category"] in ("dop", "ww") else T.MODE_ALL
        text = T.GROUPS_CONFIRM.format(cat=T.CATEGORIES[d["category"]], mode=mode, n=len(names),
                                       names=T.players_ids(names, 30))
        await msg.send(text, markup={"inline": [[_b(T.SEND, "s")], [_b(T.BACK, "b"), *_cancel()]]}, edit=edit,
                       rule="bot.if.confirm")
        return
    n = "все" if d["who"] == "all" else str(len(_players(d)))
    text = T.PLAYERS_HEAD.format(who=T.WHO.get(d["who"], d["who"]), n=n)
    if d["missing"]:
        text += "\n" + T.PLAYERS_MISSING.format(ids=T.players_ids(list(d["missing"])))
    rows = [[_b(T.SEND, "s")], [_b(T.BACK, "pl"), *_cancel()]]
    await msg.send(text, markup={"inline": rows}, edit=edit, rule="bot.if.confirm")


def _players(d: dict[str, Any]) -> list[Any]:
    value = d["players"]
    return list(json.loads(value) if isinstance(value, str) else value)


# ---- what the user typed -------------------------------------------------------------------------------------------
async def typed(msg: BotMessage) -> bool:
    """A message of an admin at a step of the dialog that waits for text: True - taken."""
    d = await _draft(msg)
    if d is None:
        return False
    if d["step"] == "text":
        plain, entities = await content.raw_text(msg.pool, msg.user.tg_id, msg.msg_id, msg.text)
        media = (msg.user.tg_id, msg.msg_id, msg.media_type) if msg.media_type else None
        if not await IF.store.set_text(msg.pool, msg.user.tg_id, plain, entities, media=media, bot_id=msg.bot_id):
            await ask_text(msg, None, again=True)
            return True
        await ask_category(msg, None)
        return True
    if d["step"] == "players":
        found, missing = await IF.players.resolve(msg.pool, IF.players.tokens(msg.text))
        if not found:
            await ask_players(msg, None, again=True)
            return True
        await IF.store.set_players(msg.pool, msg.user.tg_id, "ids", found, missing)
        await show_confirm(msg, None)
        return True
    return False  # the buttons are waited for


# ---- the buttons ---------------------------------------------------------------------------------------------------
async def press(msg: BotMessage, data: str) -> None:
    parts = data[len(PRESS):].split(":")
    what, pool, tg = parts[0], msg.pool, msg.user.tg_id
    if what == "m":
        await IF.store.start(pool, tg)
        await ask_text(msg, msg.msg_id)
        return
    d = await _draft(msg)
    if d is None:
        await msg.send(T.EXPIRED, edit=msg.msg_id, rule="bot.if.expired")
        return
    if what == "x":
        await IF.store.drop(pool, tg)
        await msg.send(T.CANCELLED, edit=msg.msg_id, rule="bot.if.cancelled")
    elif what == "c" and len(parts) == 2 and d["step"] == "category":
        await IF.store.set_category(pool, tg, parts[1])
        if parts[1] == "player":
            await ask_players(msg, msg.msg_id)
        else:
            await show_groups(msg, msg.msg_id)
    elif what == "b" and d["step"] in ("groups", "players", "confirm"):
        await IF.store.back(pool, tg)
        await ask_category(msg, msg.msg_id)
    elif what == "pl" and d["step"] == "confirm":  # back from the confirmation to the list of players
        await IF.store.set_category(pool, tg, "player")
        await ask_players(msg, msg.msg_id)
    elif d["step"] == "groups":
        await _press_groups(msg, d, what, parts)
    elif d["step"] == "players" and what == "w" and len(parts) == 2:
        await _press_who(msg, parts[1])
    elif what == "s" and d["step"] == "confirm":
        await _send(msg)


async def _press_groups(msg: BotMessage, d: dict[str, Any], what: str, parts: list[str]) -> None:
    pool, tg = msg.pool, msg.user.tg_id
    if what == "a":
        await IF.store.toggle_active(pool, tg)
    elif what == "all":
        await IF.store.toggle_all(pool, tg, await IF.store.groups(pool, msg.services, d["category"], d["active_only"]))
    elif what == "g" and len(parts) == 2 and parts[1].lstrip("-").isdigit():
        await IF.store.toggle_group(pool, tg, int(parts[1]))
    elif what == "pg" and len(parts) == 2 and parts[1].isdigit():
        await IF.store.set_page(pool, tg, int(parts[1]))
    elif what == "s":
        if not set(d["groups"]):
            await msg.send(T.NOTHING_CHOSEN, rule="bot.if.nothing")
            return
        await IF.store.confirm(pool, tg)
        await show_confirm(msg, msg.msg_id)
        return
    else:
        return
    await show_groups(msg, msg.msg_id)


async def _press_who(msg: BotMessage, who: str) -> None:
    if who == "all":
        await IF.store.set_players(msg.pool, msg.user.tg_id, "all", [], [])
    elif who == "vip":
        vips = await IF.players.vip(msg.pool)
        if not vips:
            await msg.send(T.NO_PLAYERS, rule="bot.if.no_players")
            return
        await IF.store.set_players(msg.pool, msg.user.tg_id, "vip", vips, [])
    else:
        return
    await show_confirm(msg, msg.msg_id)


async def _send(msg: BotMessage) -> None:
    number, error = await IF.store.create(msg.pool, msg.services, msg.user.tg_id, msg.bot_id)
    if number is None:
        await msg.send(T.ERROR.format(error=error), rule="bot.if.failed")
        return
    await msg.send(T.QUEUED.format(n=number), edit=msg.msg_id, rule="bot.if.queued")
