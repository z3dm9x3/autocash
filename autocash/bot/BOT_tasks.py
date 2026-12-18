"""Tasks of the cashiers to their managers (D-BOT-8): the card in the task group, its buttons, the presses.

The card (customer 2026-12-16, D-BOT-11): the type of the request (bold) and lines with an emoji and a title - the
kassa, the cashier (@username), the contact of the kassa (@username from the sheet, if any), the text or the date, when
the task was made; after a press - one more line with the status and the manager. Buttons, coloured: «Взять в
работу» (green) / «Отказать» (red) → «Выполнено» (green) / «Отклонено» (red) → none. The cashier is told after a
press by a phrase chosen by chance (BOT_phrases), without the number of the task.

The task group: the group of the role `tasks.group_role` (mgr, `/grole manager <Имя>`, D-RM-31) whose manager is the
manager of the kassa of the cashier (`rm_groups.manager_name` = the code of `orders_cassa.manager`, D-RM-32); none -
the common task group (mgr without a name). The kassa of a cashier - the kassa of the group of his latest issued
requisite.
Data of the buttons: `t:<action>:<task id>`.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from autocash.bot import BOT_users as users
from autocash.bot.BOT_config import BotConfig, TaskKind
from autocash.core import logcard
from autocash.modules.orders.orders_contract import refresh_sheet
from autocash.modules.role_manager.RM_contract import bare, manager_code, manager_codes

if TYPE_CHECKING:
    from autocash.bot.BOT_router import BotMessage

MODULE = "Бот"
PRESS = "t:"
OPEN = ("new", "taken")
# action → (status from, status to, text of the status line)
MOVES: dict[str, tuple[str, str, str]] = {
    "take": ("new", "taken", "status_taken"),
    "refuse": ("new", "refused", "status_refused"),
    "done": ("taken", "done", "status_done"),
    "decline": ("taken", "declined", "status_declined"),
}


def units(text: str) -> int:
    """The length of a text in UTF-16 units (Telegram offsets)."""
    return len(text.encode("utf-16-le")) // 2


def card_key(task_id: int) -> str:
    """The dedup key of the card: its delivered message is found by it."""
    return f"bot:task:{task_id}:card"


def slot_text(cfg: BotConfig, at: datetime) -> str:
    local = at.astimezone(ZoneInfo(cfg.tasks.zone))
    return f"{local:%d.%m} ({cfg.task_texts.weekdays[local.weekday()]}) {local:%H:%M}"


def day_text(cfg: BotConfig, day: date) -> str:
    return f"{day:%d.%m} ({cfg.task_texts.weekdays[day.weekday()]})"


def slot_at(cfg: BotConfig, day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=ZoneInfo(cfg.tasks.zone)).astimezone(UTC)


# ---- the card ------------------------------------------------------------------------------------------------------
def _who(username: str | None, tg_id: int) -> str:
    return f"@{username}" if username else str(tg_id)


def contact_of(raw: Any) -> str | None:
    """The contact of the kassa from the sheet as @username; a link or a text stays as it is; empty - None."""
    value = str(raw or "").strip()
    if not value:
        return None
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", value):
        return "@" + value
    return value


def buttons(cfg: BotConfig, task_id: int, status: str) -> dict[str, Any] | None:
    """The buttons under the card; `style` - the colour (green / red, Telegram layer 220+)."""
    t = cfg.task_texts
    if status == "new":
        return {"inline": [[{"text": t.take, "data": f"{PRESS}take:{task_id}", "style": "success"},
                            {"text": t.refuse, "data": f"{PRESS}refuse:{task_id}", "style": "danger"}]]}
    if status == "taken":
        return {"inline": [[{"text": t.done, "data": f"{PRESS}done:{task_id}", "style": "success"},
                            {"text": t.decline, "data": f"{PRESS}decline:{task_id}", "style": "danger"}]]}
    return None  # a final status: no buttons


async def render(pool: Any, cfg: BotConfig, task_id: int) -> tuple[str, list[dict[str, Any]], Any]:
    """(text, entities, the task row) of the card."""
    r = await pool.fetchrow(
        "SELECT t.*, nullif(c.username, '') AS cashier_name, nullif(m.username, '') AS manager_name, "
        "mm.name AS manager_title, coalesce(t.finished_by, t.taken_by) AS manager_tg FROM bot_tasks t "
        "LEFT JOIN rm_v_users c ON c.tg_id = t.cashier_tg "
        "LEFT JOIN rm_v_users m ON m.tg_id = coalesce(t.finished_by, t.taken_by) "
        "LEFT JOIN rm_v_managers mm ON mm.code = m.manager_code AND m.role = 'manager' WHERE t.id = $1", task_id)
    kind = cfg.tasks.kind(r["kind"])
    title = kind.title if kind is not None else r["kind"]
    t = cfg.task_texts
    # The card is blocks with an empty line between them (customer 2026-12-17, D-BOT-15): the title, the kassa, the
    # task, the time, the state. Every part: (line, the piece to mark, how).
    head = t.card_title.format(kind=title, id=task_id)
    kassa = r["cassa_name"] or t.no_cassa
    cashier = _who(r["cashier_name"], int(r["cashier_tg"]))
    who_lines = [(t.card_kassa.format(v=kassa), kassa, "Bold"),
                 (t.card_cashier.format(v=cashier), "" if cashier.startswith("@") else cashier, "Code")]
    contact = contact_of(r["cassa_contact"])
    if contact is not None:
        who_lines.append((t.card_contact.format(v=contact), "", ""))
    blocks = [[(head, head, "Bold")], who_lines]
    if r["text"]:
        if kind is not None and kind.slot:
            blocks.append([(t.card_when.format(v=r["text"]), r["text"], "Bold")])
        else:
            line = t.card_text.format(v=r["text"])
            blocks.append([(line, line, "Blockquote")])
    created = r["created_at"].astimezone(ZoneInfo(cfg.tasks.zone))
    line = t.card_created.format(v=f"{created:%d.%m %H:%M}")
    blocks.append([(line, line, "Italic")])
    status = r["status"]
    if status != "new" and r["manager_tg"] is not None:
        template = getattr(cfg.task_texts, MOVES_TEXT[status])
        who = r["manager_title"] or _who(r["manager_name"], int(r["manager_tg"]))  # a named manager - his name
        line = template.format(who=who)
        blocks.append([(line, line, "Bold")])
    text, entities = "", []
    for n, block in enumerate(blocks):
        for m, (line, piece, style) in enumerate(block):
            text += ("\n\n" if m == 0 else "\n") if n or m else ""
            if piece:
                entities.append({"_": f"MessageEntity{style}", "offset": units(text + line[:line.rindex(piece)]),
                                 "length": units(piece)})
            text += line
    return text, entities, r


MOVES_TEXT = {to: text for _, to, text in MOVES.values()}


async def card_msg(pool: Any, task_id: int) -> tuple[int, int] | None:
    """(chat, message) of the delivered card, None - not delivered yet."""
    r = await pool.fetchrow("SELECT chat_id, delivered_msg_id FROM outbound_tasks WHERE dedup_key = $1 "
                            "AND status = 'delivered' AND delivered_msg_id IS NOT NULL", card_key(task_id))
    return (int(r["chat_id"]), int(r["delivered_msg_id"])) if r else None


# ---- the kassa of a cashier and the task group ------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Cassa:
    cassa_id: int | None
    name: str | None
    manager: str | None
    contact: str | None = None
    geos: frozenset[str] = frozenset()  # of all his kassas (D-BOT-14)


async def cassa_of(pool: Any, tg_id: int) -> Cassa:
    """The kassa and the manager of a cashier: the Google sheet of the kassas by his TGID (orders_cassa_sheet,
    D-ORDERS-21; cashiers of Polygon too; two kassas - both names); not there - the kassa of the group of his latest
    requisite (orders) and its manager; none known - empty."""
    rows = await pool.fetch("SELECT name, manager, cassa_id, contact, geo FROM orders_v_cassa_sheet "
                            "WHERE cashier_tg = $1 ORDER BY row_no", tg_id)
    if rows:
        names = list(dict.fromkeys(str(r["name"]) for r in rows))
        manager = next((str(r["manager"]).strip() for r in rows if (r["manager"] or "").strip()), None)
        cassa_id = next((int(r["cassa_id"]) for r in rows if r["cassa_id"] is not None), None)
        contact = next((str(r["contact"]).strip() for r in rows if (r["contact"] or "").strip()), None)
        geos = frozenset(str(r["geo"]) for r in rows if r["geo"])
        return Cassa(cassa_id, ", ".join(names), manager, contact, geos)
    r = await pool.fetchrow(
        "SELECT k.cassa_id, orders_cassa_main(k.cassa_id) AS name, c.manager, c.geo FROM orders_v_requisites q "
        "JOIN orders_v_kassas k ON k.chat_id = q.chat_id JOIN orders_v_cassa c ON c.cassa_id = k.cassa_id "
        "WHERE q.cashier_tg = $1 AND k.cassa_id IS NOT NULL ORDER BY q.issued_at DESC LIMIT 1", tg_id)
    if r is None:
        return Cassa(None, None, None)
    return Cassa(int(r["cassa_id"]), r["name"], (r["manager"] or "").strip() or None,
                 geos=frozenset({str(r["geo"])}))


def task_groups(svc: Any, cfg: BotConfig, bot_id: int | None = None) -> dict[int, int]:
    """The task groups where a bot of the pool is: chat → that bot (`bot_id` - only this one)."""
    rt = svc.runtime()
    accounts = svc.accounts()
    found: dict[int, int] = {}
    for chat, (members, _) in sorted(svc.chats().items()):
        if chat >= 0 or rt.group_role(chat) != cfg.tasks.group_role:
            continue
        bots = [a for a in members if (a == bot_id if bot_id is not None else accounts.get(a) == "bot")]
        if bots:
            found[chat] = bots[0]
    return found


async def target(pool: Any, svc: Any, cfg: BotConfig, bot_id: int, manager: str | None) -> int | None:
    """The task group of the manager of the kassa; else the common task group (no name); None - no group."""
    groups = task_groups(svc, cfg, bot_id)
    if not groups:
        return None
    # Any spelling of the manager (Данил, danil, НАстя) is his code of Role Manager (D-RM-32).
    codes = await manager_codes(pool)
    names = {int(r["group_tg_id"]): manager_code(codes, r["manager_name"]) for r in await pool.fetch(
        "SELECT group_tg_id, manager_name FROM rm_v_groups WHERE group_tg_id = ANY($1::bigint[])",
        [bare(c) for c in groups])}
    code = manager_code(codes, manager)
    if code is not None:
        for chat in groups:
            if names.get(bare(chat)) == code:
                return chat
    common = [c for c in groups if not names.get(bare(c))]
    return common[0] if common else None


# ---- making a task ---------------------------------------------------------------------------------------------
async def create(msg: BotMessage, kind: TaskKind, text: str, at: datetime | None) -> int | None:
    """The task and its card; the answer to the cashier. None - no task group (the cashier is told)."""
    pool, cfg, svc = msg.pool, msg.cfg, msg.services
    t = cfg.task_texts
    cassa = await cassa_of(pool, msg.user.tg_id)
    if cassa.name is None and await refresh_sheet(svc):  # the sheet may have got the cashier since the last read
        cassa = await cassa_of(pool, msg.user.tg_id)
    chat = await target(pool, svc, cfg, msg.bot_id, cassa.manager)
    if chat is None:
        await msg.send(t.no_group, rule="bot.task.no_group")
        svc.notify(logcard.card(MODULE, "Нет группы задач менеджера", logcard.NOTICE)
                   .row("кассир", logcard.User(msg.user.tg_id, msg.user.username))
                   .row("касса", cassa.name or "—").row("менеджер кассы", cassa.manager or "—")
                   .row("", "Назначить: /grole manager <Имя> или /grole manager (общая)"),
                   dedup_key=f"bot:task:nogroup:{cassa.manager or ''}")
        return None
    task_id = int(await pool.fetchval(
        "INSERT INTO bot_tasks (kind, cashier_tg, cassa_id, cassa_name, cassa_contact, text, slot_at, chat_id, bot_id) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING id",
        kind.code, msg.user.tg_id, cassa.cassa_id, cassa.name, cassa.contact, text, at, chat, msg.bot_id))
    card, entities, _ = await render(pool, cfg, task_id)
    await msg.send(card, chat_id=chat, entities=entities, markup=buttons(cfg, task_id, "new"), rule="bot.task.card",
                   dedup_key=card_key(task_id))
    await msg.send(t.sent.format(kind=kind.title), rule="bot.task.sent")
    return task_id


# ---- a press in the task group -------------------------------------------------------------------------------------
async def press(pool: Any, cfg: BotConfig, send: Any, chat_id: int, msg_id: int, who: int, data: str,
                notify: Any = None) -> bool:
    """`t:<action>:<id>` under the card of this chat, by a manager / admin / dev of Role Manager; True - the task moved:
    the card is edited, the cashier is told in the bot. Anyone else - nothing (a card in `logs`, once in 10 min)."""
    user = await users.load(pool, who)
    if user.level < users.LEVEL["manager"]:
        if notify is not None:
            notify(logcard.card(MODULE, "Кнопка задачи без прав")
                   .row("кто", logcard.User(who, user.username), logcard.Code(str(who)))
                   .row("роль", user.rm_role or "user").row("группа", logcard.Code(str(chat_id))),
                   dedup_key=f"bot:task:deny:{who}:{int(time.time() // 600)}")
        return False
    try:
        action, raw = data[len(PRESS):].split(":", 1)
        task_id = int(raw)
    except ValueError:
        return False
    move = MOVES.get(action)
    if move is None:
        return False
    src, dst, _ = move
    column = "taken" if dst == "taken" else "finished"
    moved = await pool.fetchval(
        f"UPDATE bot_tasks SET status = $3, {column}_by = $4, {column}_at = now(), updated_at = now() "
        f"WHERE id = $1 AND chat_id = $2 AND status = $5 RETURNING id", task_id, chat_id, dst, who, src)
    if moved is None:
        return False  # pressed twice, or an old card
    text, entities, card = await render(pool, cfg, task_id)
    await send(text, chat_id=chat_id, edit=msg_id, entities=entities, markup=buttons(cfg, task_id, dst),
               rule="bot.task.card.edit", dedup_key=f"{card_key(task_id)}:{dst}")
    # The feedback to the cashier in the bot (customer 2026-12-11).
    row = await pool.fetchrow("SELECT kind, cashier_tg FROM bot_tasks WHERE id = $1", task_id)
    kind = cfg.tasks.kind(row["kind"])
    template = getattr(cfg.task_texts, f"notify_{dst}")
    if isinstance(template, list):  # «взята в работу», «выполнена»: one of the phrases by chance
        template = random.choice(template)
    await send(template.format(kind=kind.title if kind is not None else row["kind"],
                               who=card["manager_title"] or _who(user.username, who)),
               chat_id=int(row["cashier_tg"]), rule="bot.task.notify", dedup_key=f"{card_key(task_id)}:notify:{dst}")
    return True


def tomorrow(cfg: BotConfig, now: datetime | None = None) -> date:
    return ((now or datetime.now(UTC)).astimezone(ZoneInfo(cfg.tasks.zone)) + timedelta(days=1)).date()
