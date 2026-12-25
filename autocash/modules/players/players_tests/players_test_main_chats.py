"""players: the main MelID (D-PLAYERS-6) and the chats of users (D-PLAYERS-7) on a real PostgreSQL."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import pytest

from autocash.modules.players import players_store as ps

MIGRATIONS = Path(__file__).resolve().parents[1] / "players_migrations"
NOW = datetime.now(UTC)


@pytest.fixture
async def pool(pg_dsn: str) -> AsyncIterator[asyncpg.Pool]:
    p = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=4)
    assert p is not None
    for f in sorted(MIGRATIONS.glob("*.sql")):
        await p.execute(f.read_text(encoding="utf-8"))
    try:
        yield p
    finally:
        await p.close()


async def orders(pool: asyncpg.Pool) -> None:
    """The columns of the contract of orders that players reads."""
    await pool.execute("CREATE TABLE d (mel_id text, status text, created_at timestamptz, final_at timestamptz)")
    await pool.execute("CREATE VIEW orders_v_deposits AS SELECT * FROM d")


async def dep(pool: asyncpg.Pool, mel: str, days_ago: float, status: str = "success") -> None:
    at = NOW - timedelta(days=days_ago)
    await pool.execute("INSERT INTO d VALUES ($1, $2, $3, $3)", mel, status, at)


async def link(pool: asyncpg.Pool, tg: int, mel: str, days_ago: float, staff: bool = False) -> None:
    await ps.add_link(pool, tg, mel, source="test", at=NOW - timedelta(days=days_ago), staff=staff)


async def test_without_orders_the_mel_named_first_is_the_main_one(pool: asyncpg.Pool) -> None:
    await link(pool, 1, "200", 5)
    await link(pool, 1, "100", 10)
    assert await ps.main_mel(pool, 1) == "100"  # before the first computation too
    assert await ps.refresh_main(pool, 3) == 1
    assert await ps.main_mel(pool, 1) == "100"
    assert await ps.main_mel(pool, 999) is None


async def test_the_number_of_successful_deposits_decides(pool: asyncpg.Pool) -> None:
    await orders(pool)
    await link(pool, 1, "100", 200)
    await link(pool, 1, "200", 100)
    await link(pool, 2, "200", 50)  # another Telegram of the same player
    for days in (1, 2):
        await dep(pool, "200", days)
    await dep(pool, "100", 1)
    for days in (3, 4, 5):
        await dep(pool, "100", days, "rejected")  # not successful
    for days in (120, 130, 140):
        await dep(pool, "100", days)  # older than three months
    await ps.refresh_main(pool, 3)
    assert await ps.main_mel(pool, 1) == await ps.main_mel(pool, 2) == "200"  # one per player
    row = await pool.fetchrow("SELECT deposits, basis FROM players_v_main_mels WHERE tg_id = 1")
    assert (row["deposits"], row["basis"]) == (2, "deposits")
    assert await ps.refresh_main(pool, 3) == 0  # a repeat changes nothing

    await dep(pool, "100", 0.5)  # two and two: the latest deposit decides
    assert await ps.refresh_main(pool, 3) == 1
    assert await ps.main_mel(pool, 1) == "100"


async def test_staff_and_cut_links_do_not_count_and_a_join_is_seen_at_once(pool: asyncpg.Pool) -> None:
    await orders(pool)
    await link(pool, 1, "100", 10)
    await link(pool, 1, "200", 9)
    await link(pool, 7, "300", 20, staff=True)
    await dep(pool, "200", 1)
    await ps.refresh_main(pool, 3)
    assert await ps.main_mel(pool, 1) == "200" and await ps.main_mel(pool, 7) is None
    await ps.set_state(pool, 1, "200", "disabled", author="test")
    assert await ps.main_mel(pool, 1) == "100"  # the stored one is not his any more, before the next computation
    await link(pool, 2, "400", 30)
    await ps.refresh_main(pool, 3)
    await link(pool, 2, "100", 1)  # two players become one
    assert await ps.main_mel(pool, 1) == await ps.main_mel(pool, 2)
    await ps.refresh_main(pool, 3)
    assert await ps.main_mel(pool, 1) == "400"  # no deposits on 100 and 400: the earliest link
    assert await pool.fetchval("SELECT count(*) FROM players_main_mels") == 1


async def test_chats_belong_to_the_user_and_the_player_refers_to_them(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await ps.add_chats(conn, [(1, 11, 700), (2, 11, 701), (3, 22, 700)])
        await ps.add_chats(conn, [(1, 11, 700)])  # a repeat
    assert [r["chat_no"] for r in await ps.chats_of(pool, [11])] == [1, 2]
    assert await pool.fetch("SELECT * FROM players_v_player_chats") == []  # users without a player yet
    a = await ps.add_link(pool, 11, "100", source="test")
    b = await ps.add_link(pool, 22, "500", source="test")

    async def of(player: int | None) -> list[int]:
        return [r["chat_no"] for r in await pool.fetch(
            "SELECT chat_no FROM players_v_player_chats WHERE player_id = $1 ORDER BY chat_no", player)]

    assert (await of(a.player_id), await of(b.player_id)) == ([1, 2], [3])
    await ps.add_link(pool, 22, "100", source="test")  # the players are joined: the chats follow by themselves
    assert await of(a.player_id) == [1, 2, 3] and await of(b.player_id) == []
