"""CK: /ck refail [go] - the failchecks of the whole history of the group failcheck into 💔 (D-CK-16, 2026-12-09).

The customer: «пересмотри все файлчеки за всю историю, те которые с птичкой выпадают из списка, остальные занеси
поставив реакцию разбитого сердца с аккаунта Алекс».

The history of the group is read from Telegram (with the reactions of every message) by an account of the pool that
is in it. A failcheck is a message with «Заявка: N» (a card - ours or of the bot before) or «Deposit ID: N» (a forwarded
request). A deposit with 🕊 on any of its messages drops out. The rest: 💔 by the account `refail_account` (Alex) on the
card of the deposit in the group of its kassa (the triangle, else the receipt card) - the 💔 makes the failcheck card
(D-CK-15). Without `go` - only the count, nothing is put.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.cashcard import CK_text as T

if TYPE_CHECKING:
    from autocash.modules.cashcard.CK_module import CashcardModule

log = logging.getLogger(__name__)

DEPOSIT_RE = re.compile(r"(?:Заявка|Deposit ID):\s*(\d{4,})")
PAGE = 100
PAGES = 200  # 20 000 messages at most
HEART = "💔"


async def run(mod: CashcardModule, chat: int, go: bool, account: int) -> str:
    svc = mod.svc
    pool = svc.db.pool
    readers = sorted(svc.chats().get(chat, ([], None))[0])
    read = svc.read_history
    if read is None or not readers:
        return "CK refail: нет аккаунта пула в этой группе, история не читается."
    reader = account if account in readers else readers[0]
    seen: dict[int, bool] = {}  # deposit -> 🕊 on any of its messages
    after, total = 0, 0
    for _ in range(PAGES):
        page = await read(reader, chat, after, PAGE)
        if not page:
            break
        for ev in page:
            after = max(after, int(ev.msg_id or 0))
            total += 1
            found = DEPOSIT_RE.search(ev.text or "")
            if found is None:
                continue
            dep = int(found.group(1))
            dove = any(T.is_dove(e) and n > 0 for e, n in (ev.emoji or ()))
            seen[dep] = seen.get(dep, False) or dove
        if len(page) < PAGE:
            break
    doves = sorted(d for d, dove in seen.items() if dove)
    rest = sorted(d for d, dove in seen.items() if not dove)
    already = {int(r["deposit_id"]) for r in await pool.fetch(
        "SELECT deposit_id FROM ck_cards WHERE chat_id = $1 AND deposit_id = ANY($2::bigint[]) AND removed_at IS NULL "
        "AND card_msg_id IS NOT NULL AND src_msg_id < 0", chat, rest)}  # made by 💔 before
    member = {c for c, (accs, _) in svc.chats().items() if account in accs}
    targets: list[tuple[int, int, int]] = []
    missing: list[int] = []
    for dep in rest:
        if dep in already:
            continue
        rows = await pool.fetch(
            "SELECT d.chat_id, d.msg_id FROM orders_v_deposit_messages d WHERE d.deposit_id = $1 "
            "AND d.kind IN ('request', 'receipt') ORDER BY d.kind = 'request' DESC, d.msg_id", dep)
        target = None
        for r in rows:
            c, m = int(r["chat_id"]), int(r["msg_id"])
            if c not in member:
                continue
            # A basic group numbers its messages per account: only a number the account itself has.
            if str(c).startswith("-100") or await pool.fetchval(
                    "SELECT 1 FROM messages WHERE chat_id = $1 AND msg_id = $2 AND account_id = $3 LIMIT 1",
                    c, m, account):
                target = (dep, c, m)
                break
        if target is None:
            missing.append(dep)
        else:
            targets.append(target)
    if go:
        for dep, c, m in targets:
            await mod._outbox(OutboundDraft(
                chat_id=c, text=HEART, rule="ck.refail", kind="notify", action="react", target_msg_id=m,
                via_account=account, priority=10, dedup_key=f"cashcard:refail:{dep}"))
    head = "CK refail: 💔 поставлены" if go else "CK refail (проверка, ничего не поставлено; /ck refail go — поставить)"
    lines = [head,
             f"Прочитано сообщений: {total}, файлчеков (депозитов): {len(seen)}",
             f"С 🕊 — выпадают: {len(doves)}",
             f"Уже по 💔: {len(already)}",
             f"💔 {'поставлено' if go else 'будет поставлено'}: {len(targets)}",
             f"Нет карточки заявки у аккаунта {account}: {len(missing)}"]
    if missing:
        lines.append("Без карточки: " + ", ".join(str(d) for d in missing[:50])
                     + (f" и ещё {len(missing) - 50}" if len(missing) > 50 else ""))
    log.info("CK refail: %s", "; ".join(lines))
    return "\n".join(lines)
