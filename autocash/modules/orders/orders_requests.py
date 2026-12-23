"""orders: requests to players (customer 2026-12-18, D-ORDERS-28; orders_readme.md «Реквесты»).

A person of the staff (casher and higher) answers a message of an order (a deposit or a withdrawal) in its group with
a phrase that has a request word: «видео», «выписка», «чек», «почта», «разделение чека», «реквизиты» (aliases in the
config). `capture` (the live path, no Telegram) writes a row per type into orders_requests; a repeat of a type still
active changes nothing.

The watchdog (`tick`, the periodic of orders; all its state in the table) sends the player the template:
  * the bot, at the start, besides: the author of the order ever wrote to a bot of the pool (no effect on the rest);
  * Autosup: for the author of the order, then the other TGIDs of the same player - every user account of the pool that
    got a DM from that TGID in the last 24 h, the latest dialog first; the template in that DM (AS contract), then
    `wait_s` for it to be delivered; not delivered - the task is cancelled (never goes late) and the next one is tried;
  * Informator: none of them fits or all failed - the template once into the group info and `/send_to_user <author>`
    (IF contract); not delivered in `wait_s` - the request failed.
Sent: status `waiting`, 🕊 on the answered message by the account that saw the answer (`seen_by`), its other reactions
kept. The 🕊 taken away from that message closes the request (`on_reaction`): status `done`.

The switch `/rq on|off` (D-ORDERS-29, the registry of the core D-CORE-1), off by default: off - no capture and the
watchdog sends nothing (the rows stay). On - only orders first seen (their earliest stored message) at or after the
moment it was last turned on; the author must be a human of the staff, never a bot or an account of the pool.

`/rq <type> <number>` (D-ORDERS-30, `ask`): a request by hand on any order found by orders_search; it is `manual` - sent
with the switch off too. The 🕊 goes on the card of the order by an account that has it (`card_of`); no such account -
the request is closed (`done`) as soon as it is sent.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import re2
from pydantic import BaseModel

from autocash.core import logcard
from autocash.core.directory import STAFF
from autocash.core.logcard import Code, Msg, User
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.record import MessageRecord
from autocash.core.telegram.api import RawEvent
from autocash.modules.autosup_1_0 import AS_contract
from autocash.modules.informator import IF_contract
from autocash.modules.orders.orders_search import Order

log = logging.getLogger(__name__)

MODULE = "Orders"  # the name of the module on the cards of logs
TYPES = ("video", "statement", "receipt", "mail", "split_receipt", "requisites")
NAMES = {"video": "видео", "statement": "выписка", "receipt": "чек", "mail": "почта",
         "split_receipt": "разделение чека", "requisites": "реквизиты"}
ACTIVE = ("requested", "sending", "waiting")
SWITCH = "rq"  # /rq on | off in the registry of the core (D-CORE-1, D-ORDERS-29): off by default
STATUS_TEXT = {"requested": "новый", "sending": "отправка", "waiting": "ожидание", "done": "закрыт",
               "failed": "не отправлен"}
INFO = "info"
VS16 = "️"  # the variation selector: «🕊️» and «🕊» are one reaction


class RequestsConfig(BaseModel):
    enabled: bool = True
    # Words of a type (whole words, lower case, ё = е); a longer one wins where they overlap.
    aliases: dict[str, list[str]] = {
        "video": ["видео", "видос", "видеозапись"],
        "statement": ["выписка"],
        "receipt": ["чек"],
        "mail": ["почта"],
        "split_receipt": ["разделение чека", "разделить чек"],
        "requisites": ["реквизиты"],
    }
    templates: dict[str, str] = {t: f"реквест {n}" for t, n in NAMES.items()}
    wait_s: float = 300.0  # a channel delivers in this time, else the next one
    dm_hours: float = 24.0  # an account fits when it got a DM from the TGID in this time
    priority: int = 6
    reaction: str = "🕊"


# ---- the words ---------------------------------------------------------------------------------------------------
def normalize(text: str) -> str:
    return " ".join(text.lower().replace("ё", "е").split())


@lru_cache(maxsize=8)
def _matcher(pairs: tuple[tuple[str, str], ...]) -> Any:
    alts = sorted({w for w, _ in pairs}, key=lambda w: (-len(w), w))
    if not alts:
        return None
    body = "|".join(re2.escape(w) for w in alts)
    return re2.compile(r"(?:^|[^\p{L}\p{N}_])(" + body + r")(?:[^\p{L}\p{N}_]|$)")


def _pairs(aliases: dict[str, list[str]]) -> tuple[tuple[str, str], ...]:
    out: dict[str, str] = {}
    for kind in TYPES:
        for word in aliases.get(kind, []):
            w = normalize(word)
            if w and w not in out:
                out[w] = kind
    return tuple(sorted(out.items()))


def match(text: str, aliases: dict[str, list[str]]) -> list[str]:
    """The types the phrase asks for, in the order of their first word; each once."""
    pairs = _pairs(aliases)
    rx = _matcher(pairs)
    if rx is None or not text:
        return []
    word = dict(pairs)
    norm, found, pos = normalize(text), [], 0
    while pos <= len(norm):
        m = rx.search(norm, pos)
        if m is None:
            break
        kind = word[m.group(1)]
        if kind not in found:
            found.append(kind)
        pos = m.end(1)
    return found


def command(args: list[str], aliases: dict[str, list[str]]) -> tuple[str, list[str]] | None:
    """«/rq <type> <rest>» or «/rq <rest> <type>»: (type, rest); None - no type at either end or nothing besides it."""
    word = dict(_pairs(aliases))
    for size in range(len(args) - 1, 0, -1):  # the longest words first: «разделение чека»
        for head, rest in ((args[:size], args[size:]), (args[-size:], args[:-size])):
            kind = word.get(normalize(" ".join(head)))
            if kind is not None:
                return kind, rest
    return None


def wants(record: MessageRecord, cfg: RequestsConfig) -> bool:
    """A live new answer in a group with a request word (the role and the order are looked at in `capture`)."""
    return (cfg.enabled and record.chat_id < 0 and record.reply_to is not None and record.event == "new"
            and record.source == "live" and record.origin == "external" and bool(match(record.text, cfg.aliases)))


# ---- the capture -------------------------------------------------------------------------------------------------
async def order_of(db: Any, chat_id: int, msg_id: int) -> tuple[str, str, int | None, datetime] | None:
    """(kind, order id, TGID of the author, first seen) of a message of an order; None - not a message of an order.
    First seen: the earliest stored message of the order (a deposit: every message of its Deposit ID; a withdrawal:
    the card and its main twin, D-ORDERS-19)."""
    row = await db.fetchrow(
        "SELECT m.deposit_id, coalesce(d.tg_id, m.tg_id) AS tg_id, (SELECT min(x.message_date) FROM "
        "orders_deposit_messages x WHERE x.deposit_id = m.deposit_id) AS first FROM orders_deposit_messages m "
        "LEFT JOIN orders_deposits d ON d.deposit_id = m.deposit_id WHERE m.chat_id = $1 AND m.msg_id = $2",
        chat_id, msg_id)
    if row is not None and row["deposit_id"] is not None:
        return "dep", str(row["deposit_id"]), row["tg_id"], row["first"]
    row = await db.fetchrow(
        "SELECT w.tg_id, orders_ww_main(w.chat_id, w.msg_id) AS main, w.message_date FROM orders_withdrawals w "
        "WHERE w.chat_id = $1 AND w.msg_id = $2", chat_id, msg_id)
    if row is not None:
        first = await db.fetchval("SELECT min(message_date) FROM orders_withdrawals WHERE chat_id = $1 "
                                  "AND msg_id = ANY($2::bigint[])", chat_id, [msg_id, int(row["main"])])
        return "ww", f"{chat_id}:{row['main']}", row["tg_id"], first or row["message_date"]
    return None


def human(svc: Any, rec: MessageRecord, bots: set[int]) -> bool:
    """Not a bot (Telegram's flag, the RM mark `is_bot`, the bots of the kassas - the platform bot 7185799444 - and
    `defaults.senders`), not an account of the pool (D-ORDERS-29): «Реквизиты успешно отправлены…» of the bot is
    never a request."""
    sender = rec.sender_id
    if sender is None or sender <= 0 or rec.sender_role == "bot":
        return False
    rt = svc.runtime()
    if sender in bots or sender in rt.directory.bots or sender in rt.config.defaults.senders:
        return False
    return sender not in svc.accounts() and sender not in svc.usernames()


async def capture(svc: Any, rec: MessageRecord, ctx: Any, cfg: RequestsConfig,
                  bots: frozenset[int] | set[int] = frozenset()) -> list[int]:
    """The answer of a person of the staff to a message of an order: a request per type. Others - nothing, no logs.
    Only while /rq is on and only for an order first seen since it was turned on (D-ORDERS-29)."""
    since = svc.switches.since(SWITCH) if svc.switches.is_on(SWITCH) else None
    if since is None or rec.reply_to is None or rec.sender_id is None:
        return []
    if svc.runtime().directory.user_role(rec.sender_id) not in STAFF or not human(svc, rec, set(bots)):
        return []
    types = match(rec.text, cfg.aliases)
    if not types:
        return []
    found = await order_of(svc.db.pool, rec.chat_id, rec.reply_to)
    if found is None:
        return []
    kind, order, author, first = found
    if first is None or first < since:
        return []  # an order of before /rq on: silently nothing
    at = datetime.fromtimestamp(rec.msg_date, UTC)
    made: list[tuple[int, str]] = []
    async with ctx.tx() as conn:
        for t in types:
            rid = await conn.fetchval(
                "INSERT INTO orders_requests (kind, order_id, type, requested_at, requested_by, chat_id, msg_id, "
                "seen_by, tg_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) ON CONFLICT DO NOTHING RETURNING id",
                kind, order, t, at, rec.sender_id, rec.chat_id, rec.reply_to, rec.account_id, author)
            if rid is not None:
                made.append((int(rid), t))
    if ctx.tx_state != "committed":
        return []
    for rid, t in made:
        announce(svc, rid, t, kind, order, rec.sender_id, rec.chat_id, rec.reply_to)
    return [rid for rid, _ in made]


def announce(svc: Any, rid: int, kind: str, side: str, order: str, who: int, chat_id: int, msg_id: int) -> None:
    """The card of a new request in logs."""
    svc.notify(logcard.card(MODULE, f"Реквест {NAMES[kind]}", logcard.NOTICE)
               .row("заявка", _order_text(side, order))
               .row("кто", User(who))
               .row("сообщение", Msg("сообщение", chat_id, msg_id)),
               dedup_key=f"orq:{rid}:new")


async def card_of(svc: Any, order: Order) -> tuple[int, int | None]:
    """(message, account): the card of the order as an account of the pool sees it, the 🕊 goes there. A basic group
    numbers its messages per account, so the account is the one that got that very message (its number and its date);
    none - (the card, None). In a supergroup any member will do."""
    users = {a for a, k in svc.accounts().items() if k == "user"}
    members = [a for a in (svc.chats().get(order.chat_id) or ([], None))[0] if a in users]
    if str(order.chat_id).startswith("-100"):
        return order.msg_id, (min(members) if members else None)
    if not members:
        return order.msg_id, None
    cards = ("SELECT chat_id, msg_id, message_date FROM orders_deposit_messages WHERE deposit_id = $1::text::bigint "
             "AND chat_id = $2 AND kind IN ('request', 'receipt')" if order.kind == "dep" else
             "SELECT chat_id, msg_id, message_date FROM orders_withdrawals WHERE chat_id = $2 "
             "AND orders_ww_main(chat_id, msg_id) = $1::text::bigint AND message_date = "
             "(SELECT message_date FROM orders_withdrawals WHERE chat_id = $2 AND msg_id = $1::text::bigint)")
    row = await svc.db.pool.fetchrow(
        f"SELECT c.msg_id, m.account_id FROM ({cards}) c JOIN messages m ON m.chat_id = c.chat_id "
        "AND m.msg_id = c.msg_id AND m.msg_date = c.message_date AND m.account_id = ANY($3::bigint[]) "
        "ORDER BY c.message_date DESC, m.account_id LIMIT 1",
        order.number if order.kind == "dep" else str(order.msg_id), order.chat_id, members)
    return (int(row["msg_id"]), int(row["account_id"])) if row is not None else (order.msg_id, None)


async def ask(svc: Any, conn: Any, order: Order, kind: str, who: int, card: tuple[int, int | None]) -> tuple[int, str]:
    """A request by hand, in the transaction of the command: (its id, "new" | "taken" | the status of the active one).
    An active one not sent yet becomes `manual` ("taken"): with /rq off it would lie there."""
    msg, seen_by = card
    rid = await conn.fetchval(
        "INSERT INTO orders_requests (kind, order_id, type, requested_by, chat_id, msg_id, seen_by, tg_id, manual) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, true) ON CONFLICT DO NOTHING RETURNING id",
        order.kind, order.order_id, kind, who, order.chat_id, msg, seen_by, order.tg_id)
    if rid is not None:
        return int(rid), "new"
    row = await conn.fetchrow(
        "SELECT id, status, manual FROM orders_requests WHERE kind = $1 AND order_id = $2 AND type = $3 "
        "AND status IN ('requested', 'sending', 'waiting') FOR UPDATE", order.kind, order.order_id, kind)
    if row is None:
        raise RuntimeError("the active request was closed at this moment")  # the queue repeats the command
    if row["status"] != "waiting" and not row["manual"]:
        await conn.execute("UPDATE orders_requests SET manual = true WHERE id = $1", row["id"])
        return int(row["id"]), "taken"
    return int(row["id"]), str(row["status"])


def _order_text(kind: str, order: str) -> Any:
    if kind == "dep":
        return Code(order)
    chat, msg = order.split(":")
    return Msg(f"вывод {msg}", int(chat), int(msg))


# ---- the watchdog ------------------------------------------------------------------------------------------------
async def tick(svc: Any, cfg: RequestsConfig, *, manual_only: bool = False) -> None:
    """One pass over the requests being sent, then the 🕊 of the sent ones. `manual_only`: /rq is off - only the
    requests of «/rq <type> <number>» go."""
    pool = svc.db.pool
    for row in await pool.fetch("SELECT * FROM orders_requests WHERE status IN ('requested', 'sending') "
                                "AND (manual OR NOT $1) ORDER BY id", manual_only):
        try:
            await _step(svc, cfg, dict(row))
        except Exception as exc:
            log.exception("orders: the request %s", row["id"])
            svc.error("orders.requests", exc=exc, details=f"реквест {row['id']}")
    # The 🕊 is on the message once its task is delivered (the Outbox checks it): from then its loss closes the request.
    await pool.execute(
        "UPDATE orders_requests r SET dove_at = t.finished_at FROM outbound_tasks t "
        "WHERE r.status = 'waiting' AND r.dove_at IS NULL AND t.dedup_key = 'orq:' || r.id || ':dove' "
        "AND t.status = 'delivered'")


def _tried(row: dict[str, Any]) -> list[str]:
    raw = row["tried"]
    return list(json.loads(raw) if isinstance(raw, str) else raw or [])


async def _step(svc: Any, cfg: RequestsConfig, r: dict[str, Any]) -> None:
    pool = svc.db.pool
    text = cfg.templates.get(r["type"]) or f"реквест {NAMES[r['type']]}"
    if r["status"] == "requested":
        await pool.execute("UPDATE orders_requests SET status = 'sending' WHERE id = $1 AND status = 'requested'",
                           r["id"])
        r["status"] = "sending"
    if r["bot"] is None:
        r["bot"] = await _bot(svc, cfg, r, text)
        await pool.execute("UPDATE orders_requests SET bot = $2 WHERE id = $1", r["id"], r["bot"])
    if r["try_key"] is not None:
        if r["try_via"] == INFO:
            state = await IF_contract.send_to_user(svc, r["try_key"], int(r["try_to"]), text,
                                                   priority=cfg.priority)
            if state == IF_contract.DELIVERED:
                await _success(svc, cfg, r, INFO, int(r["try_to"]))
                return
            if state == IF_contract.PENDING:
                if not await _late(pool, r, cfg) or not await IF_contract.cancel_send(pool, r["try_key"]):
                    return
                state = "failed: не доставлено за отведённое время"
            await _failed(svc, r, state.removeprefix("failed: "))
            return
        task = await AS_contract.template_state(pool, r["try_key"])
        if task is None:  # the try was written, the task not made (a stop in between): made now, once
            await AS_contract.send_template(svc, int(r["try_to"]), int(r["try_via"].split(":")[1]), text,
                                            r["try_key"], priority=cfg.priority)
            return
        if task["finished_at"] is None:
            if not await _late(pool, r, cfg) or not await AS_contract.cancel_template(pool, r["try_key"]):
                return  # waits; a task being sent now is waited for (it is never sent twice)
        elif task["status"] == "delivered":
            await _success(svc, cfg, r, str(r["try_via"]), int(r["try_to"]))
            return
    await _next(svc, cfg, r, text)


async def _late(pool: Any, r: dict[str, Any], cfg: RequestsConfig) -> bool:
    return bool(await pool.fetchval("SELECT now() - $1::timestamptz > make_interval(secs => $2::float8)",
                                    r["try_at"], cfg.wait_s))


async def _next(svc: Any, cfg: RequestsConfig, r: dict[str, Any], text: str) -> None:
    """The next channel not tried yet: the accounts of the pool by the TGIDs of the player, then Informator."""
    pool = svc.db.pool
    tried = _tried(r)
    for tg in await targets(pool, r["tg_id"]):
        for account in await accounts_of(svc, tg, cfg.dm_hours):
            label = f"as:{account}:{tg}"
            if label in tried:
                continue
            key = f"orq:{r['id']}:{account}" + ("" if tg == r["tg_id"] else f":{tg}")
            await _try(pool, r, f"as:{account}", key, tg, label)
            await AS_contract.send_template(svc, tg, account, text, key, priority=cfg.priority)
            return
    if INFO not in tried and r["tg_id"] is not None:
        key = f"orq:{r['id']}:info"
        await _try(pool, r, INFO, key, int(r["tg_id"]), INFO)
        state = await IF_contract.send_to_user(svc, key, int(r["tg_id"]), text, priority=cfg.priority)
        if state.startswith("failed"):
            await _failed(svc, r, state.removeprefix("failed: "), tried=[*tried, INFO])
        return
    await _failed(svc, r, "нет TGID автора заявки" if r["tg_id"] is None else "все каналы не доставили",
                  tried=tried)


async def _try(pool: Any, r: dict[str, Any], via: str, key: str, tg: int, label: str) -> None:
    await pool.execute(
        "UPDATE orders_requests SET try_via = $2, try_key = $3, try_to = $4, try_at = now(), "
        "tried = tried || to_jsonb($5::text) WHERE id = $1", r["id"], via, key, tg, label)


async def targets(pool: Any, author: int | None) -> list[int]:
    """The author of the order, then the other TGIDs of the same player (active links: no staff ones), by number."""
    if author is None:
        return []
    rows = await pool.fetch(
        "SELECT DISTINCT o.value::bigint AS tg FROM players_v_nodes n "
        "JOIN players_v_nodes o ON o.player_id = n.player_id AND o.kind = 'tg' "
        "WHERE n.kind = 'tg' AND n.value = $1 AND o.value <> $1 AND o.value ~ '^[0-9]+$' "
        "AND EXISTS (SELECT 1 FROM players_v_links l WHERE l.tg_id = o.value::bigint AND l.state = 'active') "
        "ORDER BY 1", str(author))
    return [int(author), *(int(r["tg"]) for r in rows)]


async def accounts_of(svc: Any, tg: int, hours: float) -> list[int]:
    """User accounts of the pool that got a DM from `tg` in the last `hours`, the latest one first."""
    users = sorted(a for a, kind in svc.accounts().items() if kind == "user")
    if not users:
        return []
    rows = await svc.db.pool.fetch(
        "SELECT account_id, max(msg_date) AS at FROM messages WHERE chat_id = $1 AND sender_id = $1 "
        "AND event = 'new' AND account_id = ANY($2::bigint[]) AND msg_date > now() - make_interval(secs => $3::float8) "
        "GROUP BY account_id ORDER BY at DESC, account_id", tg, users, hours * 3600)
    return [int(r["account_id"]) for r in rows]


async def _bot(svc: Any, cfg: RequestsConfig, r: dict[str, Any], text: str) -> bool:
    """The bot leg: the template from the bot the author ever wrote to. Its result counts for nothing."""
    bots = sorted(a for a, kind in svc.accounts().items() if kind == "bot")
    if r["tg_id"] is None or not bots or svc.outbox is None:
        return False
    bot = await svc.db.pool.fetchval(
        "SELECT account_id FROM messages WHERE chat_id = $1 AND sender_id = $1 AND account_id = ANY($2::bigint[]) "
        "ORDER BY msg_date DESC LIMIT 1", r["tg_id"], bots)
    if bot is None:
        return False
    await svc.outbox(OutboundDraft(chat_id=int(r["tg_id"]), text=text, rule="orders.request.bot", kind="notify",
                                   via_account=int(bot), sender="bot", priority=cfg.priority,
                                   dedup_key=f"orq:{r['id']}:bot"), "orders")
    return True


async def _success(svc: Any, cfg: RequestsConfig, r: dict[str, Any], via: str, to: int) -> None:
    done = await svc.db.pool.fetchval(
        "UPDATE orders_requests SET status = CASE WHEN seen_by IS NULL THEN 'done' ELSE 'waiting' END, "
        "closed_at = CASE WHEN seen_by IS NULL THEN now() END, sent_via = $2, sent_to = $3, sent_at = now(), "
        "try_key = NULL WHERE id = $1 AND status = 'sending' RETURNING id", r["id"], via, to)
    if done is None:
        return
    if svc.outbox is not None and r["seen_by"] is not None:
        await svc.outbox(OutboundDraft(
            chat_id=int(r["chat_id"]), text=cfg.reaction, rule="orders.request.dove", kind="notify", action="react",
            target_msg_id=int(r["msg_id"]), via_account=int(r["seen_by"]), priority=cfg.priority,
            dedup_key=f"orq:{r['id']}:dove"), "orders")
    channel: Any = "Informator" if via == INFO else ["аккаунт ", Code(via.split(":")[1])]
    card = (logcard.card(MODULE, "Реквест отправлен", logcard.SUCCESS)
            .row("реквест", f"{NAMES[r['type']]} · ", _order_text(r["kind"], r["order_id"])))
    card.row("канал", *(channel if isinstance(channel, list) else [channel]))
    card.row("кому", User(to)).row("бот", "да" if r["bot"] else "нет")
    if r["seen_by"] is None:
        card.row("🕊", "не поставить: карточки нет у аккаунтов пула, реквест закрыт")
    svc.notify(card, dedup_key=f"orq:{r['id']}:sent")


async def _failed(svc: Any, r: dict[str, Any], why: str, tried: list[str] | None = None) -> None:
    done = await svc.db.pool.fetchval(
        "UPDATE orders_requests SET status = 'failed', note = $2, try_key = NULL WHERE id = $1 "
        "AND status IN ('requested', 'sending') RETURNING tried", r["id"], why)
    if done is None:
        return
    seen = tried if tried is not None else list(json.loads(done) if isinstance(done, str) else done or [])
    svc.notify(logcard.card(MODULE, "Реквест не отправлен", logcard.FAIL)
               .row("реквест", f"{NAMES[r['type']]} · ", _order_text(r["kind"], r["order_id"]))
               .row("кому", User(int(r["tg_id"])) if r["tg_id"] is not None else "—")
               .row("пробовали", ", ".join(_label(t) for t in seen) or "ничего")
               .row("почему", why)
               .row("бот", "да" if r["bot"] else "нет"),
               dedup_key=f"orq:{r['id']}:failed")


def _label(tried: str) -> str:
    if tried == INFO:
        return "Informator"
    _, account, tg = tried.split(":")
    return f"аккаунт {account} → {tg}"


# ---- the closing -------------------------------------------------------------------------------------------------
def _dove(emoji: str, reaction: str) -> bool:
    return emoji.replace(VS16, "") == reaction.replace(VS16, "")


async def on_reaction(svc: Any, ev: RawEvent, cfg: RequestsConfig) -> int:
    """A reaction event on a message with a sent request: the 🕊 seen - noted; gone after it was there - `done`.
    In a basic group only the events of `seen_by` count (its own numbers). Returns how many were closed."""
    if ev.chat_id is None or ev.chat_id >= 0 or (ev.emoji is None and ev.my_reactions is None):
        return 0
    pool = svc.db.pool
    rows = await pool.fetch("SELECT * FROM orders_requests WHERE chat_id = $1 AND msg_id = $2 AND status = 'waiting'",
                            ev.chat_id, ev.msg_id)
    closed = 0
    shared = str(ev.chat_id).startswith("-100")
    for r in rows:
        if not shared and ev.account_id != r["seen_by"]:
            continue
        if ev.emoji is not None:
            present = any(_dove(e, cfg.reaction) and n > 0 for e, n in ev.emoji)
        elif ev.account_id == r["seen_by"]:
            present = any(_dove(e, cfg.reaction) for e in ev.my_reactions or ())
        else:
            continue
        if present:
            await pool.execute("UPDATE orders_requests SET dove_at = coalesce(dove_at, now()) WHERE id = $1", r["id"])
            continue
        if r["dove_at"] is None:
            continue  # the 🕊 is not there yet: nothing to take away
        if await pool.fetchval("UPDATE orders_requests SET status = 'done', closed_at = now() WHERE id = $1 "
                               "AND status = 'waiting' RETURNING id", r["id"]) is None:
            continue
        closed += 1
        svc.notify(logcard.card(MODULE, "Реквест закрыт", logcard.SUCCESS)
                   .row("заявка", _order_text(r["kind"], r["order_id"]))
                   .row("реквест", NAMES[r["type"]]),
                   dedup_key=f"orq:{r['id']}:done")
    return closed


# ---- /dev dep | ww -----------------------------------------------------------------------------------------------
async def of_orders(db: Any, kind: str, orders: list[str]) -> dict[str, list[Any]]:
    """The requests of these orders, the oldest first."""
    if not orders:
        return {}
    out: dict[str, list[Any]] = {}
    for r in await db.fetch("SELECT * FROM orders_requests WHERE kind = $1 AND order_id = ANY($2::text[]) "
                            "ORDER BY requested_at, id", kind, orders):
        out.setdefault(str(r["order_id"]), []).append(r)
    return out


async def ww_orders(db: Any, rows: list[Any]) -> list[str]:
    """The order ids of withdrawal rows (chat, msg) - by the main message of the twins."""
    if not rows:
        return []
    found = await db.fetch("SELECT c, orders_ww_main(c, m) AS main FROM unnest($1::bigint[], $2::bigint[]) AS x(c, m)",
                           [int(r["chat_id"]) for r in rows], [int(r["msg_id"]) for r in rows])
    return [f"{f['c']}:{f['main']}" for f in found]


def lines(requests: list[Any], when: Any) -> list[str]:
    """«  ↳ реквест видео · ожидание · 18.12.26 14:02 → 14:03» per request."""
    out = []
    for r in requests:
        times = when(r["requested_at"])
        if r["sent_at"] is not None:
            times += f" → отправлен {when(r['sent_at'])}"
        if r["closed_at"] is not None:
            times += f" → закрыт {when(r['closed_at'])}"
        out.append(f"  ↳ реквест {NAMES.get(r['type'], r['type'])} · {STATUS_TEXT.get(r['status'], r['status'])} · "
                   f"{times}")
    return out
