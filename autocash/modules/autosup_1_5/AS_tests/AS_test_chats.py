"""The part «Chat» of Autosup 1.5 (D-AS-55): the facts of a dialog, the history, the flag «duplicate»."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.pool import hours
from autocash.modules.autosup_1_5 import AS_chats
from autocash.modules.autosup_1_5 import AS_contract as AS15
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players import players_contract as players
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system import TS_contract as TS
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, started, wait_for

PLAYER, TWIN, SUPPORT, ADMIN = 9901, 9902, 9903, 9904
NOW = datetime.now(UTC).replace(microsecond=0)


def ago(hours_: float) -> datetime:
    return NOW - timedelta(hours=hours_)


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}, "ticket_system": {},
                         "autosup_1_5": {"config": {}}}
    return config


@pytest.fixture
def make(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> Any:
    async def _make(accounts: tuple[int, ...] = (ACCOUNT,)) -> tuple[App, AS_chats.Chats]:
        for user in (PLAYER, TWIN, SUPPORT, ADMIN):
            if user not in fake.chats:
                fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
        mod = Autosup15Module()
        app = await started(app_factory(cfg=cfg, accounts=accounts, modules=[
            RoleManagerModule({PLAYER: "user", TWIN: "user", SUPPORT: "support", ADMIN: "admin"}), PlayersModule(),
            OrdersModule(), TicketSystemModule(), mod]))
        await app.db.pool.executemany("INSERT INTO accounts (account_id, name, kind) VALUES ($1, 'a', 'user') "
                                      "ON CONFLICT DO NOTHING", [(ACCOUNT,), (ACC2,)])
        return app, mod.chats
    return _make


class Base:
    """Messages put straight into the base, with any time: the part reads nothing else."""

    def __init__(self, app: App) -> None:
        self.app, self.seq = app, 1000

    async def say(self, tg: int, at: datetime, *, acc: int = ACCOUNT, by: str = "in", text: str = "текст",
                  command: bool = False) -> int:
        """by: in - the user; human - the account by hand; else - the module of the task that sent it."""
        self.seq += 1
        pool = self.app.db.pool
        async with pool.acquire() as conn:
            await self.app.db.ensure_partitions(conn, [at.timestamp()])
            await conn.execute(
                "INSERT INTO messages (scope_id, chat_id, msg_id, version, msg_date, trace_id, account_id, event, "
                "policy, origin, sender_id, received_at, text, is_command, sorted_at) VALUES ($1, $2, $3, 0, $4, "
                "gen_random_uuid(), $1, 'new', 'full', $5, $6, $4, $7, $8, now())", acc, tg, self.seq, at,
                {"in": "external", "human": "human"}.get(by, "system"), tg if by == "in" else acc, text, command)
            if by not in ("in", "human", "?"):
                await self.task(tg, acc, by, self.seq)
        return self.seq

    async def task(self, tg: int, acc: int, module: str, msg: int, action: str = "send") -> None:
        await self.app.db.pool.execute(
            "INSERT INTO outbound_tasks (trace_id, dedup_key, module, kind, priority, chat_id, text, random_id, "
            "account_id, action, status, finished_at, delivered_msg_id, target_msg_id) VALUES (gen_random_uuid(), "
            "$1, $2, 'client_reply', 5, $3, '', 1, $4, $5, 'delivered', now(), $6, $7)", f"t:{acc}:{msg}:{action}",
            module, tg, acc, action, msg if action == "send" else None, msg if action == "delete" else None)

    async def delete(self, msg: int, acc: int = ACCOUNT) -> None:
        await self.app.db.pool.execute(
            "INSERT INTO message_deletions (scope_id, chat_id, msg_id, account_id, trace_id, deleted_at) "
            "VALUES ($1, 0, $2, $1, gen_random_uuid(), now())", acc, msg)


async def chat(app: App, tg: int = PLAYER, acc: int = ACCOUNT) -> dict[str, Any]:
    found = await AS15.chat_of(app.db.pool, tg, acc)
    assert found is not None
    return found


# ---- the chats -------------------------------------------------------------------------------------------------------
async def test_off_by_default_then_the_stored_dialogs_become_chats_once(make: Any, fake: FakeTelegram) -> None:
    app, _ = await make()
    base = Base(app)
    await base.say(TWIN, ago(30))
    await base.say(PLAYER, ago(50))
    await base.say(PLAYER, ago(49), by="human")
    await base.say(777000, ago(5))  # the service account of Telegram
    fake.post(PLAYER, PLAYER, "новое сообщение")
    await app.idle()
    assert await app.db.pool.fetchval("SELECT count(*) FROM as15_chats") == 0

    fake.post(SUPPORT, SUPPORT, "/chats on")  # no rights: silence
    fake.post(ADMIN, ADMIN, "/chats on")
    await wait_for(lambda: any("Чаты Autosup 1.5 включены" in t for _, c, t, _ in fake.sent if c == ADMIN), what="on")
    await wait_for(lambda: app.db.pool.fetchval("SELECT 1 FROM as15_chat_cursor"), 30, "the stored dialogs")
    one, two = await chat(app), await chat(app, TWIN)
    assert one["chat_no"] == 1 and two["chat_no"] == 2  # by the time of the first message
    assert one["first_in_at"] == ago(50) and one["last_in_at"] > ago(1) and one["role"] == "user"
    assert not [c for _, c, _, _ in fake.sent if c == SUPPORT]
    # ... and new dialogs join by themselves; the user has the list of his chats in players.
    await base.say(PLAYER, ago(0), acc=ACC2)
    await wait_for(lambda: AS15.chat_of(app.db.pool, PLAYER, ACC2), 30, "the chat on the other account")
    assert [r["account_id"] for r in await players.chats_of(app.db.pool, [PLAYER])] == [ACCOUNT, ACC2]
    assert await app.db.pool.fetchval("SELECT count(*) FROM errors") == 0
    fake.post(ADMIN, ADMIN, "/chats")
    await wait_for(lambda: any("Чатов: " in t for _, c, t, _ in fake.sent if c == ADMIN), what="the state")


async def test_the_time_of_the_answer_and_who_gave_it(make: Any) -> None:
    app, chats = await make()
    base = Base(app)
    await base.say(PLAYER, ago(5))
    await base.say(PLAYER, ago(4.9))
    await base.say(PLAYER, ago(4.8), by="away")  # not an answer
    await base.say(PLAYER, ago(4.7), by="human", text="/asd15", command=True)  # neither
    await chats.sync()
    c = await chat(app)
    assert c["waiting_since"] == ago(5) and c["answered_at"] is None
    await base.say(PLAYER, ago(4), by="autosup_1_5")
    await base.say(PLAYER, ago(3.9), by="human")  # goes on writing: the answer was before
    await chats.sync()
    c = await chat(app)
    assert (c["waiting_since"], c["answer_s"], c["answered_by"]) == (None, 3600, "autosup")
    await base.say(PLAYER, ago(2))
    await base.say(PLAYER, ago(1.5), by="human")
    await base.say(PLAYER, ago(1))
    await chats.sync()
    c = await chat(app)
    assert (c["waiting_since"], c["answer_s"], c["answered_by"]) == (ago(1), 1800, "human")
    # The message of the system is in the base before its task is finished: it is looked at again.
    msg = await base.say(PLAYER, datetime.now(UTC), by="?")
    await chats.sync()
    assert (await chat(app))["waiting_since"] == ago(1)
    await base.task(PLAYER, ACCOUNT, "autosup_1_5", msg)
    await chats.sync()  # no new message since
    c = await chat(app)
    assert (c["waiting_since"], c["answered_by"]) == (None, "autosup")


async def test_work_hours_block_and_limited_account(make: Any, cfg: dict[str, Any], tmp_path: Path) -> None:
    folder = tmp_path / "acc" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    at = ago(3).astimezone(hours.MSK)
    (folder / "account.yaml").write_text(f"work_days: [{hours.DAYS[(at.weekday() + 3) % 7]}]\n", encoding="utf-8")
    cfg.setdefault("pool", {})["accounts_dir"] = str(tmp_path / "acc")
    app, chats = await make()
    base, pool = Base(app), app.db.pool
    await base.say(PLAYER, ago(3))
    await chats.sync()
    c = await chat(app)
    assert c["in_work_hours"] is False and c["can_write"] == "yes"
    await pool.execute("INSERT INTO dialog_marks (account_id, chat_id, mark, at) "
                       "VALUES ($1, $2, 'USER_IS_BLOCKED', $3)", ACCOUNT, PLAYER, ago(2))
    await chats._sweep()
    assert (await chat(app))["can_write"] == "blocked"
    await base.say(PLAYER, ago(1))  # he writes again: not blocked any more
    await chats.sync()
    assert (await chat(app))["can_write"] == "yes"
    await pool.execute("UPDATE accounts SET state = 'restricted' WHERE account_id = $1", ACCOUNT)
    assert (await chat(app))["can_write"] == "account"


async def test_the_states_of_the_mel_id_and_the_search(make: Any) -> None:
    app, chats = await make()
    base, pool = Base(app), app.db.pool
    await base.say(PLAYER, ago(3))
    await base.say(TWIN, ago(80))
    await chats.sync()
    no = (await chat(app))["chat_no"]
    assert (await chat(app))["mel_state"] == "none"
    await players.add_link(pool, PLAYER, "5550001234", source="test", at=ago(100))
    await chats._sweep()
    c = await chat(app)
    assert (c["mel_id"], c["mel_state"]) == ("5550001234", "not_pinned")
    await AS15.set_pinned(pool, no, "5550001234", 77)
    assert (await chat(app))["mel_state"] == "pinned"
    await AS15.set_pinned(pool, no, "5550009999", 78)
    assert (await chat(app))["mel_state"] == "other_pinned"
    await AS15.set_pinned(pool, no, None)
    assert (await chat(app))["mel_state"] == "not_pinned"

    async def nos(**by: Any) -> list[int]:
        return [r["chat_no"] for r in await AS15.find_chats(pool, **by)]

    other = (await chat(app, TWIN))["chat_no"]
    assert await nos(tg_id=PLAYER) == await nos(mel_id="5550001234") == await nos(since=ago(10)) == [no]
    assert await nos(account_id=ACCOUNT) == [no, other] and await nos(until=ago(50)) == [other]


# ---- the history -----------------------------------------------------------------------------------------------------
async def test_deletions_seen_live(make: Any) -> None:
    app, chats = await make()
    base = Base(app)
    first = await base.say(PLAYER, ago(5))
    await chats.sync()
    assert (await chat(app))["history"] == "unknown"  # nothing to compare with
    second = await base.say(PLAYER, ago(1))
    await chats.sync()
    assert (await chat(app))["history"] == "whole"
    # QuickKast cleans up after itself: not a deletion. Its task may be written after the deletion.
    quick = await base.say(PLAYER, ago(0.9), by="human", text="x")
    await base.delete(quick)
    await chats.sync()
    assert (await chat(app))["history"] == "partial"
    await base.task(PLAYER, ACCOUNT, "quickkast", quick, "delete")
    await chats._sweep()
    assert (await chat(app))["history"] == "whole"

    await base.delete(first)
    await chats.sync()
    c = await chat(app)
    assert c["history"] == "partial" and c["deletion_found_at"] is not None
    await base.delete(second)
    await chats.sync()
    assert (await chat(app))["history"] == "full"
    await base.say(PLAYER, datetime.now(UTC) + timedelta(seconds=5))  # a new message changes nothing of the past
    await chats.sync()
    assert (await chat(app))["history"] == "full"
    kept = await app.db.pool.fetch("SELECT text, deleted_at FROM as15_v_chat_messages WHERE msg_id = $1", first)
    assert kept[0]["text"] == "текст" and kept[0]["deleted_at"] is not None  # the base keeps the deleted message


@pytest.mark.parametrize(("left", "state"), [((0, 1, 2), "whole"), ((0, 2), "partial"), ((), "full")])
async def test_deletions_missed_while_autocash_did_not_work(
        make: Any, fake: FakeTelegram, left: tuple[int, ...], state: str) -> None:
    fake.add_chat(PLAYER, "private", "player", members=(ACCOUNT,))
    old = [fake.post(PLAYER, PLAYER, f"старое {i}", date=ago(30 - i)) for i in range(3)]  # nobody is connected yet
    for i, msg in enumerate(old):
        msg.deleted = i not in left
    app, chats = await make()
    base = Base(app)
    for i, msg in enumerate(old):
        base.seq = msg.id_for(ACCOUNT) - 1
        await base.say(PLAYER, ago(30 - i))
    await chats.sync()
    await chats.check_next()
    assert fake.calls["getHistory"] == 0  # he has not written yet
    fake.post(PLAYER, PLAYER, "я вернулся")
    await wait_for(lambda: app.db.pool.fetchval("SELECT 1 FROM messages WHERE text = 'я вернулся'"), what="stored")
    await chats.sync()
    await chats.check_next()
    assert (await chat(app))["history"] == state
    calls = fake.calls["getHistory"]
    await chats.check_next()
    assert fake.calls["getHistory"] == calls  # once per start


# ---- the flag «duplicate» --------------------------------------------------------------------------------------------
def test_the_present_talk() -> None:
    gap = timedelta(hours=3)
    assert AS_chats.talk({}, gap) == (None, None, set())
    assert AS_chats.talk({1: [ago(9), ago(2)], 2: [ago(1)]}, gap) == (1, ago(2), {2})
    assert AS_chats.talk({1: [ago(5)], 2: [ago(2)]}, gap) == (2, ago(2), set())  # three hours of silence between
    # He wrote first into 1 and goes on in 2: the talk is still the same one, though 1 is quiet for five hours.
    assert AS_chats.talk({1: [ago(6)], 2: [ago(4), ago(2), ago(0)]}, gap) == (1, ago(6), {2})


async def appeal(app: App, tg: int = PLAYER, acc: int = ACCOUNT, **kw: Any) -> int:
    async with app.db.pool.acquire() as conn:
        return await TS.open(conn, tg, acc, origin="pool", actor="AS15", **kw)


async def flags(app: App, appeal_id: int) -> list[str]:
    return list(await app.db.pool.fetchval("SELECT flags FROM ts_v_appeals WHERE id = $1", appeal_id))


async def test_the_second_chat_gets_the_flag_and_loses_it_after_the_silence(
        make: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    app, chats = await make()
    base = Base(app)
    await base.say(PLAYER, ago(2))
    await base.say(PLAYER, ago(1), acc=ACC2)
    await base.say(PLAYER, ago(0.5))  # and again into the first one: it stays the first
    a, b = await appeal(app), await appeal(app, acc=ACC2)
    await chats.sync()
    await chats.flags()
    await chats.flags()
    assert (await flags(app, a), await flags(app, b)) == ([], ["duplicate"])
    row = await app.db.pool.fetchrow("SELECT source, reason FROM ts_v_appeal_flags")
    assert row["source"] == "chat" and "первым написал в чат №1" in row["reason"]

    class Later(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> Any:
            return NOW + timedelta(hours=2.6)  # 3.1 hours after his last message

    monkeypatch.setattr(AS_chats, "datetime", Later)
    await chats.flags()
    assert await flags(app, b) == []
    monkeypatch.undo()
    await chats.flags()  # he writes into several chats again: a new row, the old one is the history
    assert await flags(app, b) == ["duplicate"]
    assert await app.db.pool.fetchval("SELECT count(*) FROM ts_v_appeal_flags WHERE appeal_id = $1", b) == 2


async def test_two_telegrams_of_one_player_are_a_duplicate_once_he_is_known(make: Any) -> None:
    app, chats = await make()
    base, pool = Base(app), app.db.pool
    await base.say(PLAYER, ago(2))
    await base.say(TWIN, ago(1))  # the same account
    a, b = await appeal(app), await appeal(app, TWIN)
    await chats.sync()
    await chats.flags()
    assert (await flags(app, a), await flags(app, b)) == ([], [])
    await players.add_link(pool, PLAYER, "5550001234", source="test")
    await players.add_link(pool, TWIN, "5550001234", source="test")
    await chats.flags()
    assert (await flags(app, a), await flags(app, b)) == ([], ["duplicate"])


async def test_who_is_not_a_duplicate(make: Any) -> None:
    app, chats = await make()
    base, pool = Base(app), app.db.pool
    for tg in (SUPPORT, PLAYER, TWIN):
        await base.say(tg, ago(2))
        await base.say(tg, ago(1), acc=ACC2)
    staff, sent, player = (await appeal(app, SUPPORT, ACC2), await appeal(app, PLAYER, ACC2),
                           await appeal(app, TWIN, ACC2))
    debug = await appeal(app, 9999, ACC2, debug=True)
    await AS15.add_redirect(pool, PLAYER, ACC2)  # Autosup sent him there itself
    await chats.sync()
    await chats.flags()
    assert [await flags(app, x) for x in (staff, sent, player, debug)] == [[], [], ["duplicate"], []]
    # The other account is a bot: the chats of the support bot do not count.
    await pool.execute("UPDATE accounts SET kind = 'bot' WHERE account_id = $1", ACC2)
    await chats.flags()
    assert await flags(app, player) == []


async def test_switched_off_the_flags_are_taken_off(make: Any) -> None:
    app, _ = await make()
    base = Base(app)
    await base.say(PLAYER, ago(2))
    await base.say(PLAYER, ago(1), acc=ACC2)
    b = await appeal(app, acc=ACC2)
    await app.switches.set("chats", True, None)
    await wait_for(lambda: app.db.pool.fetchval("SELECT flags = ARRAY['duplicate'] FROM ts_v_appeals WHERE id = $1", b),
                   30, "the flag")
    status = await app.db.pool.fetchval("SELECT status FROM ts_v_appeals WHERE id = $1", b)
    assert status == "open"  # the flag alone stops nothing yet
    await app.switches.set("chats", False, None)
    await wait_for(lambda: app.db.pool.fetchval("SELECT flags = '{}' FROM ts_v_appeals WHERE id = $1", b), 30, "off")
