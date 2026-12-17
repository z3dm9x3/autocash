"""The board of a task group (D-BOT-8, D-BOT-11): as the board of failcheck (Cashcard, D-CK-9).

At `tasks.work_from` (07:00 MSK) every day a new board is posted and pinned (`board_every_h` = the length of the shift:
one board a day); the old one is deleted once the new one is delivered - one pinned board. Between the posts the board
is edited when its list changes (not more often than `edit_every_s`); outside the hours - no edits and no new board.
Lines - the open tasks of the group (new and in work), the number, the kassa, the type («Конкурс», «Полигон», all other
- «Вопрос»), how long the task has been open; each a link to its card:

    Задачи (2)
    #56 TestCash Конкурс - 2 дня 15 часов
    #57 MONGI Вопрос - 12 минут
    Итого: 2 · Конкурс 1 · Вопрос 1
    Актуально на 11.12 14:05

«Мои заявки» of a manager (`mine`): the same lines of his tasks.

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
from autocash.modules.role_manager.RM_contract import bare, manager_code, manager_codes

log = logging.getLogger(__name__)
TEXT_LINK = "MessageEntityTextUrl"


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def age(seconds: float) -> str:
    """2 дня 15 часов · 5 часов 12 минут · 12 минут · меньше минуты."""
    days, rest = divmod(max(int(seconds), 0), 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} {plural(days, 'день', 'дня', 'дней')}" + (
            f" {hours} {plural(hours, 'час', 'часа', 'часов')}" if hours else "")
    if hours:
        return f"{hours} {plural(hours, 'час', 'часа', 'часов')}" + (
            f" {minutes} {plural(minutes, 'минута', 'минуты', 'минут')}" if minutes else "")
    return f"{minutes} {plural(minutes, 'минута', 'минуты', 'минут')}" if minutes else "меньше минуты"


def line_of(cfg: BotConfig, r: Any, now: datetime) -> str:
    """`#56 TestCash Конкурс - 2 дня 15 часов`."""
    kind = cfg.tasks.kind(r["kind"])
    return (f"#{r['id']} {r['cassa_name'] or cfg.task_texts.no_cassa} {kind.board if kind is not None else 'Вопрос'}"
            f" - {age((now - r['created_at']).total_seconds())}")


def lines_of(cfg: BotConfig, rows: list[Any], now: datetime, marks: dict[int, str] | None = None
             ) -> tuple[list[str], list[dict[str, Any]], int]:
    """The lines of the tasks, the entities (a link to every card) and the offset after them; `marks` - a tail of a
    line by the number of the task."""
    parts: list[str] = []
    entities: list[dict[str, Any]] = []
    offset = 0
    for r in rows:
        line = line_of(cfg, r, now) + (marks or {}).get(int(r["id"]), "")
        link = T.link(int(r["chat_id"]), r["card_msg"])
        if link:
            entities.append({"_": TEXT_LINK, "offset": offset, "length": T.units(line), "url": link})
        parts.append(line)
        offset += T.units(line) + 1
    return parts, entities, offset


def counts_line(cfg: BotConfig, rows: list[Any]) -> str:
    counts: dict[str, int] = {}
    for r in rows:
        kind = cfg.tasks.kind(r["kind"])
        name = kind.board if kind is not None else "Вопрос"
        counts[name] = counts.get(name, 0) + 1
    return " · ".join([f"Итого: {len(rows)}", *(f"{k} {v}" for k, v in counts.items())])


def text_of(cfg: BotConfig, rows: list[Any], now: datetime) -> tuple[str, list[dict[str, Any]]]:
    zone = ZoneInfo(cfg.tasks.zone)
    head = f"{cfg.tasks.board_title} ({len(rows)})"
    body, entities, _ = lines_of(cfg, rows, now)
    shift = T.units(head) + 1
    for e in entities:
        e["offset"] += shift
    parts = [head, *(body or ["нет"])]
    if rows:
        parts.append(counts_line(cfg, rows))
    parts.append(f"Актуально на {now.astimezone(zone):%d.%m %H:%M}")
    return "\n".join(parts), entities


async def mine(pool: Any, cfg: BotConfig, tg_id: int, level_all: bool) -> tuple[str, list[dict[str, Any]]]:
    """«Мои заявки» of a manager: the open tasks of his named group (the group of his code) and those he took; a
    manager without a code - the tasks of the common group; admin / dev (`level_all`) - all."""
    t = cfg.task_texts
    codes = await manager_codes(pool)
    mine_code = await pool.fetchval("SELECT manager_code FROM rm_v_users WHERE tg_id = $1", tg_id)
    groups = {int(r["group_tg_id"]): manager_code(codes, r["manager_name"]) for r in await pool.fetch(
        "SELECT group_tg_id, manager_name FROM rm_v_groups WHERE role = $1", cfg.tasks.group_role)}
    rows = [r for r in await open_rows(pool, None)
            if level_all or r["taken_by"] == tg_id or groups.get(bare(int(r["chat_id"]))) == (mine_code or None)]
    now = datetime.now(UTC)
    marks = {int(r["id"]): t.mine_yours if r["taken_by"] == tg_id else t.mine_taken if r["status"] == "taken" else ""
             for r in rows}
    head = t.mine_title.format(n=len(rows))
    if not rows:
        return f"{head}\n{t.mine_none}", []
    body, entities, _ = lines_of(cfg, rows, now, marks)
    shift = T.units(head) + 1
    for e in entities:
        e["offset"] += shift
    return "\n".join([head, *body, counts_line(cfg, rows)]), entities


async def open_rows(pool: Any, chat: int | None) -> list[Any]:
    """The open tasks (new and in work) of a group, or of all groups (`chat` None), the oldest first."""
    rows: list[Any] = await pool.fetch(
        "SELECT t.id, t.kind, t.status, t.chat_id, t.cassa_name, t.cashier_tg, t.created_at, t.taken_by, "
        "nullif(u.username, '') AS cashier_name, o.delivered_msg_id AS card_msg FROM bot_tasks t "
        "LEFT JOIN rm_v_users u ON u.tg_id = t.cashier_tg "
        "LEFT JOIN outbound_tasks o ON o.dedup_key = 'bot:task:' || t.id || ':card' AND o.status = 'delivered' "
        "WHERE ($1::bigint IS NULL OR t.chat_id = $1) AND t.status IN ('new', 'taken') "
        "ORDER BY t.created_at, t.id", chat)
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
