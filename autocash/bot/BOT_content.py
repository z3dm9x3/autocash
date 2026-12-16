"""«⭐ Content» of the role manager (D-BOT-10): the parts that are not the steps of the dialog.

- the raw text of a message to the bot (`bot_inbox`, written by the express hook): a mailing keeps its formatting;
- the list of the mailings (`CBC_contract.content_runs`), pinned in the dialog of every user who made one or asked for
  it and in the work group cbc; edited when it changes (`tick`, the periodic of the module);
- «N отмена»: CBC takes the mailing off (`CBC_contract.cancel`).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from autocash.bot.BOT_config import BotConfig
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.modules.combinator.CBC import CBC_contract as C

log = logging.getLogger(__name__)
CANCEL = re.compile(r"^\s*[№#]?\s*(\d+)\s+отмена\s*$", re.IGNORECASE)
_CLOCK = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*$")
_LINK = re.compile(r"^(?:https?://\S+|t\.me/\S+|@[A-Za-z]\w{3,})$", re.IGNORECASE)
LIMIT = 4000  # the list in one message of Telegram
INBOX_KEEP = timedelta(days=7)


# ---- what the user typed -----------------------------------------------------------------------------------------
def clock_of(text: str) -> str | None:
    """«15», «9:30» → «15:00», «09:30»; None - not a time."""
    m = _CLOCK.match(text)
    if m is None:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    return f"{hour:02d}:{minute:02d}" if hour <= 23 and minute <= 59 else None


def link_of(text: str) -> tuple[bool, str | None]:
    """(it is an answer, the link): «-» - no link; https://…, t.me/…, @name - a link; else (False, None)."""
    text = text.strip()
    if text in ("-", "—", "–"):
        return True, None
    if not _LINK.match(text):
        return False, None
    if text.startswith("@"):
        return True, f"https://t.me/{text[1:]}"
    return True, text if text.lower().startswith("http") else f"https://{text}"


def source_of(text: str, media_type: str | None) -> tuple[str, str | None]:
    """What the user sent to «Добавить источник» (customer 2026-12-16): a file - a picture; digits and spaces or @name -
    an address (a TGID, a bot); a link - a link; else a text. Returns (kind, the address or the link)."""
    if media_type:
        return "pic", None
    address = C.address_of(text)
    if address is not None:
        return "address", address
    ok, link = link_of(text)
    if ok and link:
        return "link", link
    return "text", None


def once_date(clock: str, now: datetime, tz: str) -> tuple[datetime, bool]:
    """The moment of a once mailing at `clock`: today, or tomorrow if today's is gone (True)."""
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    at = datetime.combine(local.date(), time(int(clock[:2]), int(clock[3:])), zone)
    if at <= local:
        return at + timedelta(days=1), True
    return at, False


# ---- the raw text (the express hook of the module) -----------------------------------------------------------------
async def store_raw(pool: Any, ev: RawEvent) -> None:
    try:
        await pool.execute(
            "INSERT INTO bot_inbox (chat_id, msg_id, plain, entities, media_type) VALUES ($1, $2, $3, $4::jsonb, $5) "
            "ON CONFLICT DO NOTHING", ev.chat_id, ev.msg_id, ev.plain if ev.plain is not None else ev.text,
            json.dumps(list(ev.entities or []), ensure_ascii=False), ev.media_type)
    except Exception:
        log.exception("bot: the raw text of %s/%s is not stored", ev.chat_id, ev.msg_id)


async def raw_text(pool: Any, chat_id: int, msg_id: int, text: str) -> tuple[str, list[dict[str, Any]]]:
    """The text of a message with its formatting; without a raw copy - the text of the pipeline, no formatting."""
    row = await pool.fetchrow("SELECT plain, entities FROM bot_inbox WHERE chat_id = $1 AND msg_id = $2",
                              chat_id, msg_id)
    if row is None:
        return text, []
    entities = json.loads(row["entities"]) if isinstance(row["entities"], str) else row["entities"]
    return row["plain"], list(entities or [])


# ---- the list ----------------------------------------------------------------------------------------------------
async def board_text(pool: Any, cfg: BotConfig) -> str:
    t, zone = cfg.content.texts, ZoneInfo(cfg.content.timezone)
    runs = await C.content_runs(pool)
    lines = [f"{t.board_title} ({len(runs)})"]
    if not runs:
        lines.append(t.board_empty)
    for r in runs:
        line = (f"№{r.run_id} · {r.target} · {r.schedule} · ⏭ {r.run_at.astimezone(zone):%d.%m %H:%M}"
                + (" · 🖼" if r.picture else "") + (f" · «{r.first_line}»" if r.first_line else ""))
        if sum(len(x) + 1 for x in lines) + len(line) > LIMIT:
            lines.append("…")
            break
        lines.append(line)
    if runs:
        lines.append(t.board_hint)
    return "\n".join(lines)


async def watch(pool: Any, chat_id: int) -> None:
    """The dialog gets the pinned list (from the next tick)."""
    await pool.execute("INSERT INTO bot_content_boards (chat_id) VALUES ($1) ON CONFLICT DO NOTHING", chat_id)


def work_group(svc: Any, cfg: BotConfig) -> int | None:
    """The work group of CB Content (role cbc) the pool is in."""
    rt = svc.runtime()
    for chat in sorted(svc.chats()):
        if chat < 0 and rt.group_role(chat) == cfg.content.group_role:
            return int(chat)
    return None


async def tick(svc: Any, cfg: BotConfig, outbox: Any, bot_id: int | None) -> None:
    """The pinned lists: posted once and pinned, then edited when the list changes; a list whose message failed
    (deleted, the dialog blocked) is posted again."""
    pool = svc.db.pool
    group = work_group(svc, cfg)
    if group is not None:
        await watch(pool, group)
    await pool.execute("DELETE FROM bot_inbox WHERE received_at < $1", datetime.now(UTC) - INBOX_KEEP)
    boards = await pool.fetch("SELECT * FROM bot_content_boards ORDER BY chat_id")
    if not boards:
        return
    text = await board_text(pool, cfg)
    for b in map(dict, boards):
        chat = int(b["chat_id"])
        if b["task_id"] is not None:
            task = await pool.fetchrow("SELECT status, finished_at, delivered_msg_id, account_id, action "
                                       "FROM outbound_tasks WHERE id = $1", b["task_id"])
            if task is not None and task["finished_at"] is None:
                continue  # on its way
            if task is not None and task["status"] == "delivered":
                if task["action"] == "send" and task["delivered_msg_id"] is not None:
                    await pool.execute("UPDATE bot_content_boards SET msg_id = $2, account_id = $3, task_id = NULL "
                                       "WHERE chat_id = $1", chat, task["delivered_msg_id"], task["account_id"])
                    b["msg_id"], b["account_id"] = task["delivered_msg_id"], task["account_id"]
                else:
                    await pool.execute("UPDATE bot_content_boards SET task_id = NULL WHERE chat_id = $1", chat)
            else:  # failed: a new message
                await pool.execute("UPDATE bot_content_boards SET task_id = NULL, msg_id = NULL, plain = NULL, "
                                   "attempt = attempt + 1 WHERE chat_id = $1", chat)
                b["msg_id"], b["plain"], b["attempt"] = None, None, b["attempt"] + 1
        if b["plain"] == text:
            continue
        if b["msg_id"] is None:
            if b["attempt"] > 3:
                continue  # the chat does not take it: not every tick
            via = bot_id if chat > 0 else None
            draft = OutboundDraft(chat_id=chat, text=text, rule="bot.content.board", kind="notify", via_account=via,
                                  sender="bot", pin_after_send=True, priority=6,
                                  dedup_key=f"bot:content:board:{chat}:{b['attempt']}:{b['created_at'].timestamp():.0f}")
            edits = 0
        else:
            draft = OutboundDraft(chat_id=chat, text=text, rule="bot.content.board.edit", kind="notify",
                                  action="edit", target_msg_id=int(b["msg_id"]), via_account=int(b["account_id"]),
                                  sender="bot", priority=6,
                                  dedup_key=f"bot:content:board:{chat}:{b['msg_id']}:edit:{b['edits'] + 1}")
            edits = 1
        task_id = await outbox(draft) or await pool.fetchval("SELECT id FROM outbound_tasks WHERE dedup_key = $1",
                                                             draft.dedup_key)
        await pool.execute("UPDATE bot_content_boards SET task_id = $2, plain = $3, edits = edits + $4 "
                           "WHERE chat_id = $1", chat, task_id, text, edits)


async def cancel(pool: Any, cfg: BotConfig, run_id: int, author: int) -> str:
    t = cfg.content.texts
    result = await C.cancel(pool, run_id, author)
    return {"ok": t.cancel_ok, "missing": t.cancel_missing, "closed": t.cancel_closed}[result].format(n=run_id)
