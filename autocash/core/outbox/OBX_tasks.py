"""Outbox tasks: how a module asks the Outbox to write to Telegram (FT-8.4, D-OBX-1).

A module never writes to Telegram itself: it describes a task (`OutboundDraft`) and the Outbox
sends it. Inside event handling the task is inserted in the same transaction as the module's
processing mark, with the unique key "event + rule" (FT-8.3); outside it (protocols, background
work) through `Services.outbox`, with a dedup key of its own.
"""

from __future__ import annotations

import json
import secrets
import uuid
from dataclasses import dataclass, field
from typing import Any

import asyncpg

# Priority of a task: lower goes first. For now every task has the middle priority 5
# (customer, 2026-11-18); the kinds stay for the lifetime of a task (ttl_s) and the API budget.
KINDS = ("command_reply", "client_reply", "notify", "bulk")
DEFAULT_PRIORITY = 5
KIND_PRIORITY = dict.fromkeys(KINDS, DEFAULT_PRIORITY)
# invite (D-OBX-11): add the user target_msg_id (a user id there) to the group chat_id; bound to an account.
# read (D-OBX-12): mark the private dialog chat_id read up to target_msg_id (the account's own message); bound.
# join (D-OBX-25): the account via_account (chat_id is its own id) joins the chat of `text`, an invite link or a
# @username; the marked id of that chat comes back in outbound_tasks.result_chat_id.
ACTIONS = ("send", "pin", "delete", "forward", "edit", "react", "invite", "read", "click", "join")
# Actions that may carry a chain (D-CB-2): they leave a message whose id the next step may answer.
CHAIN_ACTIONS = ("send", "forward")
# Who of the pool writes the task (D-OBX-16): an account of a person, a bot, or either.
SENDERS = ("user", "bot", "any")
# Actions a bot does not do for us: presses of buttons of other bots, reads, invites, joins. A reaction is «any»: a
# bot of the pool in the group takes it first (D-OBX-17).
USER_ACTIONS = ("click", "read", "invite", "join")


def natural_sender(action: str, has_markup: bool) -> str:
    """The sender of a task whose module did not name one and the config has none (D-OBX-16)."""
    if has_markup:
        return "bot"
    return "user" if action in USER_ACTIONS else "any"

_INSERT = """
INSERT INTO outbound_tasks (trace_id, parent_trace_id, dedup_key, module, rule, rule_version, kind, priority,
    chat_id, reply_to, text, random_id, queued_at, expires_at, config_version, dialog_account_id,
    action, pin_msg_id, pin_after_send, target_type, binding, target_msg_id, not_before, delete_after_s,
    prefer_account_id, fwd_chat_id, fwd_msg_id, chain, entities, media_chat_id, media_msg_id, may_resend, read_after,
    file_name, file_text, markup, file_path, sender, media_as_photo, as_human)
VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, now(),
        now() + make_interval(secs => $13::float8), $14, $15, $16, $17, $18, $19, $20, $21,
        CASE WHEN $22::float8 IS NULL THEN NULL ELSE now() + make_interval(secs => $22::float8) END, $23, $24,
        $25, $26, $27::jsonb, $28::jsonb, $29, $30, $31, $32, $33, $34, $35::jsonb, $36, $37, $38, $39)
ON CONFLICT (dedup_key) DO NOTHING
RETURNING id
"""


@dataclass(slots=True)
class OutboundDraft:
    chat_id: int
    text: str
    rule: str
    kind: str = "notify"
    reply_to: int | None = None
    rule_version: str | None = None
    dedup_key: str | None = None
    # The account that must send the task. In a private dialog: the account of that dialog
    # (only it may answer there, FT-9.4). Elsewhere: an account the module names explicitly.
    via_account: int | None = None
    action: str = "send"  # one of ACTIONS
    pin_msg_id: int | None = None  # action pin: the message to pin
    pin_after_send: bool = False  # send, then pin the sent message (a follow-up pin task)
    target_msg_id: int | None = None  # action delete: the message to delete (D-OBX-8)
    not_before_s: float | None = None  # the task is not routed earlier than this many seconds from now
    delete_after_s: float | None = None  # send: delete the sent message this long after delivery
    # Unbound task: the account tried first (delete: the account that sent the message); others may follow.
    prefer_account: int | None = None
    # action forward (D-CB-2): the message `fwd_msg_id` of the chat `fwd_chat_id` is forwarded to `chat_id`.
    # Edit (D-CB-2): `target_msg_id` gets `text`; only the account that sent the message may edit it.
    # A forward with `reply_to` answers that message of `chat_id` (D-AS-9).
    # React (D-OBX-9): the reaction `text` (one emoji) on the message `target_msg_id` of `chat_id`.
    fwd_chat_id: int | None = None
    fwd_msg_id: int | None = None
    # The next steps (D-CB-2): after delivery the first one becomes a task of the SAME account in the SAME chat,
    # carrying the rest; a step with `reply_prev` answers the message this task left. A failed step ends the
    # chain: the later steps are never made. Build the items with `chain_step`.
    chain: list[dict[str, Any]] | None = None
    # send (D-CBC-3): `text` is plain and goes with this formatting as is (custom emoji survive), not markdown.
    # Telethon entity dicts, see autocash.core.telegram.api.RawEvent.entities.
    entities: list[dict[str, Any]] | None = None
    # send (D-CBC-5): the picture / file of the message `media_msg_id` of `media_chat_id` goes with `text` as its
    # caption. Only an account that sees that message can send it: bind the task (via_account).
    media_chat_id: int | None = None
    media_msg_id: int | None = None
    # D-OBX-21: a picture posted as a file goes as a photo (read and uploaded again); a photo goes as it is.
    media_as_photo: bool = False
    # edit (D-FC-3): when the sender can not edit for long (`outbox.edit_resend_after_s`) or the message is gone,
    # the Outbox sends `text` as a new message from another account and deletes the old message. The task then
    # ends with the new message and its account: read them from outbound_tasks (delivered_msg_id, account_id).
    # `pin_after_send` on such an edit (D-FC-6): the message sent anew is pinned, as the old one was.
    may_resend: bool = False
    # D-OBX-12: a send / forward to a private dialog that, delivered, marks the dialog read up to itself (the
    # messages of the other side written after it stay unread) - a task of its own, the lowest priority.
    read_after: bool = False
    ttl_s: float | None = None  # shorter life than the kind's TTL (D-AS-39: a stale reply is not sent)
    # send (D-SS-13): the message is a text document `file_name` with the content `file_text` (UTF-8), `text` is
    # its caption (up to 1024 characters). Only a text file; a chain step does not carry it.
    file_name: str | None = None
    file_text: str | None = None
    # send (D-SVS-1): the message is the file at this absolute path of the machine, sent as a document with its own
    # name; `text` is its caption. Bind the task to the account (via_account).
    file_path: str | None = None
    # send (D-BOT-2): buttons of a bot account - {"inline": [[{"text", "data"} or {"text", "url"}]]},
    # {"keyboard": [["text"]]} or
    # {"remove": true} (the reply keyboard is taken away). Bind the task to the bot (via_account).
    markup: dict[str, Any] | None = None
    # D-OBX-16: who of the pool writes it - "user", "bot" or "any"; None - `outbox.sender` of the config, else the
    # natural rule (`natural_sender`: buttons - a bot, react / click / read / invite - an account, else any). A
    # private dialog is always answered by its own account; a bound task (via_account) must be of this kind.
    sender: str | None = None
    # D-OBX-23: a send that Autocash itself takes as typed by a person from `via_account` (the test drive in cbc): the
    # text is not marked as own (origin human) and, delivered, comes to the Gateway from its sender too (the echo).
    # Only a bound send without buttons and a chain.
    as_human: bool = False
    priority: int = DEFAULT_PRIORITY
    # Generated before sending and stored with the task (invariant 3).
    random_id: int = field(default_factory=lambda: secrets.randbits(63) or 1)
    trace_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    @property
    def binding(self) -> str:
        if self.via_account is None:
            return "none"
        return "dialog" if self.chat_id > 0 else "explicit"


# The fields of a draft a chain step keeps; chat and account come from the task before it (D-CB-2).
_STEP_FIELDS = ("text", "rule", "kind", "action", "fwd_chat_id", "fwd_msg_id", "dedup_key", "delete_after_s",
                "priority", "entities", "media_chat_id", "media_msg_id", "sender",
                "media_as_photo")


def chain_step(draft: OutboundDraft, *, reply_prev: bool) -> dict[str, Any]:
    """One item of `OutboundDraft.chain`: the draft without chat and account, and whether it answers the
    message of the step before it."""
    if draft.action not in CHAIN_ACTIONS:
        raise ValueError(f"a chain step can not be {draft.action!r}")
    if draft.as_human:
        raise ValueError("a chain step can not go as a person")
    return {**{name: getattr(draft, name) for name in _STEP_FIELDS}, "reply_prev": reply_prev}


def next_step(chain: list[dict[str, Any]], chat_id: int, account_id: int, prev_msg_id: int) -> OutboundDraft:
    """The task of the first step of a chain, after the step before it left `prev_msg_id` (D-CB-2)."""
    head, rest = dict(chain[0]), chain[1:]
    reply_prev = bool(head.pop("reply_prev", False))
    return OutboundDraft(chat_id=chat_id, via_account=account_id, reply_to=prev_msg_id if reply_prev else None,
                         chain=rest or None, **{k: v for k, v in head.items() if k in _STEP_FIELDS})


async def insert_outbound(
    conn: asyncpg.Connection,
    draft: OutboundDraft,
    *,
    parent_trace_id: str | None,
    module: str | None,
    ttl_s: float,
    config_version: str,
) -> int | None:
    """Insert the task; returns its id, or None when the same task (dedup key) exists."""
    if draft.kind not in KINDS:
        raise ValueError(f"unknown outbound kind {draft.kind!r}")
    if draft.action not in ACTIONS:
        raise ValueError(f"unknown outbound action {draft.action!r}")
    if draft.action == "pin" and draft.pin_msg_id is None:
        raise ValueError("an outbound pin needs pin_msg_id")
    if draft.action == "delete" and draft.target_msg_id is None:
        raise ValueError("an outbound delete needs target_msg_id")
    if draft.action == "forward" and (draft.fwd_chat_id is None or draft.fwd_msg_id is None):
        raise ValueError("an outbound forward needs fwd_chat_id and fwd_msg_id")
    if draft.action == "edit" and (draft.target_msg_id is None or not draft.text or draft.via_account is None):
        raise ValueError("an outbound edit needs target_msg_id, text and via_account (the sender)")
    if draft.action == "read" and (draft.target_msg_id is None or draft.via_account is None):
        raise ValueError("an outbound read needs target_msg_id (up to which) and via_account (who reads)")
    if draft.action == "invite" and (draft.target_msg_id is None or draft.via_account is None):
        raise ValueError("an outbound invite needs target_msg_id (the user) and via_account (who adds)")
    if draft.action == "join" and (not draft.text or draft.via_account is None or draft.chat_id != draft.via_account):
        raise ValueError("an outbound join needs text (a link or a @username) and via_account, whose id is chat_id")
    if draft.action == "click" and (draft.target_msg_id is None or not draft.text or draft.via_account is None):
        raise ValueError("an outbound click needs target_msg_id, text (the data of the button) and via_account")
    if draft.action == "react" and (draft.target_msg_id is None or not draft.text):
        raise ValueError("an outbound react needs target_msg_id and text (the emoji)")
    if draft.entities is not None and draft.action not in ("send", "edit"):
        raise ValueError("entities go with a send or an edit only")
    if draft.media_chat_id is not None and draft.action != "send":
        raise ValueError("media goes with a send only")
    if (draft.file_name is None) != (draft.file_text is None):
        raise ValueError("a file needs file_name and file_text together")
    if draft.file_name is not None and (draft.action != "send" or draft.media_chat_id is not None
                                        or draft.entities is not None):
        raise ValueError("a file goes with a plain send only")
    if draft.file_path is not None and (draft.action != "send" or draft.file_name is not None
                                        or draft.media_chat_id is not None or draft.entities is not None
                                        or draft.via_account is None):
        raise ValueError("a file from the disk goes with a plain send bound to an account")
    if draft.sender is not None and draft.sender not in SENDERS:
        raise ValueError(f"unknown outbound sender {draft.sender!r}")
    if draft.markup is not None and (draft.action not in ("send", "edit") or draft.sender not in (None, "bot")
                                     or (draft.action == "edit" and (draft.may_resend or draft.via_account is None))
                                     or (draft.chat_id > 0 and draft.via_account is None)):
        raise ValueError("buttons go with a send of a bot (bound or sender bot) or an edit bound to the bot")
    if draft.may_resend and draft.action != "edit":
        raise ValueError("only an edit may be resent")
    if (draft.media_chat_id is None) != (draft.media_msg_id is None) or (
            draft.media_chat_id is not None and draft.via_account is None):
        raise ValueError("a send with media needs media_chat_id, media_msg_id and via_account")
    if draft.chain and (draft.action not in CHAIN_ACTIONS or draft.via_account is None):
        raise ValueError("a chain needs a send or a forward bound to an account")
    if draft.as_human and (draft.action != "send" or draft.via_account is None or draft.chain
                           or draft.markup is not None):
        raise ValueError("as_human goes with a send bound to an account, without a chain and buttons")
    dedup = draft.dedup_key or f"{parent_trace_id}:{module}:{draft.rule}"
    # A task that waits for its time lives that much longer (its TTL counts from not_before).
    if draft.ttl_s is not None:
        ttl_s = min(ttl_s, draft.ttl_s)
    ttl_s += draft.not_before_s or 0.0
    task_id: int | None = await conn.fetchval(
        _INSERT, draft.trace_id, parent_trace_id, dedup, module, draft.rule, draft.rule_version, draft.kind,
        draft.priority, draft.chat_id, draft.reply_to, draft.text, draft.random_id, ttl_s,
        config_version, draft.via_account, draft.action, draft.pin_msg_id, draft.pin_after_send,
        "user" if draft.chat_id > 0 else "group", draft.binding, draft.target_msg_id, draft.not_before_s,
        draft.delete_after_s, draft.prefer_account, draft.fwd_chat_id, draft.fwd_msg_id,
        json.dumps(draft.chain, ensure_ascii=False) if draft.chain else None,
        json.dumps(draft.entities, ensure_ascii=False) if draft.entities is not None else None,
        draft.media_chat_id, draft.media_msg_id, draft.may_resend, draft.read_after,
        draft.file_name, draft.file_text,
        json.dumps(draft.markup, ensure_ascii=False) if draft.markup is not None else None, draft.file_path,
        draft.sender, draft.media_as_photo, draft.as_human,
    )
    return task_id
