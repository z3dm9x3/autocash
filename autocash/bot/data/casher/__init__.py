"""The flow of the role `casher` (D-BOT-7, D-BOT-8): casher and casher_polygon of Role Manager (BOT_users.FROM_RM).

Any message → the menu of tasks (`tasks.kinds`: Записаться на полигон / Создать конкурс / Другая задача). A kind:
- with `slot` (Запись на полигон) → the date (the next `days` days from tomorrow) → the hour (`hours_from`…`hours_to`)
  in the same message; the date and hour are the text of the card;
- with `ask_text` → «Напишите текст задачи…» (+ «Отмена»): the next message of the cashier is the text of the task.
Then the task goes to the task group of his manager (BOT_tasks). Data of the buttons: `c:k:<kind>`,
`c:d:<kind>:<YYYY-MM-DD>`, `c:h:<kind>:<YYYY-MM-DD>:<hour>`, `c:m` (the menu), `c:x` (cancel).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from autocash.bot import BOT_tasks as tasks
from autocash.bot.BOT_config import TaskKind
from autocash.bot.BOT_router import BotMessage, is_start
from autocash.modules.orders.orders_contract import refresh_sheet

PRESS = "c:"


def is_polygon(msg: BotMessage) -> bool:
    """A cashier of Polygon by Role Manager; an admin / dev looking as casher (/bot role casher) sees the plain one."""
    return msg.user.view_role is None and msg.user.rm_role == "casher_polygon"


async def handle(msg: BotMessage) -> None:
    if msg.data is not None:
        await press(msg, msg.data)
        return
    draft = await msg.pool.fetchrow("SELECT kind, slot_at FROM bot_task_drafts WHERE tg_id = $1", msg.user.tg_id)
    kind = msg.cfg.tasks.kind(draft["kind"]) if draft is not None else None
    text = msg.text.strip()
    if kind is not None and text and not is_start(text):
        await msg.pool.execute("DELETE FROM bot_task_drafts WHERE tg_id = $1", msg.user.tg_id)
        if draft["slot_at"] is not None:
            text = f"{tasks.slot_text(msg.cfg, draft['slot_at'])}\n{text}"
        await tasks.create(msg, kind, text, draft["slot_at"])
        return
    await menu(msg)


# ---- the steps -----------------------------------------------------------------------------------------------------
def _row(*buttons: tuple[str, str]) -> list[dict[str, str]]:
    return [{"text": text, "data": data} for text, data in buttons]


async def kinds_of(msg: BotMessage) -> list[TaskKind]:
    """The kinds this cashier has: a kind with a `geo` - only for a kassa of that geo (D-BOT-14). An admin / dev who
    looks as casher (/bot role casher) has no kassa and sees all."""
    kinds = msg.cfg.tasks.kinds
    if msg.user.view_role is not None:
        return list(kinds)
    cassa = await tasks.cassa_of(msg.pool, msg.user.tg_id)
    if cassa.name is None and await refresh_sheet(msg.services):  # not in the sheet as it was read last
        cassa = await tasks.cassa_of(msg.pool, msg.user.tg_id)
    return [k for k in kinds if not k.geo or k.geo in cassa.geos]


async def menu(msg: BotMessage, edit: int | None = None) -> None:
    await msg.pool.execute("DELETE FROM bot_task_drafts WHERE tg_id = $1", msg.user.tg_id)
    rows = [_row((k.button, f"{PRESS}k:{k.code}")) for k in await kinds_of(msg)]
    await msg.send(msg.cfg.task_texts.menu, markup={"inline": rows}, edit=edit, rule="bot.casher.menu")


def days(msg: BotMessage) -> list[date]:
    first = tasks.tomorrow(msg.cfg, msg.at)
    return [first + timedelta(days=n) for n in range(msg.cfg.tasks.days)]


async def ask_date(msg: BotMessage, kind: TaskKind) -> None:
    t = msg.cfg.task_texts
    rows = [_row((tasks.day_text(msg.cfg, d), f"{PRESS}d:{kind.code}:{d.isoformat()}")) for d in days(msg)]
    rows.append(_row((t.back, f"{PRESS}m")))
    await msg.send(t.date, markup={"inline": rows}, edit=msg.msg_id, rule="bot.casher.date")


async def ask_hour(msg: BotMessage, kind: TaskKind, day: date) -> None:
    t, cfg = msg.cfg.task_texts, msg.cfg.tasks
    hours = [(f"{h:02d}:00", f"{PRESS}h:{kind.code}:{day.isoformat()}:{h}")
             for h in range(cfg.hours_from, cfg.hours_to + 1)]
    rows = [_row(*hours[i:i + 4]) for i in range(0, len(hours), 4)]
    rows.append(_row((t.back, f"{PRESS}k:{kind.code}")))
    await msg.send(t.time.format(date=tasks.day_text(msg.cfg, day)), markup={"inline": rows}, edit=msg.msg_id,
                   rule="bot.casher.time")


async def ask_text(msg: BotMessage, kind: TaskKind, slot: Any = None) -> None:
    await msg.pool.execute(
        "INSERT INTO bot_task_drafts (tg_id, kind, slot_at) VALUES ($1, $2, $3) ON CONFLICT (tg_id) DO UPDATE "
        "SET kind = EXCLUDED.kind, slot_at = EXCLUDED.slot_at, updated_at = now()", msg.user.tg_id, kind.code, slot)
    t = msg.cfg.task_texts
    await msg.send(t.ask_text.format(kind=kind.title), markup={"inline": [_row((t.cancel, f"{PRESS}x"))]},
                   edit=msg.msg_id, rule="bot.casher.ask_text")


async def press(msg: BotMessage, data: str) -> None:
    if not data.startswith(PRESS):
        return
    parts = data[len(PRESS):].split(":")
    if parts[0] == "m":
        await menu(msg, edit=msg.msg_id)
        return
    if parts[0] == "x":
        await msg.pool.execute("DELETE FROM bot_task_drafts WHERE tg_id = $1", msg.user.tg_id)
        await msg.send(msg.cfg.task_texts.cancelled, edit=msg.msg_id, rule="bot.casher.cancelled")
        return
    kind = msg.cfg.tasks.kind(parts[1]) if len(parts) > 1 else None
    if kind is None:
        return
    if kind.geo and kind not in await kinds_of(msg):
        await menu(msg, edit=msg.msg_id)  # an old button, or not for his geo
        return
    if parts[0] == "k":
        if kind.slot:
            await ask_date(msg, kind)
        elif kind.ask_text:
            await ask_text(msg, kind)
        else:
            await tasks.create(msg, kind, "", None)
        return
    try:
        day = date.fromisoformat(parts[2])
    except (IndexError, ValueError):
        return
    if day not in days(msg):
        await ask_date(msg, kind)  # an old button: the dates of today
        return
    if parts[0] == "d":
        await ask_hour(msg, kind, day)
        return
    if parts[0] != "h" or len(parts) < 4 or not parts[3].isdigit():
        return
    hour = int(parts[3])
    if not msg.cfg.tasks.hours_from <= hour <= msg.cfg.tasks.hours_to:
        return
    at = tasks.slot_at(msg.cfg, day, hour)
    if kind.ask_text:
        await ask_text(msg, kind, at)
        return
    # The choice is the task: the message with the buttons becomes the choice, the card goes to the manager.
    await msg.send(f"{kind.title}: {tasks.slot_text(msg.cfg, at)}", edit=msg.msg_id, rule="bot.casher.chosen")
    await tasks.create(msg, kind, tasks.slot_text(msg.cfg, at), at)
