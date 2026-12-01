"""SS: queue a scan from outside Telegram (SS_readme.md).

    python -m autocash.modules.silent_seeker.SS_cli [--env-file F] scan [full]
    python -m autocash.modules.silent_seeker.SS_cli [--env-file F] status

`scan` queues a run; the running Autocash starts it within 15 s exactly as `/ss scan` would (the same chats,
the same tempo, the end told to `logs`). It is for the case when nobody can send the command: the accounts of
the pool are ignored as senders (AGENTS.md, rule 9). Nothing is written to Telegram by this tool.

The database of Autocash: $AUTOCASH_PG_DSN, or `--env-file` with a line AUTOCASH_PG_DSN=... No DSN is printed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

import asyncpg


def _dsn(path: Path | None) -> str:
    if os.environ.get("AUTOCASH_PG_DSN"):
        return os.environ["AUTOCASH_PG_DSN"]
    if path is not None and path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("AUTOCASH_PG_DSN="):
                return line.split("=", 1)[1].strip()
    sys.exit("AUTOCASH_PG_DSN is not set (environment or --env-file)")


async def run(args: argparse.Namespace) -> None:
    conn = await asyncpg.connect(_dsn(args.env_file))
    try:
        if args.cmd == "scan":
            busy = await conn.fetchrow("SELECT run_id, state FROM ss_runs WHERE state IN ('queued', 'running') "
                                       "ORDER BY run_id LIMIT 1")
            if busy is not None:
                print(f"SS: run #{busy['run_id']} is {busy['state']} already")
                return
            run_id = await conn.fetchval("INSERT INTO ss_runs (state, mode) VALUES ('queued', $1) RETURNING run_id",
                                         "full" if args.full == "full" else "resume")
            print(f"SS: run #{run_id} queued; the running Autocash starts it within 15 s")
            return
        row = await conn.fetchrow("SELECT * FROM ss_runs ORDER BY run_id DESC LIMIT 1")
        if row is None:
            print("SS: no runs yet")
            return
        chats = await conn.fetch("SELECT state, count(*) AS n FROM ss_chats WHERE run_id = $1 GROUP BY 1",
                                 row["run_id"])
        print(f"SS: run #{row['run_id']} {row['state']} ({row['mode']}), "
              f"started {row['started_at']:%Y-%m-%d %H:%M} UTC; chats {dict((r['state'], r['n']) for r in chats)}; "
              f"pages {row['pages']}, messages {row['messages']}, cards {row['cards']}, FloodWait {row['floods']}"
              + (f"; error: {row['last_error']}" if row["last_error"] else ""))
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Silent Seeker tools")
    parser.add_argument("--env-file", type=Path, help="file with AUTOCASH_PG_DSN=... (instead of the environment)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="queue a scan (as /ss scan)")
    s.add_argument("full", nargs="?", choices=["full"], help="read the whole history again")
    sub.add_parser("status", help="the last run")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
