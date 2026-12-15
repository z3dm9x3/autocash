"""The board of a task group (D-BOT-8): as the board of sup (Cashcard, D-CK-11), the types are the types of the tasks.

From `tasks.work_from` every `tasks.board_every_h` hours before `tasks.work_to` (MSK) a new board is posted and pinned;
the old one is deleted once the new one is delivered - one pinned board. Between the posts the board is edited when its
list changes (not more often than `edit_every_s`); outside the hours - no edits. Lines - the open tasks of the group
(new and in work), each a link to its card:

    Задачи (2)
    1. Палпи · Запись на полигон · @cashier — 3 ч 5 мин
    2. MONGI · Другая задача · @cashier2 — 12 мин · в работе
    Итого: 2 · Запись на полигон 1 · Другая задача 1
    Актуально на 11.12 14:05

Depends on the pure functions of Cashcard (CK_text: the slots of the day, the working hours, the durations, links).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from autocash.bot import BOT_tasks as tasks
from autocash.bot.BOT_config import BotConfig
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.cashcard import CK_contract as T

log = logging.getLogger(__name__)
TEXT_LINK = "MessageEntityTextUrl"


def text_of(cfg: BotConfig, rows: list[Any], now: datetime) -> tuple[str, list[dict[str, Any]]]:
    zone = ZoneInfo(cfg.tasks.zone)
    head = f"{cfg.tasks.board_title} ({len(rows)})"
    parts, entities, offset = [head], [], T.units(head) + 1
    if not rows:
        parts.append("нет")
    counts: dict[str, int] = {}
    for n, r in enumerate(rows, 1):
        kind = cfg.tasks.kind(r["kind"])
        title = kind.title if kind is not None else r["kind"]
        counts[title] = counts.get(title, 0) + 1
        who = f"@{r['cashier_name']}" if r["cashier_name"] else str(r["cashier_tg"])
        line = (f"{n}. {r['cassa_name'] or cfg.task_texts.no_cassa} · {title} · {who} — "
                f"{T.duration((now - r['created_at']).total_seconds())}"
                + (" · в работе" if r["status"] == "taken" else ""))
        link = T.link(int(r["chat_id"]), r["card_msg"])
        if link:
            entities.append({"_": TEXT_LINK, "offset": offset, "length": T.units(line), "url": link})
        parts.append(line)
        offset += T.units(line) + 1
    if rows:
        parts.append(" · ".join([f"Итого: {len(rows)}", *(f"{k} {v}" for k, v in counts.items())]))
    parts.append(f"Актуально на {now.astimezone(zone):%d.%m %H:%M}")
    return "\n".join(parts), entities


async def open_rows(pool: Any, chat: int) -> list[Any]:
    rows: list[Any] = await pool.fetch(
        "SELECT t.id, t.kind, t.status, t.chat_id, t.cassa_name, t.cashier_tg, t.created_at, "
        "nullif(u.username, '') AS cashier_name, o.delivered_msg_id AS card_msg FROM bot_tasks t "
        "LEFT JOIN rm_v_users u ON u.tg_id = t.cashier_tg "
        "LEFT JOIN outbound_tasks o ON o.dedup_key = 'bot:task:' || t.id || ':card' AND o.status = 'delivered' "
        "WHERE t.chat_id = $1 AND t.status IN ('new', 'taken') ORDER BY t.created_at, t.id", chat)
    return rows


async def tick(svc: Any, cfg: BotConfig, outbox: Any) -> None:
    """One pass over the task groups: the slot board, its edits, the deletion of the old one."""
    pool = svc.db.pool
    t = cfg.tasks
    zone = ZoneInfo(t.zone)
    now = datetime.now(UTC)
    slot = T.slot_now(now, t.work_from, t.work_to, t.board_every_h, zone)
    working = T.working(now, t.work_from, t.work_to, zone)
    for chat, bot_id in tasks.task_groups(svc, cfg).items():
        if slot is not None:
            await pool.execute("INSERT INTO bot_boards (chat_id, day, slot) VALUES ($1, $2, $3) "
                               "ON CONFLICT (chat_id, day, slot) DO NOTHING", chat, slot[0], slot[1])
        await _locate(pool, chat)
        latest = await pool.fetchrow("SELECT * FROM bot_boards WHERE chat_id = $1 AND delete_task IS NULL "
                                     "ORDER BY day DESC, slot DESC LIMIT 1", chat)
        if latest is None:
            continue
        if working:
            await _show(pool, cfg, outbox, dict(latest), bot_id, now)
        if latest["msg_id"] is None:
            continue  # the old board goes once the new one is there
        for old in await pool.fetch("SELECT id, msg_id FROM bot_boards WHERE chat_id = $1 AND id <> $2 "
                                    "AND delete_task IS NULL AND msg_id IS NOT NULL", chat, latest["id"]):
            task = await outbox(OutboundDraft(chat_id=chat, text="", rule="bot.board.delete", action="delete",
                                              target_msg_id=int(old["msg_id"]), via_account=bot_id, sender="bot",
                                              priority=6,
                                              dedup_key=f"bot:board:{old['id']}:delete"))
            await pool.execute("UPDATE bot_boards SET delete_task = $2 WHERE id = $1", old["id"], task or 0)


async def _locate(pool: Any, chat: int) -> None:
    """The message of a delivered board; a send that failed is made again."""
    for r in await pool.fetch(
            "SELECT b.id, b.msg_id, o.status, o.delivered_msg_id, o.action FROM bot_boards b "
            "JOIN outbound_tasks o ON o.id = b.task_id WHERE b.chat_id = $1 AND b.delete_task IS NULL "
            "AND o.finished_at IS NOT NULL AND b.msg_id IS DISTINCT FROM o.delivered_msg_id", chat):
        if r["status"] == "delivered" and r["delivered_msg_id"] is not None:
            await pool.execute("UPDATE bot_boards SET msg_id = $2 WHERE id = $1", r["id"], r["delivered_msg_id"])
        elif r["action"] == "send" and r["msg_id"] is None:
            await pool.execute("UPDATE bot_boards SET task_id = NULL, attempt = attempt + 1, plain = NULL "
                               "WHERE id = $1", r["id"])
        else:
            await pool.execute("UPDATE bot_boards SET plain = NULL WHERE id = $1", r["id"])


async def _show(pool: Any, cfg: BotConfig, outbox: Any, board: dict[str, Any], bot_id: int, now: datetime) -> None:
    if board["task_id"] is not None and await pool.fetchval(
            "SELECT finished_at IS NULL FROM outbound_tasks WHERE id = $1", board["task_id"]):
        return  # its task is on the way
    chat = int(board["chat_id"])
    rows = await open_rows(pool, chat)
    # The time and the ages change every minute: compare the list, not the text.
    key = json.dumps([[r["id"], r["status"], r["card_msg"]] for r in rows])
    if board["plain"] == key:
        return
    text, entities = text_of(cfg, rows, now)
    if board["task_id"] is None:
        draft = OutboundDraft(chat_id=chat, text=text, entities=entities or None, rule="bot.board",
                              via_account=bot_id, sender="bot", pin_after_send=True, priority=6,
                              dedup_key=f"bot:board:{board['id']}:{board['attempt']}")
        edits = 0
    else:
        if board["msg_id"] is None:
            return
        if board["queued_at"] is not None and (now - board["queued_at"]).total_seconds() < cfg.tasks.edit_every_s:
            return
        draft = OutboundDraft(chat_id=chat, text=text, entities=entities or None, rule="bot.board.edit",
                              action="edit", target_msg_id=int(board["msg_id"]), via_account=bot_id,
                              sender="bot", priority=6,
                              dedup_key=f"bot:board:{board['id']}:edit:{board['edits'] + 1}")
        edits = 1
    task = await outbox(draft)
    await pool.execute("UPDATE bot_boards SET task_id = $2, plain = $3, queued_at = now(), edits = edits + $4 "
                       "WHERE id = $1", board["id"], task, key, edits)
