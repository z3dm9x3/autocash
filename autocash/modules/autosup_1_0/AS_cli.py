"""AS 1.0: the test drive from the command line (D-AS-34, D-AS-53) and a read-only look at the appeals.

    python -m autocash.modules.autosup_1_0.AS_cli say <from TGID> <to TGID|group> <text> [--pic N] [--like-text N]
    python -m autocash.modules.autosup_1_0.AS_cli click <from TGID> <group> <button> [--task N]   # cbc only
    python -m autocash.modules.autosup_1_0.AS_cli bot <chat> [N]                 # the last messages of the bot
    python -m autocash.modules.autosup_1_0.AS_cli show <player TGID> <account TGID> [N]     # last appeals, journal

`say` and `click` only queue: the running Autosup 1.0 checks what is allowed (AS_drive) and sends through the Outbox;
the command waits for the result. `--pic` - a picture of CBC (the text is its caption), `--like-text` - the text of CBC
with its formatting instead of <text>. The base is read only here; the one write is the row of as1_drive.
The DSN comes from the environment AUTOCASH_PG_DSN or the file of its secrets (`--env <pg.env>`).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import asyncpg

from autocash.modules.autosup_1_0 import AS_api
from autocash.modules.autosup_1_0.AS_drive import buttons_of
from autocash.modules.combinator.CBC import CBC_contract as C

DEFAULT_ENV = Path(__file__).resolve().parents[4] / "secrets" / "AutoCash Secrets" / "pg.env"
TAKE_S = 20.0  # the running Autosup 1.0 takes a row within this time
SEND_S = 180.0  # the Outbox finishes the task within this time (the pace of an account, D-OBX-7)
POLL_S = 0.5
LOOK_BACK = 400  # tasks of the chat looked through for the messages of the bot


def dsn(env: Path) -> str:
    if os.environ.get("AUTOCASH_PG_DSN"):
        return os.environ["AUTOCASH_PG_DSN"]
    for line in env.read_text("utf-8-sig").splitlines():
        if line.startswith("AUTOCASH_PG_DSN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("AUTOCASH_PG_DSN не найден")


async def put(conn: asyncpg.Connection, frm: int, to: int, text: str, **kw: Any) -> int:
    """The only write of the command line: the connection itself is read only."""
    async with conn.transaction():
        await conn.execute("SET TRANSACTION READ WRITE")
        return await AS_api.drive(conn, frm, to, text, **kw)


async def result(conn: asyncpg.Connection, drive_id: int, *, done: str = "доставлено") -> str:
    """Waits for the row and for its task of the Outbox: delivered with the number, or why not."""
    loop = asyncio.get_running_loop()
    until, task_id = loop.time() + TAKE_S, None
    while loop.time() < until:
        row = await conn.fetchrow("SELECT done_at, task_id, error FROM as1_v_drive WHERE id = $1", drive_id)
        if row is not None and row["done_at"] is not None:
            if row["error"] or row["task_id"] is None:
                return f"#{drive_id}: отказ — {row['error'] or 'задача Outbox не создана'}"
            task_id = int(row["task_id"])
            break
        await asyncio.sleep(POLL_S)
    if task_id is None:
        return f"#{drive_id}: в очереди (Autosup 1.0 не забрал за {TAKE_S:.0f} с — запущен ли Autocash?)"
    until = loop.time() + SEND_S
    while loop.time() < until:
        t = await conn.fetchrow("SELECT status, reason_code, delivered_msg_id, finished_at FROM outbound_tasks "
                                "WHERE id = $1", task_id)
        if t is not None and t["finished_at"] is not None:
            if t["status"] == "delivered":
                return f"#{drive_id}: {done}, сообщение {t['delivered_msg_id']} (задача {task_id})"
            return f"#{drive_id}: не доставлено — {t['reason_code'] or t['status']} (задача {task_id})"
        await asyncio.sleep(POLL_S)
    return f"#{drive_id}: задача {task_id} ещё в Outbox (ждали {SEND_S:.0f} с)"


async def say(conn: asyncpg.Connection, frm: int, to: int, text: str, pic: int | None = None,
              like_text: int | None = None) -> str:
    text, entities = text.replace("\\n", "\n"), None
    if like_text is not None:
        if text:
            raise SystemExit("--like-text: текст берётся из CBC, <текст> должен быть пустым")
        found = await C.text(conn, like_text)
        if found is None:
            raise SystemExit(f"текста №{like_text} в CBC нет")
        text = found[0]
        entities = [e for e in found[1] if e.get("url") != C.NULLINK]  # the place of the link of a mailing: no link
    return await result(conn, await put(conn, frm, to, text, entities=entities, pic_id=pic))


@dataclass(slots=True)
class BotMessage:
    """A message of the bot as it is now; the tasks of all its versions."""
    task: int  # the last version
    at: datetime
    state: str
    text: str
    buttons: list[dict[str, Any]]
    first: int  # the first version: the place in the chat
    tasks: set[int] = field(default_factory=set)


async def bot_messages(conn: asyncpg.Connection, chat: int) -> list[BotMessage]:
    """The messages of the bots in the chat, the newest first; an edit is a version of its message."""
    rows = await conn.fetch(
        "SELECT t.id, t.account_id, t.action, t.target_msg_id, t.delivered_msg_id, t.status, t.reason_code, t.text, "
        "t.markup, t.simplified, coalesce(t.finished_at, t.created_at) AS at FROM outbound_tasks t "
        "LEFT JOIN accounts a ON a.account_id = t.account_id WHERE t.chat_id = $1 AND t.action IN ('send', 'edit') "
        "AND (a.kind = 'bot' OR (t.account_id IS NULL AND t.sender = 'bot')) ORDER BY t.id DESC LIMIT $2",
        chat, LOOK_BACK)
    found: dict[tuple[int | None, int], BotMessage] = {}
    for r in rows:
        number = r["target_msg_id"] if r["action"] == "edit" else r["delivered_msg_id"]
        there = r["status"] == "delivered" and number is not None
        key = (int(r["account_id"]), int(number)) if there else (None, int(r["id"]))
        msg = found.get(key)
        if msg is None:
            state = r["status"] + (f" ({r['reason_code']})" if r["reason_code"] else "")
            msg = found[key] = BotMessage(int(r["id"]), r["at"], state, r["text"],
                                          [] if r["simplified"] else buttons_of(r["markup"]), int(r["id"]))
        msg.first = int(r["id"])
        msg.tasks.add(int(r["id"]))
    return sorted(found.values(), key=lambda m: m.first, reverse=True)


async def click(conn: asyncpg.Connection, frm: int, chat: int, button: str, task: int | None = None) -> str:
    """Presses the button with exactly this text: under the last message of the bot that has it, or of `task`."""
    if chat > 0:
        raise SystemExit("click работает только в группе cbc")
    messages = [m for m in await bot_messages(conn, chat) if m.state == "delivered"]
    if task is not None:
        messages = [m for m in messages if task in m.tasks]
        if not messages:
            raise SystemExit(f"задача {task} — не доставленное сообщение бота в чате {chat}")
    for m in messages:
        same = [b for b in m.buttons if b.get("text") == button]
        if len(same) > 1:
            listed = "\n".join(f"  {b['text']} → {b.get('data') or b.get('url')}" for b in same)
            raise SystemExit(f"под сообщением задачи {m.task} несколько таких кнопок, не нажато:\n{listed}")
        if same:
            if not same[0].get("data"):
                raise SystemExit(f"«{button}» — ссылка {same[0].get('url')}, её не нажать")
            drive_id = await put(conn, frm, chat, same[0]["data"], action="click", bot_task=m.task)
            return await result(conn, drive_id, done="нажато")
    there = ", ".join(f"«{b['text']}»" for b in messages[0].buttons) if messages else ""
    raise SystemExit(f"кнопки «{button}» нет" + (f"; под последним сообщением: {there or 'кнопок нет'}"
                                                 if messages else f": сообщений бота в чате {chat} нет"))


async def bot(conn: asyncpg.Connection, chat: int, n: int) -> str:
    out = []
    for m in reversed((await bot_messages(conn, chat))[:n]):
        out.append(f"— задача {m.task} · {m.at.astimezone():%d.%m %H:%M:%S} · {m.state}\n{m.text}")
        out += [f"  [{b['text']}] {b.get('data') or b.get('url')}" for b in m.buttons]
    return "\n".join(out) or f"сообщений бота в чате {chat} нет"


async def show(conn: asyncpg.Connection, tg: int, account: int, n: int) -> None:
    for a in await conn.fetch(AS_api.OF_CHANNEL + " ORDER BY a.id DESC LIMIT $3", tg, account, n):
        print(f"#{a['id']} {a['status']} {a['category']}/{a['case_type']} {a['stage']} close={a['close_reason']} "
              f"timer={a['timer_at']} reply={a['reply_at']} timeout={a['timeout_at']} fields={a['fields']}")
        for j in await conn.fetch("SELECT at, field, before, after, note FROM as1_journal WHERE appeal_id = $1 "
                                  "ORDER BY id", a["id"]):
            print(f"   {j['at']:%H:%M:%S} {j['field']}: {j['before']} -> {j['after']} {j['note'] or ''}")


async def main() -> None:
    p = argparse.ArgumentParser(prog="AS_cli")
    p.add_argument("--env", type=Path, default=DEFAULT_ENV)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("say")
    s.add_argument("frm", type=int)
    s.add_argument("to", type=int)
    s.add_argument("text", nargs="?", default="")
    s.add_argument("--pic", type=int)
    s.add_argument("--like-text", type=int)
    c = sub.add_parser("click")
    c.add_argument("frm", type=int)
    c.add_argument("chat", type=int)
    c.add_argument("button")
    c.add_argument("--task", type=int)
    b = sub.add_parser("bot")
    b.add_argument("chat", type=int)
    b.add_argument("n", type=int, nargs="?", default=5)
    w = sub.add_parser("show")
    w.add_argument("tg", type=int)
    w.add_argument("account", type=int)
    w.add_argument("n", type=int, nargs="?", default=3)
    args = p.parse_args()
    conn = await asyncpg.connect(dsn(args.env))
    try:
        await conn.execute("SET default_transaction_read_only = on")
        if args.cmd == "say":
            print(await say(conn, args.frm, args.to, args.text, args.pic, args.like_text))
        elif args.cmd == "click":
            print(await click(conn, args.frm, args.chat, args.button, args.task))
        elif args.cmd == "bot":
            print(await bot(conn, args.chat, args.n))
        else:
            await show(conn, args.tg, args.account, args.n)
    finally:
        await conn.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
