"""AS 1.0: the test drive from the command line (D-AS-34) and a read-only look at the appeals.

    python -m autocash.modules.autosup_1_0.AS_cli say <from TGID> <to TGID|group> <text>   # queue a message
    python -m autocash.modules.autosup_1_0.AS_cli show <player TGID> <account TGID> [N]     # last appeals, journal

`say` only queues: the running Autosup 1.0 checks `drive_accounts` / the group role and sends through the Outbox.
The DSN comes from the environment AUTOCASH_PG_DSN or the file of its secrets (`--env <pg.env>`).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

import asyncpg

DEFAULT_ENV = Path(__file__).resolve().parents[4] / "secrets" / "AutoCash Secrets" / "pg.env"


def dsn(env: Path) -> str:
    if os.environ.get("AUTOCASH_PG_DSN"):
        return os.environ["AUTOCASH_PG_DSN"]
    for line in env.read_text("utf-8-sig").splitlines():
        if line.startswith("AUTOCASH_PG_DSN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("AUTOCASH_PG_DSN не найден")


async def say(conn: asyncpg.Connection, frm: int, to: int, text: str) -> None:
    drive_id = await conn.fetchval("INSERT INTO as1_drive (account_id, chat_id, text) VALUES ($1, $2, $3) RETURNING id",
                                   frm, to, text.replace("\\n", "\n"))
    for _ in range(40):
        row = await conn.fetchrow("SELECT done_at, task_id, error FROM as1_drive WHERE id = $1", drive_id)
        if row["done_at"] is not None:
            done = f"отказ — {row['error']}" if row["error"] else f"в Outbox, задача {row['task_id']}"
            print(f"#{drive_id}: {done}")
            return
        await asyncio.sleep(0.5)
    print(f"#{drive_id}: в очереди (Autosup 1.0 не забрал за 20 с — запущен ли Autocash?)")


async def show(conn: asyncpg.Connection, tg: int, account: int, n: int) -> None:
    await conn.execute("SET default_transaction_read_only = on")
    for a in await conn.fetch("SELECT * FROM as1_appeals WHERE tg_id = $1 AND account_id = $2 ORDER BY id DESC "
                              "LIMIT $3", tg, account, n):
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
    s.add_argument("text")
    w = sub.add_parser("show")
    w.add_argument("tg", type=int)
    w.add_argument("account", type=int)
    w.add_argument("n", type=int, nargs="?", default=3)
    args = p.parse_args()
    conn = await asyncpg.connect(dsn(args.env))
    try:
        if args.cmd == "say":
            await say(conn, args.frm, args.to, args.text)
        else:
            await show(conn, args.tg, args.account, args.n)
    finally:
        await conn.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
