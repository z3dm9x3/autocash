"""TZ-11 A-6: an empty database takes the migrations of the core and of EVERY module; a second run applies nothing."""

from __future__ import annotations

from pathlib import Path

from autocash.cli.run import AVAILABLE
from autocash.core.storage.pg import Database


async def test_empty_database_and_all_modules(pg_dsn: str) -> None:
    modules: dict[str, Path] = {}
    for name, cls in AVAILABLE.items():
        if cls.migrations is not None:
            modules[name] = cls.migrations
    db = Database(pg_dsn)
    await db.connect()
    try:
        first = await db.migrate(modules)
        assert first and any("/" in m for m in first)  # the modules too, not only the core
        assert await db.migrate(modules) == []
    finally:
        await db.close()
