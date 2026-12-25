"""WEB: the commands typed in the search of the site (D-WEB-10).

The site only writes a row of `web_commands`; here it is checked and sent to Telegram as typed by the customer from
that account (`as_human`, D-OBX-23): /cbc… to the group `cbc`, the rest to the group `command`. So a command goes its
usual way, with the rights of the account and with a trace in Telegram; its answers are found by the trace of the
message (its number is different for every account in a basic group) and go back to the row.

The site is open to the internet, so the checks are here and not on the page only: the switch `webcmd` (off by default,
turned on in Telegram only), and the commands that change rights or could cut the site itself are never run.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.core.commands.rights import can_run
from autocash.core.extractor.extractor import parse_command
from autocash.core.extractor.normalize import clean_markup
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.web_site import WEB_access as access

log = logging.getLogger(__name__)

SWITCH = "webcmd"
ACCOUNT = 8201927395  # the commands are typed by the account of the customer (Dmitry)
FORBIDDEN = frozenset({"web", "grole", "urole", "rm", "drive"})
FRESH_S = 60  # an older request is not run: nobody waits for it any more
ANSWER_S, RESTART_S = 30, 180  # how long the answers are waited for (/rac: Autocash starts again meanwhile)
MOST = 6000  # characters of an answer
OFF = "Команды с сайта выключены. Включить в Telegram: /web cmd on"


class Refused(Exception):
    """The command is not run: the text is the answer."""


def group_of(svc: Any, name: str) -> int:
    role = "cbc" if name.startswith("cbc") else "command"
    rt, chats = svc.runtime(), svc.chats()
    found = [c for c in sorted(chats) if c < 0 and rt.group_role(c) == role and ACCOUNT in chats[c][0]]
    if not found:
        raise Refused(f"Нет группы с ролью {role}, в которой есть аккаунт {ACCOUNT}")
    return int(found[0])


def allowed(svc: Any, tg_id: int | None, name: str) -> None:
    """The command is typed by the account of Dmitry (dev), so the rights of the one signed in are checked here. Some
    modules check more by the sender inside, so only admin and dev: another role would get the rights of Dmitry."""
    if tg_id is None:
        if svc.switches.is_on(access.SWITCH):  # the password is off
            raise Refused("Войдите на сайт заново")
        return
    rt = svc.runtime()
    if rt.directory.user_role(tg_id) not in access.BOSSES or not can_run(rt, tg_id, 0, name):
        raise Refused("Команды с сайта выполняются только для admin и dev")


def check(svc: Any, text: str, tg_id: int | None = None) -> tuple[str, int]:
    """(the name of the command, its group)."""
    if not svc.switches.is_on(SWITCH):
        raise Refused(OFF)
    command = parse_command(text, frozenset())
    # the pipeline reads a command without its markdown: «/x**y» must not become another command there
    if command is None or "\n" in text or parse_command(clean_markup(text)[0], frozenset()) != command:
        raise Refused("Это не команда")
    name = str(command["name"])
    if name in FORBIDDEN:
        raise Refused(f"/{name} с сайта не выполняется, только в Telegram")
    if name not in svc.commands():
        raise Refused(f"Нет такой команды: /{name}")
    allowed(svc, tg_id, name)
    if svc.accounts().get(ACCOUNT) != "user":
        raise Refused(f"Аккаунт {ACCOUNT} сейчас не работает")
    return name, group_of(svc, name)


async def _start(svc: Any, row: Any) -> None:
    pool = svc.db.pool
    try:
        if datetime.now(UTC) - row["created_at"] > timedelta(seconds=FRESH_S):
            raise Refused("Autocash не ответил вовремя, команда не выполнена")
        _, chat = check(svc, row["text"], row["tg_id"])
    except Refused as exc:
        await pool.execute("UPDATE web_commands SET state = 'refused', answer = $2, done_at = now() WHERE id = $1",
                           row["id"], str(exc))
        return
    # the mark first: a failure after it loses the command, but never runs it twice
    await pool.execute("UPDATE web_commands SET state = 'sent', chat_id = $2, sent_at = now() WHERE id = $1",
                       row["id"], chat)
    await svc.outbox(OutboundDraft(chat_id=chat, text=row["text"], rule="web.command", kind="notify",
                                   via_account=ACCOUNT, as_human=True, entities=[], priority=1, ttl_s=FRESH_S,
                                   dedup_key=key_of(row["id"])), "web_site")
    log.info("WEB: command %s from the site (%s)", row["text"].split()[0], row["login"])


def key_of(row_id: int) -> str:
    return f"web:command:{row_id}"


ANSWERS = """
WITH typed AS (
    SELECT trace_id, msg_id FROM messages
    WHERE chat_id = $1 AND sender_id = $2 AND is_command AND event = 'new' AND received_at >= $3 AND text = $4
    ORDER BY received_at LIMIT 1),
answers AS (
    SELECT t.id, t.text, t.delivered_msg_id FROM outbound_tasks t, typed
    WHERE t.created_at >= $3 AND t.action = 'send' AND t.text <> ''
      AND (t.parent_trace_id = typed.trace_id OR (t.chat_id = $1 AND t.reply_to = typed.msg_id)))
SELECT coalesce((SELECT e.text FROM outbound_tasks e WHERE e.chat_id = $1 AND e.action = 'edit' AND e.created_at >= $3
                 AND e.target_msg_id = a.delivered_msg_id ORDER BY e.id DESC LIMIT 1), a.text) AS text
FROM answers a ORDER BY a.id"""


async def _follow(svc: Any, row: Any) -> None:
    pool, age = svc.db.pool, (datetime.now(UTC) - row["sent_at"]).total_seconds()
    sent = await pool.fetchrow("SELECT status, reason_code, finished_at FROM outbound_tasks WHERE dedup_key = $1",
                               key_of(row["id"]))
    if sent is not None and sent["finished_at"] is not None and sent["status"] != "delivered":
        await pool.execute("UPDATE web_commands SET state = 'refused', answer = $2, done_at = now() WHERE id = $1",
                           row["id"], f"Не отправилось в Telegram: {sent['reason_code'] or sent['status']}")
        return
    command = parse_command(row["text"], frozenset())
    restart = command is not None and command["name"] == "rac"
    found = [str(r["text"]) for r in await pool.fetch(
        ANSWERS, row["chat_id"], ACCOUNT, row["sent_at"] - timedelta(seconds=2), row["text"])]
    answer = "\n\n".join(found).replace("**", "").replace("`", "")[:MOST] or None
    over = age > (RESTART_S if restart else ANSWER_S) or (restart and answer is not None)
    await pool.execute(
        "UPDATE web_commands SET answer = $2, state = CASE WHEN $3 THEN 'done' ELSE state END, "
        "done_at = CASE WHEN $3 THEN now() END WHERE id = $1", row["id"], answer, over)


async def run(svc: Any) -> None:
    for row in await svc.db.pool.fetch(
            "SELECT * FROM web_commands WHERE state IN ('new', 'sent') ORDER BY id LIMIT 20"):
        await (_start(svc, row) if row["state"] == "new" else _follow(svc, row))
