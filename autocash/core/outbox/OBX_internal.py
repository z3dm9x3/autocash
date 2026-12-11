"""Internal errors of the Outbox (TZ-09, D-OBX-15): a failure of our own code, not of Telegram and not of the
connection, while a task is routed or sent.

Such an error is an attempt within the common `max_attempts`, with a growing pause; the router never stops for it.
The first error of a send / edit marks the task `simplified`: the next attempt goes without the optional parts
(formatting, buttons, media, reply, pin, chain). Nothing to simplify, the simplified attempt failed too, or the
attempts are over -> the task ends `not_delivered / INTERNAL_ERROR` and its module gets the protocol `outbox.failed`.
"""

from __future__ import annotations

from typing import Any

INTERNAL_ERROR = "INTERNAL_ERROR"
FAILED_PROTOCOL = "outbox.failed"
# Actions that can go without their optional parts: the text stays.
SIMPLIFIABLE = frozenset({"send", "edit"})
# What a simplified send drops (the columns of outbound_tasks and what they make).
DROPPED = ("entities", "markup", "media", "file", "reply_to", "pin_after_send", "chain")


def code(exc: BaseException) -> str:
    return f"INTERNAL:{type(exc).__name__}"


def pause(base_s: float, attempts: int) -> float:
    """The growing pause before the next attempt: base, 2 base, 4 base …"""
    return base_s * 2 ** max(attempts - 1, 0)


def can_simplify(action: str, row: Any) -> bool:
    """A send / edit with a text left after the optional parts are dropped (a media alone has nothing left)."""
    if action not in SIMPLIFIABLE:
        return False
    text = row["text"] if row is not None else None
    return bool(text and str(text).strip())


def dropped(row: Any) -> list[str]:
    """The optional parts this task really has (for the journal: «убрано: …»)."""
    out = []
    if row["entities"] is not None:
        out.append("entities")
    if row["markup"] is not None:
        out.append("markup")
    if row["media_chat_id"] is not None:
        out.append("media")
    if row["file_name"] is not None or row["file_path"] is not None:
        out.append("file")
    if row["reply_to"] is not None:
        out.append("reply_to")
    if row["pin_after_send"]:
        out.append("pin_after_send")
    if row["chain"] is not None:
        out.append("chain")
    return out
