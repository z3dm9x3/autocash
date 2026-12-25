"""TZ-11 A-6: an empty database takes the migrations of the core and of EVERY module; a second run applies nothing."""

from __future__ import annotations

from autocash.cli.run import AVAILABLE
from autocash.core.app import module_migrations
from autocash.core.storage.pg import Database


async def test_empty_database_and_all_modules(pg_dsn: str) -> None:
    modules, after = module_migrations(cls() for cls in AVAILABLE.values())
    assert set(modules) >= {"ticket_system", "autosup_1_0", "autosup_1_5"}
    db = Database(pg_dsn)
    await db.connect()
    try:
        first = await db.migrate(modules, after)
        assert first and any("/" in m for m in first)  # the modules too, not only the core
        # TZ-13: the store of Ticket System before Autosup 1.0, which keeps its appeals there
        assert first.index("ticket_system/018_ts_store.sql") < first.index("autosup_1_0/017_as1_on_ts.sql")
        assert first.index("ticket_system/018_ts_store.sql") < first.index("autosup_1_5/001_as15_core.sql")
        assert await db.migrate(modules, after) == []
    finally:
        await db.close()
