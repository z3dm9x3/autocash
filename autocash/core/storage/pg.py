"""PostgreSQL access: pool, availability state, migrations, partitions."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import asyncpg

from autocash.core.trace.codes import REASONS

log = logging.getLogger(__name__)
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


class DbUnavailable(RuntimeError):
    pass


def is_connection_error(exc: BaseException) -> bool:
    """True when the failure means 'PostgreSQL is unavailable', not 'bad statement'."""
    return isinstance(
        exc,
        (
            OSError,
            TimeoutError,
            DbUnavailable,
            asyncpg.PostgresConnectionError,
            asyncpg.InterfaceError,
            asyncpg.CannotConnectNowError,
            asyncpg.AdminShutdownError,
            asyncpg.CrashShutdownError,
            asyncpg.TooManyConnectionsError,
        ),
    )


def migration_order(modules: dict[str, Path], after: dict[str, tuple[str, ...]]) -> list[str]:
    """The modules by name, each after the connected modules it depends on (a cycle is an error)."""
    out: list[str] = []
    state: dict[str, int] = {}

    def visit(name: str) -> None:
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            raise ValueError(f"a cycle of migration dependencies at {name}")
        state[name] = 1
        for dep in sorted(after.get(name, ())):
            if dep in modules:
                visit(dep)
        state[name] = 2
        out.append(name)

    for name in sorted(modules):
        visit(name)
    return out


class Database:
    def __init__(self, dsn: str, *, max_size: int = 6, command_timeout: float = 10.0,
                 reports_timeout_ms: int = 1000, reports_size: int = 2, modules_size: int = 10,
                 per_module_max: int = 4, wait_warn_s: float = 1.0) -> None:
        self._dsn = dsn
        self._max_size = max_size
        # The modules have their own connections (TZ-10, D-DB-1): a module never takes a connection of the core,
        # and one module holds at most `per_module_max` of them.
        self._modules: asyncpg.Pool | None = None
        self._modules_size = modules_size
        self.per_module_max = per_module_max
        self.wait_warn_s = wait_warn_s
        self._module_pools: dict[str, ModulePool] = {}
        self.waits: dict[str, int] = {}  # module -> waits for a connection over wait_warn_s (since the last report)
        self._command_timeout = command_timeout
        self._pool: asyncpg.Pool | None = None
        # NFT-15: reports and read commands have their own connections and a statement timeout,
        # so a slow report never takes a connection from the batch writers.
        self._reports: asyncpg.Pool | None = None
        self._reports_timeout_ms = reports_timeout_ms
        self._reports_size = reports_size
        self.available = False
        self.up_event = asyncio.Event()
        self.on_change: Callable[[bool, str], None] | None = None
        self._partitions: set[tuple[int, int]] = set()

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise DbUnavailable("PostgreSQL pool is not created")
        return self._pool

    async def connect(self) -> None:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(
                self._dsn, min_size=1, max_size=self._max_size, command_timeout=self._command_timeout,
                timeout=3.0,
            )
        else:
            async with self._pool.acquire(timeout=3.0) as conn:
                await conn.execute("SELECT 1")
        if self._modules is None:
            self._modules = await asyncpg.create_pool(
                self._dsn, min_size=1, max_size=self._modules_size, command_timeout=self._command_timeout,
                timeout=3.0, server_settings={"application_name": "autocash-modules"},
            )
        if self._reports is None:
            self._reports = await asyncpg.create_pool(
                self._dsn, min_size=1, max_size=self._reports_size, timeout=3.0,
                server_settings={"statement_timeout": str(self._reports_timeout_ms),
                                 "application_name": "autocash-reports"},
            )
        self.mark_up()

    @property
    def modules(self) -> asyncpg.Pool:
        """The connections of the modules (TZ-10): every module goes through its ModulePool (`module_pool`)."""
        if self._modules is None:
            raise DbUnavailable("PostgreSQL modules pool is not created")
        return self._modules

    def module_pool(self, name: str) -> ModulePool:
        pool = self._module_pools.get(name)
        if pool is None:
            pool = self._module_pools[name] = ModulePool(self, name)
        return pool

    def module_db(self, name: str) -> Database:
        """What a module gets as `Services.db`: the same Database, but `.pool` is the module's own limited pool."""
        return cast(Database, ModuleDb(self, name))

    def note_wait(self, module: str, pool: str, seconds: float) -> None:
        if seconds > self.wait_warn_s:
            self.waits[module] = self.waits.get(module, 0) + 1
            log.warning("БД: ожидание соединения %.1f с — модуль %s, пул %s", seconds, module, pool)

    @property
    def reports(self) -> asyncpg.Pool:
        """Connections for reports and read commands (statement_timeout applies)."""
        if self._reports is None:
            raise DbUnavailable("PostgreSQL reports pool is not created")
        return self._reports

    async def close(self) -> None:
        if self._modules is not None:
            modules, self._modules = self._modules, None
            try:
                await asyncio.wait_for(modules.close(), 3.0)
            except Exception:
                modules.terminate()
        if self._reports is not None:
            reports, self._reports = self._reports, None
            try:
                await asyncio.wait_for(reports.close(), 3.0)
            except Exception:
                reports.terminate()
        if self._pool is not None:
            pool, self._pool = self._pool, None
            try:
                await asyncio.wait_for(pool.close(), 3.0)
            except Exception:
                pool.terminate()

    def mark_down(self, exc: BaseException) -> None:
        if self.available:
            self.available = False
            self.up_event.clear()
            log.error("PostgreSQL unavailable: %r", exc)
            if self.on_change:
                self.on_change(False, repr(exc))

    def mark_up(self) -> None:
        if not self.available:
            self.available = True
            self.up_event.set()
            if self.on_change:
                self.on_change(True, "")

    async def wait_available(self, retry_s: float = 0.5, max_retry_s: float = 5.0) -> None:
        """Block until PostgreSQL answers; used by every writer after a connection error."""
        delay = retry_s
        while True:
            try:
                await self.connect()
                return
            except Exception as exc:
                if not is_connection_error(exc):
                    # A failure to connect that we do not recognise is still "unavailable": the
                    # caller must keep waiting, not die. It is logged with its traceback.
                    log.error("PostgreSQL: unexpected error while connecting: %r", exc, exc_info=exc)
                self.mark_down(exc)
                await asyncio.sleep(delay)
                delay = min(delay * 2, max_retry_s)

    async def migrate(self, modules: dict[str, Path] | None = None,
                      after: dict[str, tuple[str, ...]] | None = None) -> list[str]:
        """Core migrations, then the migrations of connected modules (named "<module>/<file>"): by name, but a module
        listed in `after` goes after the connected modules it depends on (TZ-13: Autosup 1.0 after Ticket System)."""
        applied: list[str] = []
        files = [(f.name, f) for f in sorted(MIGRATIONS_DIR.glob("*.sql"))]
        for module in migration_order(modules or {}, after or {}):
            directory = (modules or {})[module]
            files += [(f"{module}/{f.name}", f) for f in sorted(directory.glob("*.sql"))]
        async with self.pool.acquire() as conn:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            async with conn.transaction():
                await conn.execute("LOCK TABLE schema_migrations IN EXCLUSIVE MODE")
                done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
                for name, file in files:
                    if name in done:
                        continue
                    await conn.execute(file.read_text(encoding="utf-8"))
                    await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", name)
                    applied.append(name)
                await conn.executemany(
                    "INSERT INTO reason_codes (code, meaning, status) VALUES ($1, $2, $3) "
                    "ON CONFLICT (code) DO UPDATE SET meaning = EXCLUDED.meaning, status = EXCLUDED.status",
                    [(str(code), meaning, status) for code, (meaning, status) in REASONS.items()],
                )
        return applied

    async def ensure_partitions(self, conn: asyncpg.Connection, epochs: Iterable[float]) -> None:
        """Create monthly partitions of `messages` for the given message dates."""
        for ts in epochs:
            d = datetime.fromtimestamp(ts, UTC)
            key = (d.year, d.month)
            if key in self._partitions:
                continue
            ny, nm = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
            await conn.execute(
                f"CREATE TABLE IF NOT EXISTS messages_{d.year}_{d.month:02d} PARTITION OF messages "
                f"FOR VALUES FROM ('{d.year}-{d.month:02d}-01+00') TO ('{ny}-{nm:02d}-01+00')"
            )
            self._partitions.add(key)

    def forget_partitions(self) -> None:
        self._partitions.clear()


async def detach_old_partitions(conn: asyncpg.Connection, before: datetime) -> list[str]:
    """Remove outdated data by detaching and dropping monthly partitions (FT-5.4)."""
    rows: list[Any] = await conn.fetch(
        "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
        "JOIN pg_class p ON p.oid = i.inhparent WHERE p.relname = 'messages' ORDER BY c.relname"
    )
    dropped = []
    for row in rows:
        name: str = row["relname"]
        _, year, month = name.rsplit("_", 2)
        end = datetime(int(year) + (int(month) == 12), int(month) % 12 + 1, 1, tzinfo=UTC)
        if end <= before:
            await conn.execute(f"ALTER TABLE messages DETACH PARTITION {name}")
            await conn.execute(f"DROP TABLE {name}")
            dropped.append(name)
    return dropped


class _Acquire:
    """`async with pool.acquire() as conn` of a module: its semaphore first, then a connection of the modules pool."""

    def __init__(self, owner: ModulePool) -> None:
        self._owner = owner
        self._conn: Any = None
        self._ctx: Any = None

    async def __aenter__(self) -> Any:
        owner = self._owner
        started = time.monotonic()
        await owner.sem.acquire()
        try:
            self._ctx = owner.db.modules.acquire()
            self._conn = await self._ctx.__aenter__()
        except BaseException:
            owner.sem.release()
            raise
        owner.used += 1
        owner.max_used = max(owner.max_used, owner.used)
        owner.db.note_wait(owner.name, "modules", time.monotonic() - started)
        return self._conn

    async def __aexit__(self, *exc: Any) -> None:
        owner = self._owner
        try:
            await self._ctx.__aexit__(*exc)
        finally:
            owner.used -= 1
            owner.sem.release()


class ModulePool:
    """The connections of one module (TZ-10, D-DB-1): the modules pool through a semaphore of `per_module_max`.
    The methods of asyncpg.Pool a module uses: acquire, fetch, fetchrow, fetchval, execute, executemany."""

    def __init__(self, db: Database, name: str) -> None:
        self.db = db
        self.name = name
        self.sem = asyncio.Semaphore(db.per_module_max)
        self.used = 0
        self.max_used = 0

    def acquire(self, **_: Any) -> _Acquire:
        return _Acquire(self)

    async def fetch(self, query: str, *args: Any, **kw: Any) -> list[Any]:
        async with self.acquire() as conn:
            rows: list[Any] = await conn.fetch(query, *args, **kw)
            return rows

    async def fetchrow(self, query: str, *args: Any, **kw: Any) -> Any:
        async with self.acquire() as conn:
            return await conn.fetchrow(query, *args, **kw)

    async def fetchval(self, query: str, *args: Any, **kw: Any) -> Any:
        async with self.acquire() as conn:
            return await conn.fetchval(query, *args, **kw)

    async def execute(self, query: str, *args: Any, **kw: Any) -> str:
        async with self.acquire() as conn:
            return str(await conn.execute(query, *args, **kw))

    async def executemany(self, query: str, args: Any, **kw: Any) -> None:
        async with self.acquire() as conn:
            await conn.executemany(query, args, **kw)


class ModuleDb:
    """`Services.db` of a module: `.pool` is its ModulePool; everything else is the Database of the App."""

    def __init__(self, db: Database, name: str) -> None:
        self._db = db
        self._name = name

    @property
    def pool(self) -> asyncpg.Pool:
        return cast(asyncpg.Pool, self._db.module_pool(self._name))

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._db, attr)
