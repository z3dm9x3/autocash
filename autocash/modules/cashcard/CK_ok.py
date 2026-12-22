"""CK: 👌 on a request takes back 👀 and 💔 of every account of the pool, then the 👌 itself (D-CK-18, 2026-12-10).

The customer: «реакция палец 👌 снимет реакции глаза и сердца с заявки со всех аккаунтов вне зависимости от того кто
ставил … Если реакцию вставил Алекс, а ОК ставит Дмитрий, отзывает реакции с заявки. Приоритет самый низкий. Сама
реакция ОК тоже снимается когда будет выполнено снятие». Only a 👌 of an account of the pool counts (variant А):
Telegram does not say which person put a reaction, the pool is run by the staff.

An account has one reaction on a message (no premium): taking back its reactions (`CLEAR_REACTION`) on every message
of the request (the triangle and the receipt card of a deposit, the card of a withdrawal) takes back its 👀 / 💔;
the cards in sup / failcheck go by the usual «reaction off». The 👌 goes last, when the other tasks are finished.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import CLEAR_REACTION, RawEvent
from autocash.modules.cashcard import CK_eyes

if TYPE_CHECKING:
    from autocash.modules.cashcard.CK_module import CashcardModule

log = logging.getLogger(__name__)

OK = "👌"
PRIORITY = 20  # the lowest (customer 2026-12-10): lower goes first, the usual is 5


async def _messages(pool: Any, chat: int, key: str) -> list[int]:
    """Every message of the request in its group (both copies in a basic group)."""
    if key.startswith("d:"):
        rows = await pool.fetch("SELECT msg_id FROM orders_v_deposit_messages WHERE chat_id = $1 AND deposit_id = $2 "
                                "AND kind IN ('request', 'receipt')", chat, int(key[2:]))
    else:
        main = int(key.rsplit(":", 1)[1])
        rows = await pool.fetch("SELECT msg_id FROM orders_v_withdrawals WHERE chat_id = $1 "
                                "AND orders_ww_main(chat_id, msg_id) = orders_ww_main($1, $2)", chat, main)
    return sorted({int(r["msg_id"]) for r in rows})


async def _doves(pool: Any, chat: int, msgs: list[int]) -> set[tuple[int, int]]:
    """(message, account) with the 🕊 of a sent request to a player (orders, D-ORDERS-28): a «take back every reaction»
    of that account there would take the 🕊 too, so 👌 leaves it (it takes only 👀 and 💔)."""
    rows = await pool.fetch("SELECT msg_id, seen_by FROM orders_v_requests WHERE chat_id = $1 "
                            "AND msg_id = ANY($2::bigint[]) AND status = 'waiting'", chat, msgs)
    return {(int(r["msg_id"]), int(r["seen_by"])) for r in rows}


async def on_ok(mod: CashcardModule, ev: RawEvent) -> bool:
    """`ev` - a reaction event with the own reactions of the account. True: a 👌 of this account, handled."""
    if ev.chat_id is not None and ev.my_reactions is None and any(e == OK for e, _ in ev.emoji or ()):
        log.info("CK: 👌 on %s/%s seen by %s without the own reactions (min update): not taken", ev.chat_id,
                 ev.msg_id, ev.account_id)
    if ev.chat_id is None or ev.my_reactions is None or OK not in ev.my_reactions:
        return False
    chat, msg, who = ev.chat_id, ev.msg_id, ev.account_id
    if (chat, msg) in mod._ok:
        return True
    pool = mod.svc.db.pool
    found = await CK_eyes.order_of(pool, chat, msg)
    if found is None:
        return False  # not a request: a 👌 of its own
    key, _ = found
    accounts = sorted(mod.svc.chats().get(chat, ([], None))[0])
    bare = not str(chat).startswith("-100")
    tasks: list[int] = []
    stamp = int(time.time())  # a 👌 put again later is a new one
    msgs = await _messages(pool, chat, key)
    doves = await _doves(pool, chat, msgs)
    for m in msgs:
        for acc in accounts:
            if acc == who and m == msg:
                continue  # the 👌 itself: last
            if (m, acc) in doves:
                continue  # the 🕊 of a request to the player stays (D-ORDERS-28)
            # A basic group numbers its messages per account: only a number the account itself has.
            if bare and not await pool.fetchval(
                    "SELECT 1 FROM messages WHERE chat_id = $1 AND msg_id = $2 AND account_id = $3 LIMIT 1",
                    chat, m, acc):
                continue
            task = await mod._outbox(OutboundDraft(
                chat_id=chat, text=CLEAR_REACTION, rule="ck.ok", kind="notify", action="react", target_msg_id=m,
                via_account=acc, priority=PRIORITY, dedup_key=f"cashcard:ok:{chat}:{msg}:{acc}:{m}:{stamp}"))
            if task is not None:
                tasks.append(task)
    mod._ok[(chat, msg)] = (who, key, tasks, stamp)
    log.info("CK: 👌 of %s on %s/%s (%s): %d reactions taken back", who, chat, msg, key, len(tasks))
    return True


async def sweep(mod: CashcardModule) -> None:
    """The other tasks of a 👌 finished: its own 👌 is taken back; logs."""
    pool = mod.svc.db.pool
    for (chat, msg), (who, key, tasks, stamp) in list(mod._ok.items()):
        if tasks and await pool.fetchval(
                "SELECT count(*) FROM outbound_tasks WHERE id = ANY($1::bigint[]) AND finished_at IS NULL", tasks):
            continue
        del mod._ok[(chat, msg)]
        # Telegram tells an account nothing of a reaction it took back itself: the marks of the request go here, and
        # each message is weighed again as «no reactions» (the cards in sup / failcheck go; G4bH, 2026-12-10).
        msgs = await _messages(pool, chat, key)
        await pool.execute("DELETE FROM ck_eyes_marks WHERE chat_id = $1 AND msg_id = ANY($2::bigint[])", chat, msgs)
        for m in msgs:
            mod.reaction(RawEvent(kind="reaction", account_id=who, msg_id=m, chat_id=chat, reactions=0,
                                  my_reactions=(), emoji=()), 0.0)
        # The account of the 👌 that keeps the 🕊 of a request there gets no «take back every reaction» (D-ORDERS-28).
        if (msg, who) not in await _doves(pool, chat, [msg]):
            await mod._outbox(OutboundDraft(
                chat_id=chat, text=CLEAR_REACTION, rule="ck.ok", kind="notify", action="react", target_msg_id=msg,
                via_account=who, priority=PRIORITY, dedup_key=f"cashcard:ok:{chat}:{msg}:{who}:self:{stamp}"))
        done = int(await pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE id = ANY($1::bigint[]) "
                                       "AND status = 'delivered'", tasks) or 0) if tasks else 0
        mod.svc.notify(as_card(
            f"CK: 👌 на заявке {key[2:] if key.startswith('d:') else key} — реакции аккаунтов пула сняты "
            f"({done} из {len(tasks)}), 👌 снимается; аккаунт {who}, сообщение {logcard.msg_url(chat, msg) or msg}",
            logcard.INFO))
