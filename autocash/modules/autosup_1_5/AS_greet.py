"""AS: when a message to the player starts with a greeting (AS_readme.md, D-AS-12; customer 2026-12-01).

A greeting goes only with the first message of the day (MSK) the account writes to the player, or after
`greeting_idle_hours` (5) without any message of the account in the dialog - Autosup's, the away reply, QuickKast's,
an operator's typed by hand: every message of the account counts, sent or queued. The texts of Autosup carry no
greeting: it is put as its own first line of the message. A forward (the card of a withdrawal, a receipt) that
needs one is preceded by the greeting alone; a reaction never greets.

The greeting: one of `greetings` at random; «{daypart}» is «Доброе утро!» (05-12 MSK), «Добрый день!» (12-17),
«Добрый вечер!» (17-23). At night there is no daypart greeting yet (the away reply answers then): «Здравствуйте!».
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")
DEFAULT = "Здравствуйте!"
DAYPARTS = ((5, 12, "Доброе утро!"), (12, 17, "Добрый день!"), (17, 23, "Добрый вечер!"))


def daypart(at: datetime) -> str:
    hour = at.astimezone(MSK).hour
    return next((text for start, end, text in DAYPARTS if start <= hour < end), DEFAULT)


def pick(at: datetime, greetings: list[str]) -> str:
    choice = random.choice(greetings) if greetings else DEFAULT
    return choice.replace("{daypart}", daypart(at)).strip() or DEFAULT


def needed(last: datetime | None, at: datetime, idle_hours: float) -> bool:
    """The first message of the day (MSK), or the dialog was idle `idle_hours`."""
    if last is None:
        return True
    if last.astimezone(MSK).date() != at.astimezone(MSK).date():
        return True
    return at - last >= timedelta(hours=idle_hours)


async def last_out(db: Any, tg_id: int, account_id: int) -> datetime | None:
    """The last message of the account in the dialog: written (any, also by hand) or queued in the Outbox."""
    written = await db.fetchval(
        "SELECT max(msg_date) FROM messages WHERE chat_id = $1 AND account_id = $2 AND sender_id = $2 "
        "AND event = 'new'", tg_id, account_id)
    queued = await db.fetchval(
        "SELECT max(coalesce(not_before, queued_at)) FROM outbound_tasks WHERE chat_id = $1 "
        "AND dialog_account_id = $2 AND action IN ('send', 'forward') "
        "AND status NOT IN ('not_delivered', 'expired', 'cancelled')", tg_id, account_id)
    found = [d for d in (written, queued) if d is not None]
    return max(found) if found else None
