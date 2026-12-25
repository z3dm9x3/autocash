"""TZ-13 part 3: the store of the appeals of TS (TS_store, the SQL functions of TS 018) on a real PostgreSQL."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from autocash.core.storage.pg import Database
from autocash.modules.ticket_system import TS_store, TS_ticket

ROOT = Path(__file__).resolve().parents[4]
MIGRATIONS = {"players": ROOT / "autocash/modules/players/players_migrations",
              "ticket_system": ROOT / "autocash/modules/ticket_system/TS_migrations"}
P1, P2 = 9501, 9502  # players (TGID)
A1, A2 = 700, 701  # accounts of the pool
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


@pytest.fixture
async def db(pg_dsn: str) -> AsyncIterator[asyncpg.Pool]:
    database = Database(pg_dsn)
    await database.connect()
    await database.migrate(MIGRATIONS)
    yield database.pool
    await database.close()


async def _appeal(pool: Any, appeal_id: int) -> Any:
    return await pool.fetchrow("SELECT * FROM ts_v_appeals WHERE id = $1", appeal_id)


async def _channels(pool: Any, appeal_id: int) -> list[tuple[int, int, bool, bool]]:
    return [(r["tg_id"], r["account_id"], r["active"], r["open"]) for r in await pool.fetch(
        "SELECT * FROM ts_v_appeal_channels WHERE appeal_id = $1 ORDER BY tg_id, account_id", appeal_id)]


async def _found(pool: Any, appeal_id: int, deposit_id: int) -> int | None:
    async with pool.acquire() as conn, conn.transaction():
        f = json.loads((await _appeal(conn, appeal_id))["fields"])
        return await TS_store.update(conn, appeal_id, "AS1", fields={**f, "deposit_id": deposit_id})


async def test_open_take_case_and_journal(db: Any) -> None:
    async with db.acquire() as conn:
        a = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1", stage="GREET")
        assert await TS_store.find_open(conn, P1, A1) == a
        assert await TS_store.find_open(conn, P1, A2) is None
        assert await TS_store.take(conn, a, 10, NOW, "Здравствуйте", None, None)
        assert not await TS_store.take(conn, a, 10, NOW, "Здравствуйте", None, None)  # kept once
        assert await TS_store.said(conn, a, 11, NOW, "Пришлите ваш ID")
        await TS_store.update(conn, a, "AS1", category="DOP", case_type="DOP<30")
        await TS_store.close(conn, a, "done", "AS1")
    row = await _appeal(db, a)
    assert (row["category"], row["case_type"], row["status"], row["close_reason"]) == ("DOP", "DOP<30", "closed",
                                                                                      "done")
    assert await _channels(db, a) == [(P1, A1, True, False)]  # closed: the channel is free for a new appeal
    msgs = await db.fetch("SELECT msg_id, direction FROM ts_v_appeal_messages WHERE appeal_id = $1 ORDER BY msg_id", a)
    assert [(m["msg_id"], m["direction"]) for m in msgs] == [(10, "in"), (11, "out")]
    journal = [(r["field"], r["after"]) for r in await db.fetch(
        "SELECT field, after, actor FROM ts_journal WHERE entity = 'appeal' AND entity_id = $1 ORDER BY id", a)]
    assert journal == [("status", "open"), ("category", "DOP"), ("case_type", "DOP<30"), ("status", "closed")]
    async with db.acquire() as conn:
        assert await TS_store.find_open(conn, P1, A1) is None
        b = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
    assert b > a


async def test_one_player_two_accounts_one_order_is_one_appeal(db: Any) -> None:
    """3.4.2 / 3.4.3: a new channel - a new appeal; the same order found - merged into the smaller number."""
    async with db.acquire() as conn:
        a = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
        await TS_store.take(conn, a, 1, NOW, "депозит не пришёл")
        b = await TS_store.open(conn, P1, A2, origin="pool", actor="AS1")
        await TS_store.take(conn, b, 1, NOW + timedelta(minutes=5), "где деньги?")
    assert await _found(db, a, 777) is None  # the first one with the order: nothing to merge with
    assert await _found(db, b, 777) == a
    gone = await _appeal(db, b)
    assert (gone["status"], gone["merged_into"]) == ("merged", a)
    # The channel where the player wrote last answers.
    assert await _channels(db, a) == [(P1, A1, False, True), (P1, A2, True, True)]
    assert await db.fetchval("SELECT count(*) FROM ts_v_appeal_messages WHERE appeal_id = $1", a) == 2
    assert await db.fetchval("SELECT subject_kind || ':' || subject_id FROM ts_v_appeals WHERE id = $1", a) == \
        "deposit:777"
    async with db.acquire() as conn:
        assert await TS_store.find_open(conn, P1, A2) == a
        assert await TS_store.find_open(conn, P1, A1) == a  # he writes on the first account again: it answers
    assert await _channels(db, a) == [(P1, A1, True, True), (P1, A2, False, True)]


async def test_two_players_one_order_is_one_appeal(db: Any) -> None:
    """3.4.6: merging between players is allowed - one appeal with channels of both TGID."""
    async with db.acquire() as conn:
        a = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
        b = await TS_store.open(conn, P2, A1, origin="bot", actor="BS")
    await _found(db, a, 555)
    assert await _found(db, b, 555) == a
    assert {c[0] for c in await _channels(db, a)} == {P1, P2}


async def test_closed_and_debug_appeals_are_not_merged(db: Any) -> None:
    async with db.acquire() as conn:
        a = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
        d = await TS_store.open(conn, P2, A2, origin="pool", actor="AS1", debug=True)
    await _found(db, a, 999)
    async with db.acquire() as conn:
        await TS_store.close(conn, a, "done", "AS1")
        b = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
    assert await _found(db, d, 999) is None  # debug: never merged
    assert await _found(db, b, 999) is None  # the other one is closed
    assert (await _appeal(db, b))["status"] == "open"


async def test_merge_under_locks_without_deadlock(db: Any) -> None:
    """3.6: two merges of the same pair at once - both done, one after the other."""
    async with db.acquire() as conn:
        a = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
        b = await TS_store.open(conn, P1, A2, origin="pool", actor="AS1")

    async def merge(keep: int, gone: int) -> int:
        async with db.acquire() as conn, conn.transaction():
            return await TS_store.merge(conn, keep, gone, "test", "TS")

    assert await asyncio.gather(merge(a, b), merge(b, a)) == [a, a]
    assert (await _appeal(db, b))["merged_into"] == a


async def test_the_archive_is_read_only_and_tickets_stay_visible(db: Any) -> None:
    names = {r["relname"] for r in await db.fetch("SELECT relname FROM pg_class WHERE relname LIKE 'ts_legacy_%' "
                                                  "AND relkind = 'r'")}
    assert {"ts_legacy_appeals", "ts_legacy_tickets", "ts_legacy_appeal_messages", "ts_legacy_journal"} <= names
    with pytest.raises(asyncpg.RaiseError, match="read only"):
        await db.execute("DELETE FROM ts_legacy_appeals")
    cols = {r["column_name"] for r in await db.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'ts_v_tickets'")}
    assert {"code", "appeal_id", "tg_id", "mel_id", "legacy"} <= cols


async def test_a_ticket_of_a_new_appeal_takes_its_proof(db: Any) -> None:
    """The tickets live on the new store: an answer with the TicketID is a proof (protocol ticket.proof)."""
    async with db.acquire() as conn, conn.transaction():
        a = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
        t = await TS_ticket.create(conn, a, "withdrawal", P1, A1)
    proof = await TS_ticket.add_proof(db, t.code.lower(), -100500, 7, 8, 42, "photo")
    assert proof is not None
    assert await TS_ticket.add_proof(db, t.code, -100500, 7, 8, 42, "photo") is None  # once
    assert await db.fetchval("SELECT count(*) FROM protocol_runs WHERE protocol = 'ticket.proof'") == 1
    assert await db.fetchval("SELECT appeal_id FROM ts_v_tickets WHERE code = $1 AND NOT legacy", t.code) == a


async def test_flags_stand_are_cleared_and_keep_their_history(db: Any) -> None:
    """D-TS-19: a flag of a source stands once; set again later - a new row, the old one stays."""
    async with db.acquire() as conn:
        a = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1")
        assert (await _appeal(conn, a))["flags"] == []
        assert await TS_store.set_flag(conn, a, "duplicate", "chat", "писал в чат 1")
        assert not await TS_store.set_flag(conn, a, "duplicate", "chat", "ещё раз")
        assert await TS_store.set_flag(conn, a, "duplicate", "operator")  # another source has its own
        assert (await _appeal(conn, a))["flags"] == ["duplicate"]
        assert await TS_store.clear_flag(conn, a, "duplicate", "operator")
        assert (await _appeal(conn, a))["flags"] == ["duplicate"]  # the one of the chat stands
        assert await TS_store.clear_flag(conn, a, "duplicate", "chat", "тишина 3 ч")
        assert not await TS_store.clear_flag(conn, a, "duplicate", "chat")
        assert (await _appeal(conn, a))["flags"] == []
        assert await TS_store.set_flag(conn, a, "duplicate", "chat", "снова")
        assert not await TS_store.set_flag(conn, 999999, "duplicate", "chat")  # no such appeal
    rows = await db.fetch("SELECT reason, cleared_at IS NULL AS stands, clear_reason FROM ts_v_appeal_flags "
                          "WHERE appeal_id = $1 AND source = 'chat' ORDER BY id", a)
    assert [tuple(r) for r in rows] == [("писал в чат 1", False, "тишина 3 ч"), ("снова", True, None)]


async def test_a_debug_appeal_is_dropped_with_its_flags(db: Any) -> None:
    async with db.acquire() as conn:
        d = await TS_store.open(conn, P1, A1, origin="pool", actor="AS1", debug=True)
        await TS_store.set_flag(conn, d, "duplicate", "chat")
        await conn.execute("SELECT ts_drop_debug($1)", d)
    assert await db.fetchval("SELECT count(*) FROM ts_v_appeal_flags") == 0
