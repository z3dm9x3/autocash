"""TZ-03: a record PostgreSQL does not accept never stops the Uploader (D-UPL-2)."""

from __future__ import annotations

import asyncio
import time
from typing import ClassVar

from autocash.core.app import App
from autocash.core.record import MessageRecord
from autocash.core.uploader import repair
from autocash.modules.demo.module import DemoModule
from tests.acceptance.test_resilience import wait_for
from tests.conftest import BOT, KASSA, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.pgcluster import PgCluster

# A row trigger standing for any record PostgreSQL refuses: a word in the text, or one message number at all.
_POISON = """
CREATE FUNCTION test_poison() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.text LIKE '%poison%' OR NEW.msg_id = 777 OR (NEW.text LIKE '%reject-me%') THEN
        RAISE EXCEPTION 'test: refused';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER test_poison BEFORE INSERT ON messages FOR EACH ROW EXECUTE FUNCTION test_poison();
"""


async def _messages(app: App) -> list[dict[str, object]]:
    rows = await app.db.pool.fetch(
        "SELECT m.msg_id, m.text, m.repaired, t.status FROM messages m JOIN trace_inbound t USING (trace_id) "
        "WHERE m.chat_id = $1 ORDER BY m.ingest_id", KASSA)
    return [dict(r) for r in rows]


async def _kinds(app: App) -> list[str]:
    return [r["kind"] for r in await app.db.pool.fetch("SELECT kind FROM errors ORDER BY id")]


async def test_nul_in_text_is_fixed_and_the_batch_goes_on(app: App, fake: FakeTelegram) -> None:
    started = time.monotonic()
    for i in range(40):
        fake.post(KASSA, BOT, f"note {i}" + ("\x00 broken" if i == 17 else ""))
    await app.idle(timeout=30)
    assert time.monotonic() - started < 10
    rows = await _messages(app)
    assert [r["msg_id"] for r in rows] == list(range(1, 41))  # nothing lost, in order
    assert all(r["status"] == "processed" for r in rows)  # the modules got every one
    fixed = [r for r in rows if r["repaired"]]
    assert fixed == [{"msg_id": 18, "text": "note 17 broken", "repaired": "fixed", "status": "processed"}]
    await app.writer.flush()
    row = await app.db.pool.fetchrow("SELECT * FROM errors")
    assert row["kind"] == "ingest_fixed" and row["source"] == "uploader" and row["msg_id"] == 18
    assert "управляющие символы: text" in row["details"] and "\\u0000" in row["details"]
    assert row["chat_id"] == KASSA


class WantsAll(DemoModule):
    """Takes untyped messages too: the skeleton is typed by the rules, usually `unknown`."""

    subscriptions: ClassVar[list[str]] = ["*", "unknown"]

    def wants(self, record: MessageRecord) -> bool:
        return True


async def test_record_failing_after_repair_becomes_a_skeleton(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app = app_factory(modules=[WantsAll()])
    await app.start()
    await asyncio.wait_for(app.ready.wait(), 240)
    await app.db.pool.execute(_POISON)
    for i in range(10):
        fake.post(KASSA, BOT, f"note {i}" + (" poison" if i == 4 else ""))
    await app.idle(timeout=30)
    rows = await _messages(app)
    assert [r["msg_id"] for r in rows] == list(range(1, 11))
    skeleton = rows.pop(4)
    assert all(r["status"] == "processed" for r in rows)
    assert skeleton["text"] == repair.SKELETON_TEXT and skeleton["repaired"] == "skeleton"
    # The skeleton went through the sorter (untyped) to the module that takes such messages.
    done = await app.db.pool.fetchrow(
        "SELECT m.msg_type, t.status FROM messages m JOIN trace_module t USING (trace_id) WHERE m.msg_id = 5")
    assert (done["msg_type"], done["status"]) == ("unknown", "processed")
    await app.writer.flush()
    assert await _kinds(app) == ["ingest_skeleton"]


async def test_record_not_taken_even_as_a_skeleton_is_rejected(app: App, fake: FakeTelegram) -> None:
    await app.db.pool.execute(_POISON)
    fake.chats[KASSA].next_id = 776  # message 777 can not be stored at all
    for i in range(3):
        fake.post(KASSA, BOT, f"note {i}")
    await app.idle(timeout=30)
    ids = [r["msg_id"] for r in await _messages(app)]
    assert ids == [776, 778]
    await app.writer.flush()
    assert await _kinds(app) == ["ingest_rejected"]
    stats = await app.buffer.stats()
    assert stats["pending"] == 0  # the pipeline went on


async def test_connection_errors_still_wait_without_skeletons(
    app: App, fake: FakeTelegram, pg_cluster: PgCluster
) -> None:
    await asyncio.to_thread(pg_cluster.stop)
    try:
        for i in range(3):
            fake.post(KASSA, BOT, f"note {i}")
        await fake.drain()

        async def waiting() -> bool:
            stats = await app.buffer.stats()
            return bool(stats["waiting"] == {"DB_UNAVAILABLE": 3})

        await wait_for(waiting, 30)
    finally:
        await asyncio.to_thread(pg_cluster.start)
    await app.idle(timeout=60)
    rows = await _messages(app)
    assert [r["repaired"] for r in rows] == [None] * 3
    await app.writer.flush()
    assert await _kinds(app) == []


def test_repair_steps() -> None:
    p = {"text": "a\x00b\x07c\nd", "file_name": "f\x00.pdf", "features": [{"k\x00": "v\x01"}], "media_ref": None,
         "sender_id": 2**70, "reply_to": 5, "src_priority": 1, "msg_date": float("inf"), "edit_date": -5.0,
         "received_at": 1_700_000_000.0, "policy": "full"}
    assert repair.step_controls(p, None) == ["управляющие символы: text, file_name, features"]
    assert p["text"] == "abc\nd" and p["file_name"] == "f.pdf" and p["features"] == [{"k": "v"}]
    assert repair.step_truncate(p, 3) == ["текст обрезан: 5 → 3"] and p["text"] == "abc"
    assert repair.step_numbers(p, None) == ["числа вне bigint: sender_id"] and p["sender_id"] is None
    assert repair.step_dates(p, None) == ["даты вне диапазона: msg_date, edit_date"]
    assert p["msg_date"] == 1_700_000_000.0 and p["edit_date"] is None
    assert repair.step_controls(p, None) == []  # nothing left to change: no extra try
    s = repair.skeleton({**p, "chat_id": 1, "msg_id": 2, "kind": "message"})
    assert s["text"] == repair.SKELETON_TEXT and s["features"] is None and s["repaired"] == "skeleton"
    assert s["chat_id"] == 1 and s["msg_id"] == 2
