"""The card of an appeal of the bot in the groups `botincome` (D-BOT-4): the format of the cards of Autosup 1.0
(`logcard`, as AS_engine.notify) - `[Бот] ❗ Обращение #N — открыто`, the rows игрок / категория / тип кейса /
стадия, then the button, MelID, scamer, and the last row - the text of the player (every message of the appeal; the
card is edited when a new one comes). A closed appeal: the same card, `закрыто` in the title and a row.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from autocash.bot import BOT_users as users
from autocash.core import logcard

if TYPE_CHECKING:
    from autocash.bot.BOT_router import BotMessage

MODULE = "Бот"
MSK = timedelta(hours=3)
TEXT_MAX = 3000  # the row «текст»: the latest part of the messages (Telegram: 4096 characters a message)
_CLOSE_RU = {"player": "игроком", "done": "ботом, решено", "ignored": "игрок не ответил", "back": "«Назад»",
             "menu": "другой пункт меню", "new_question": "новый вопрос", "debug": "отладка"}


def key(appeal_id: int, chat_id: int) -> str:
    """The dedup key of the first send of the card: its delivered message is found by it."""
    return f"bot:card:{appeal_id}:{chat_id}"


def _msk(at: datetime) -> str:
    return (at.astimezone(UTC) + MSK).strftime("%d.%m %H:%M")


async def build(pool: Any, appeal_id: int, bot_id: int, bot_username: str | None) -> logcard.Card:
    a = await pool.fetchrow(
        "SELECT a.*, c.title AS category_title, t.title AS case_title, s.title AS stage_title, "
        "nullif(u.username, '') AS username FROM as1_v_appeals a "
        "LEFT JOIN as1_v_categories c ON c.code = a.category LEFT JOIN as1_v_case_types t ON t.code = a.case_type "
        "LEFT JOIN as1_v_stages s ON s.code = a.stage LEFT JOIN rm_v_users u ON u.tg_id = a.tg_id WHERE a.id = $1",
        appeal_id)
    tg_id = int(a["tg_id"])
    closed = a["status"] == "closed"
    fields = a["fields"]
    if isinstance(fields, str):
        fields = json.loads(fields)
    c = logcard.card(MODULE, f"Обращение #{appeal_id} — {'закрыто' if closed else 'открыто'}",
                     logcard.INFO if closed else logcard.IMPORTANT)
    c.row("игрок", logcard.User(tg_id, a["username"]), " · бот ", logcard.User(bot_id, bot_username))
    c.row("категория", a["category_title"] or a["category"])
    c.row("тип кейса", a["case_title"] or a["case_type"])
    c.row("стадия", logcard.Code(a["stage"]), f" — {a['stage_title']}" if a["stage_title"] else "")
    c.row("кнопка", (fields or {}).get("bot_reason", ""))
    mels = await users.mel_ids(pool, tg_id)
    if mels:
        c.row("MelID", *[logcard.Code(m) for m in mels])
    if await users.is_scamer(pool, tg_id):
        c.row("scamer", "да")
    c.row("открыто", _msk(a["opened_at"]))
    if closed and a["closed_at"] is not None:
        c.row("закрыто", f"{_msk(a['closed_at'])} ({_CLOSE_RU.get(a['close_reason'], a['close_reason'] or '')})")
    texts = [str(r["text"]) for r in await pool.fetch(
        "SELECT text FROM as1_v_messages WHERE appeal_id = $1 AND text <> '' ORDER BY msg_date, msg_id", appeal_id)]
    joined = "\n".join(texts)
    if len(joined) > TEXT_MAX:
        joined = "…" + joined[-TEXT_MAX:]
    c.row("текст", joined or "—")
    return c


async def delivered(pool: Any, appeal_id: int) -> list[tuple[int, int]]:
    """(chat, message) of the cards of the appeal already delivered."""
    rows = await pool.fetch("SELECT chat_id, delivered_msg_id FROM outbound_tasks WHERE dedup_key = ANY($1::text[]) "
                            "AND status = 'delivered' AND delivered_msg_id IS NOT NULL",
                            [key(appeal_id, c) for c in await _chats(pool, appeal_id)])
    return [(int(r["chat_id"]), int(r["delivered_msg_id"])) for r in rows]


async def _chats(pool: Any, appeal_id: int) -> list[int]:
    rows = await pool.fetch("SELECT DISTINCT chat_id FROM outbound_tasks WHERE dedup_key LIKE $1",
                            f"bot:card:{appeal_id}:%")
    return [int(r["chat_id"]) for r in rows]


# ---- sending -------------------------------------------------------------------------------------------------------
def bot_username(msg: BotMessage) -> str | None:
    return msg.services.usernames().get(msg.bot_id) if msg.services is not None else None


def groups(msg: BotMessage) -> list[int]:
    """The groups with the role `card_role` (botincome) where the bot is."""
    svc = msg.services
    rt = svc.runtime()
    return [c for c, (accounts, _) in sorted(svc.chats().items())
            if c < 0 and msg.bot_id in accounts and rt.group_role(c) == msg.cfg.card_role]


async def send(msg: BotMessage, appeal_id: int) -> None:
    """The card of the appeal (the format of Autosup 1.0, D-BOT-4) to every group `botincome` of the bot."""
    chats = groups(msg)
    if not chats:
        msg.services.notify(logcard.card(MODULE, f"Нет группы {msg.cfg.card_role} для карточки обращения",
                                         logcard.NOTICE)
                            .row("обращение", logcard.Code(f"#{appeal_id}"))
                            .row("бот", logcard.Code(str(msg.bot_id))), dedup_key=f"bot:nogroup:{appeal_id}")
        return
    text, entities = (await build(msg.pool, appeal_id, msg.bot_id, bot_username(msg))).render()
    for chat_id in chats:
        await msg.send(text, rule="bot.card", chat_id=chat_id, entities=entities, dedup_key=key(appeal_id, chat_id))


async def refresh(msg: BotMessage, appeal_id: int, why: str) -> None:
    """The delivered cards of the appeal edited: a new message of the player, the close."""
    text, entities = (await build(msg.pool, appeal_id, msg.bot_id, bot_username(msg))).render()
    for chat_id, card_msg in await delivered(msg.pool, appeal_id):
        await msg.send(text, rule="bot.card.edit", chat_id=chat_id, edit=card_msg, entities=entities,
                       dedup_key=f"{key(appeal_id, chat_id)}:{why}")
