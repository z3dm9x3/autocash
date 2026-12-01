"""RM: tools outside the running service (RM_readme.md).

    python -m autocash.modules.role_manager.RM_cli user <TGID> <role>

The database of Autocash: $AUTOCASH_PG_DSN, or `--env-file` with a line AUTOCASH_PG_DSN=...
No DSN and no password is ever printed. Autocash reads no other database (D-INDEP-1).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

import asyncpg

from autocash.modules.role_manager import RM_store as store


def _dsn_from_env_file(path: Path | None) -> str:
    if os.environ.get("AUTOCASH_PG_DSN"):
        return os.environ["AUTOCASH_PG_DSN"]
    if path is not None and path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("AUTOCASH_PG_DSN="):
                return line.split("=", 1)[1].strip()
    sys.exit("AUTOCASH_PG_DSN is not set (environment or --env-file)")


async def set_user(args: argparse.Namespace) -> None:
    pool = await asyncpg.create_pool(_dsn_from_env_file(args.env_file), min_size=1, max_size=1)
    try:
        before = await store.set_user_role(pool, args.tg_id, args.role, 0)
        if before is None:
            await store.add_users(pool, {args.tg_id: args.role}, source="cli")
            print(f"user {args.tg_id}: added with role {args.role}")
        else:
            print(f"user {args.tg_id}: role {before} -> {args.role}")
    finally:
        await pool.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Autocash Role Manager tools")
    parser.add_argument("--env-file", type=Path, help="file with AUTOCASH_PG_DSN=... (instead of the environment)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("user", help="add a user or change the role (e.g. the first Dev)")
    u.add_argument("tg_id", type=int)
    u.add_argument("role", type=str.lower)
    args = parser.parse_args()
    asyncio.run(set_user(args))


if __name__ == "__main__":
    main()
