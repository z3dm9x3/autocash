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
from datetime import UTC, date, datetime, time, timedelta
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
_DOMAIN = re.compile(r"^(?:[\w-]+\.)+[^\W\d_]{2,}(?::\d+)?(?:[/?#]\S*)?$")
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


def links_of(text: str) -> tuple[bool, str | None, list[dict[str, str]]]:
    """The answer to «Пришлите ссылку» (D-BOT-17): (it is an answer, the link, the links by emoji). A line is
    «👀 link.com» (an emoji once) or a link with no emoji (one at most); «-» - no links."""
    ok, link = link_of(text)
    if ok:
        return True, link, []
    link = None
    by_emoji: list[dict[str, str]] = []
    for line in filter(None, map(str.strip, text.splitlines())):
        head = C.links_by_emoji.leading(line)
        url = _url_of(head[1] if head is not None else line)
        if url is None:
            return False, None, []
        if head is None:
            if link is not None:
                return False, None, []
            link = url
            continue
        if any(C.links_by_emoji.bracket_of(x["e"]) == C.links_by_emoji.bracket_of(head[0]) for x in by_emoji):
            return False, None, []
        by_emoji.append({"e": head[0], "url": url})
    return link is not None or bool(by_emoji), link, by_emoji


def _url_of(text: str) -> str | None:
    """A link; «link.com» with no https:// is one here."""
    ok, link = link_of(text)
    if ok:
        return link
    return f"https://{text}" if _DOMAIN.match(text) else None


# What an emoji is made of: the pictures, the joiner, the variation, the tones, the flags; a keycap («1️⃣») goes first
_KEYCAP = re.compile("[0-9#*]\ufe0f?\u20e3")
_EMOJI = re.compile("[\u00a9\u00ae\u200d\u203c\u2049\u2122\u2139\u2190-\u2bff\u3030\u303d\u3297\u3299\ufe0f"
                    "\U0001f000-\U0001faff\U000e0020-\U000e007f]")


def emoji_of(text: str, entities: list[dict[str, Any]]) -> list[int] | None:
    """The custom emoji of a message that is made of emoji only ([] - they are all usual ones); None - it has something
    else (D-CBC-24). The offsets are UTF-16."""
    raw, ids = bytearray(text.encode("utf-16-le")), []
    for e in entities:
        if e.get("_") == "MessageEntityCustomEmoji":
            ids.append(int(e["document_id"]))
            at, end = int(e["offset"]) * 2, (int(e["offset"]) + int(e["length"])) * 2
            raw[at:end] = " ".encode("utf-16-le") * int(e["length"])
    rest = _EMOJI.sub("", _KEYCAP.sub("", raw.decode("utf-16-le", "replace")))
    return list(dict.fromkeys(ids)) if text.strip() and not rest.strip() else None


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


# ---- Content 3.0: dates, times, the schedule in words (D-BOT-12) --------------------------------------------------
_DATE = re.compile(r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{2}|\d{4}))?$")
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
          "ноября", "декабря"]
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
WEEKDAYS_ACC = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]
EVERY = ["Каждый", "Каждый", "Каждую", "Каждый", "Каждую", "Каждую", "Каждое"]


def dates_of(text: str, today: date) -> list[date] | None:
    """«dd.mm», «dd.mm.yy», «dd.mm.yyyy», several by commas or spaces; no year - this year if the date is still to
    come, else the next one (customer 2026-12-17). None - something is not a date (or a date that is gone)."""
    parts = [p for p in re.split(r"[,;\s]+", text.strip()) if p]
    if not parts:
        return None
    out: list[date] = []
    for part in parts:
        m = _DATE.match(part)
        if m is None:
            return None
        day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
        try:
            if year is None:
                found = date(today.year, month, day)
                if found < today:
                    found = date(today.year + 1, month, day)
            else:
                found = date(int(year) + (2000 if len(year) == 2 else 0), month, day)
        except ValueError:
            return None
        if found < today:
            return None
        if found not in out:
            out.append(found)
    return sorted(out)


def clocks_of(text: str) -> list[str] | None:
    """«15», «9:30», several by commas or spaces → ["09:30", "15:00"]; None - something is not a time."""
    parts = [p for p in re.split(r"[,;\s]+", text.strip()) if p]
    found = [clock_of(p) for p in parts]
    if not found or any(c is None for c in found):
        return None
    return sorted({c for c in found if c is not None})


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " и " + items[-1]


def _day(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} ({WEEKDAYS[d.weekday()]})"


def when_text(freq: str, dates: list[date], days: list[int], clocks: list[str]) -> str:
    """The schedule in words (customer 2026-12-17): «Однократно, 16 декабря (среда) в 12:00 и 17:00», «Каждую
    пятницу, в 15:00», «Каждую субботу и воскресенье, в 12:00, 15:00 и 19:00», «20 декабря (суббота) и 8 января
    (четверг), в 12:30 и 12:34», «Каждый день, в 10:00 и 19:00»."""
    times = _join(list(clocks))
    if freq == "once":
        if len(dates) == 1:
            return f"Однократно, {_day(dates[0])} в {times}"
        return f"{_join([_day(d) for d in dates])}, в {times}"
    if freq == "week":
        ordered = sorted(days)
        return f"{EVERY[ordered[0]]} {_join([WEEKDAYS_ACC[d] for d in ordered])}, в {times}"
    return f"Каждый день, в {times}"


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
async def board_text(pool: Any, cfg: BotConfig, v4: bool = False) -> str:
    if v4:
        return _board4(await C.content_runs(pool), cfg)
    t, zone = cfg.content.texts, ZoneInfo(cfg.content.timezone)
    runs = await C.content_runs(pool)
    lines = [f"{t.board_title} ({len(runs)})"]
    if not runs:
        lines.append(t.board_empty)
    for r in runs:
        line = (f"№{r.run_id} · {r.target} · {r.schedule} · ⏭ {r.run_at.astimezone(zone):%d.%m %H:%M}"
                + (" · ⏸" if r.paused else "") + (" · 🖼" if r.picture else "")
                + (f" · «{r.first_line}»" if r.first_line else ""))
        if sum(len(x) + 1 for x in lines) + len(line) > LIMIT:
            lines.append("…")
            break
        lines.append(line)
    if runs:
        lines.append(t.board_hint)
    return "\n".join(lines)


def _board4(runs: list[C.ContentRun], cfg: BotConfig) -> str:
    """Content 4.0: the number and the name; a mailing without a name (3.0, «Один раз») - where, when and its text."""
    t, zone = cfg.content.texts, ZoneInfo(cfg.content.timezone)
    lines = [f"{t.board4_title} ({len(runs)})"]
    for r in runs:
        when = r.schedule if r.regular else f"{r.run_at.astimezone(zone):%d.%m %H:%M}"
        name = r.name or f"{r.target} · {when}" + (f" · «{r.first_line}»" if r.first_line else "")
        line = f"№{r.run_id} · {name}" + (" ⏸" if r.paused else "")
        if sum(len(x) + 1 for x in lines) + len(line) > LIMIT - len(t.board4_hint):
            lines.append("…")
            break
        lines.append(line)
    return "\n".join([*lines, t.board4_hint if runs else t.board_empty])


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
    text = await board_text(pool, cfg, C.is_v4(svc))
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
