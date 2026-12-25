"""Autosup 1.5 is a full copy of 1.0 that lives beside it (D-AS-54): the same directories, off by default, one
version per account and per dialog, an open appeal of 1.0 left alone."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App, module_migrations
from autocash.core.pool import hours
from autocash.core.storage.pg import Database
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.autosup_1_0.AW.AW_module import AwayModule
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

PLAYER, SUPPORT, ADMIN = 9801, 9802, 9803
TOPIC = "Какой у вас вопрос?"
AWAY = "Сейчас нерабочее время"
DIRECTORIES = ("categories", "case_types", "steps", "stages", "transitions", "triggers", "answers", "words", "phrases",
               "variants")
NOT_COPIED = {"drive", "id_map", "legacy_appeals", "legacy_messages"}


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    common = {"open_wait_s": 0.3, "reply_wait_s": 0.3, "greetings": ["Здравствуйте!"]}
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}, "ticket_system": {},
                         "autosup_1_0": {"config": {"accounts": [], **common}},
                         "autosup_1_5": {"config": {"accounts": [ACCOUNT], **common}}}
    return config


async def both(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], *more: Any) -> App:
    for user in (PLAYER, SUPPORT, ADMIN):
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    return await started(app_factory(cfg=cfg, modules=[
        RoleManagerModule({PLAYER: "user", SUPPORT: "support", ADMIN: "admin"}), PlayersModule(), OrdersModule(),
        TicketSystemModule(), *more, Autosup10Module(), Autosup15Module()]))


def to(fake: FakeTelegram, user: int = PLAYER) -> list[str]:
    return [text for _, chat, text, _ in fake.sent if chat == user]


def count(fake: FakeTelegram, text: str, user: int = PLAYER) -> int:
    return sum(text in t for t in to(fake, user))


async def number(app: App, view: str) -> int:
    return int(await app.db.pool.fetchval(f"SELECT count(*) FROM {view} WHERE tg_id = $1", PLAYER))


async def test_the_directories_and_the_tables_are_those_of_1_0(pg_dsn: str) -> None:
    db = Database(pg_dsn)
    await db.connect()
    try:
        await db.migrate(*module_migrations([Autosup10Module(), Autosup15Module()]))

        async def rows(table: str) -> list[str]:
            return sorted(json.dumps(json.loads(r[0]), sort_keys=True, ensure_ascii=False)
                          for r in await db.pool.fetch(f"SELECT to_jsonb(t)::text FROM {table} t"))

        for name in DIRECTORIES:
            old = await rows(f"as1_{name}")
            assert old and await rows(f"as15_{name}") == old, name

        async def tables(prefix: str) -> dict[str, set[tuple[str, str, str]]]:
            found: dict[str, set[tuple[str, str, str]]] = {}
            for r in await db.pool.fetch(
                    "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND starts_with(table_name, $1)", prefix):
                found.setdefault(r[0][len(prefix):], set()).add((r[1], r[2], r[3]))
            return found

        old_tables, new_tables = await tables("as1_"), await tables("as15_")
        assert {c[0] for c in new_tables.pop("v_debug")} == {c[0] for c in new_tables["debug"]}
        # The part «Chat» is of 1.5 only (D-AS-55).
        chats = {n for n in new_tables if n.startswith(("chat", "v_chat"))}
        assert chats == {"chats", "chat_deletions", "chat_redirects", "chat_cursor", "v_chats", "v_chat_appeals",
                         "v_chat_messages"}
        kept = {n: c for n, c in new_tables.items() if n not in chats}
        assert kept == {n: c for n, c in old_tables.items() if n not in NOT_COPIED | {"v_drive"}}
        # The next trigger added gets a free number.
        assert await db.pool.fetchval("SELECT nextval(pg_get_serial_sequence('as15_triggers', 'id')) > "
                                      "(SELECT max(id) FROM as15_triggers)")
    finally:
        await db.close()


async def test_off_by_default_then_as15_on_answers_and_1_0_has_no_appeal(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await both(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    await app.idle()
    assert to(fake) == [] and await app.db.pool.fetchval("SELECT count(*) FROM ts_appeals") == 0

    fake.post(SUPPORT, SUPPORT, "/as15 on")  # no rights: nothing in the chat, the switch stays off
    await app.idle()
    assert to(fake, SUPPORT) == [] and not app.switches.is_on("as15")

    fake.post(ADMIN, ADMIN, "/as15")
    await wait_for(lambda: count(fake, "Autosup 1.5 выключен", ADMIN) == 1, what="the state")
    fake.post(ADMIN, ADMIN, "/as15 on")
    await wait_for(lambda: count(fake, "Autosup 1.5 включён", ADMIN) == 1, what="turned on")
    assert app.switches.is_on("as15") and not app.switches.get("as15").site  # type: ignore[union-attr]
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    await wait_for(lambda: count(fake, TOPIC) == 1, timeout=30, what="the answer of 1.5")
    assert (await number(app, "as15_v_appeals"), await number(app, "as1_v_appeals")) == (1, 0)
    task = await app.db.pool.fetchrow("SELECT module, dedup_key FROM outbound_tasks WHERE rule = 'as15.ASK-TOPIC'")
    assert task["module"] == "autosup_1_5" and task["dedup_key"].startswith("as15:")
    assert await app.db.pool.fetchval("SELECT actor FROM ts_journal ORDER BY id LIMIT 1") == "AS15"


async def test_both_on_for_one_account_only_1_0_answers_once(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    cfg["modules"]["autosup_1_0"]["config"]["accounts"] = [ACCOUNT]
    app = await both(app_factory, fake, cfg)
    await app.switches.set("as15", True, None)
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    await wait_for(lambda: count(fake, TOPIC) == 1, timeout=30, what="the answer of 1.0")
    fake.post(ADMIN, ADMIN, "/as15")
    await wait_for(lambda: count(fake, "ведёт Autosup 1.0", ADMIN) == 1, what="the state names who leads")
    fake.post(PLAYER, ACCOUNT, "/asd15")  # not beside a working 1.0
    await wait_for(lambda: count(fake, "отвечает Autosup 1.0") == 1, what="the refusal of the debug")
    await app.idle()
    assert count(fake, TOPIC) == 1
    assert (await number(app, "as15_v_appeals"), await number(app, "as1_v_appeals")) == (0, 1)
    assert await number(app, "as15_debug") == 0


async def test_asd15_leads_alone_and_keeps_silent_under_asd(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], tmp_path: Path) -> None:
    today = datetime.now(hours.MSK).weekday()
    folder = tmp_path / "closed" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text(
        f'work_hours: "11:00-17:00"\nwork_days: [{", ".join(d for i, d in enumerate(hours.DAYS) if i != today)}]\n',
        encoding="utf-8")
    cfg.setdefault("pool", {})["accounts_dir"] = str(tmp_path / "closed")
    cfg["modules"]["away"] = {"config": {"away_text": AWAY, "templates_file": str(tmp_path / "away.json")}}
    app = await both(app_factory, fake, cfg, AwayModule())
    fake.post(PLAYER, ACCOUNT, "/asd15")  # /as15 is off: the debug works anyway
    await wait_for(lambda: count(fake, "Отладка AS 1.5 включена") == 1, timeout=30, what="debug on")
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    await wait_for(lambda: count(fake, TOPIC) == 1, timeout=30, what="the answer of the debug")
    await app.idle()
    assert count(fake, TOPIC) == 1 and count(fake, AWAY) == 0
    assert (await number(app, "as15_v_appeals"), await number(app, "as1_v_appeals")) == (1, 0)
    fake.post(PLAYER, ACCOUNT, "/asd15 off")
    await wait_for(lambda: count(fake, "Отладка выключена") == 1, timeout=30, what="debug off")

    await app.switches.set("as15", True, None)
    fake.post(PLAYER, ACCOUNT, "/asd")
    await wait_for(lambda: count(fake, "Отладка AS 1.0 включена") == 1, timeout=30, what="the debug of 1.0 on")
    fake.post(PLAYER, ACCOUNT, "/asd15")
    await wait_for(lambda: count(fake, "Сначала выключите её: /asd off") == 1, timeout=30, what="the refusal")
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    await wait_for(lambda: count(fake, TOPIC) == 2, timeout=30, what="the answer of 1.0")
    await app.idle()
    assert count(fake, TOPIC) == 2 and count(fake, AWAY) == 0
    assert (await number(app, "as15_v_appeals"), await number(app, "as1_v_appeals")) == (0, 1)


async def test_an_open_appeal_of_1_0_is_left_alone(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    app = await both(app_factory, fake, cfg)
    await app.switches.set("as15", True, None)
    pool = app.db.pool
    old = await pool.fetchval("INSERT INTO as1_appeals (tg_id, account_id, stage, status) "
                              "VALUES ($1, $2, 'HANDOVER', 'operator') RETURNING id", PLAYER, ACCOUNT)
    before = dict(await pool.fetchrow("SELECT * FROM ts_appeals WHERE id = $1", old))
    with caplog.at_level(logging.WARNING, logger="autocash.modules.autosup_1_5.AS_module"):
        fake.post(PLAYER, PLAYER, "Здравствуйте, депозит не пришёл")
        await wait_for(lambda: caplog.text.count(f"open appeal #{old}") == 1, timeout=30, what="the line of run.log")
        fake.post(PLAYER, ACCOUNT, "Добрый день")
        await wait_for(lambda: caplog.text.count(f"open appeal #{old}") == 2, timeout=30, what="the same for the start")
    await app.idle()
    assert dict(await pool.fetchrow("SELECT * FROM ts_appeals WHERE id = $1", old)) == before
    assert await pool.fetchval("SELECT count(*) FROM ts_appeals") == 1
    assert await pool.fetchval("SELECT count(*) FROM ts_appeal_messages") == 0
    assert to(fake) == [] and await pool.fetchval("SELECT count(*) FROM errors") == 0
