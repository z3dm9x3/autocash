"""DRP: the folder Send <-> Saved Messages of a pool account, on the fake Telegram and a real PostgreSQL
(DRP_readme.md, D-DRP-1, D-SVS-1)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.outbox.OBX_tasks import OutboundDraft, insert_outbound
from autocash.modules.drop.DRP_module import DropModule, skipped, tz_body, write_tz
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import started, wait_for


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    config["modules"] = {"drop": {"config": {"root": str(tmp_path / "accounts"), "poll_s": 0.1,
                                             "tz_dir": str(tmp_path / "knowledge" / "tasks")}}}
    return config


async def drp_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> tuple[App, Path]:
    fake.add_chat(ACCOUNT, "private", "Saved Messages", members=(ACCOUNT,))
    module = DropModule()
    app = await started(app_factory(cfg=cfg, modules=[module]))
    folder = await module.folder(ACCOUNT)
    return app, folder


def saved(fake: FakeTelegram) -> list[FakeMessage]:
    return [m for m in fake.chats[ACCOUNT].messages if not m.deleted]


def files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


async def test_a_file_put_into_send_goes_to_saved_once_with_priority_10(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, folder = await drp_app(app_factory, fake, cfg)
    assert folder.name == "Send" and folder.parent.name.startswith(str(ACCOUNT))
    (folder / "кейсы.md").write_bytes("реестр".encode())
    await wait_for(lambda: len(saved(fake)) == 1, what="the file in Saved Messages")
    msg = saved(fake)[0]
    assert (msg.file_name, msg.media_type, msg.sender_id) == ("кейсы.md", "document", ACCOUNT)
    task = await app.db.pool.fetchrow("SELECT priority, dialog_account_id, file_path FROM outbound_tasks")
    assert (task["priority"], task["dialog_account_id"]) == (10, ACCOUNT)
    assert task["file_path"] == str(folder / "кейсы.md")
    # The message comes back as an event: claimed by its name, nothing is downloaded, nothing goes again.
    await wait_for(lambda: app.db.pool.fetchval("SELECT msg_id FROM drp_files"), what="the echo claimed")
    assert await app.db.pool.fetchval("SELECT msg_id FROM drp_files") == msg.id_for(ACCOUNT)
    (folder / "кейсы.md").touch()  # a new time, the same content: not sent again
    (folder / "copy.md").write_bytes("реестр".encode())  # the same content under another name: neither
    await asyncio.sleep(1.0)  # several looks at the folder
    assert len(saved(fake)) == 1
    assert files(folder) == ["copy.md", "кейсы.md"]
    # Later a file of the same name comes from the phone: not taken for our echo, downloaded beside.
    fake.files["кейсы.md"] = "с телефона".encode()
    fake.post(ACCOUNT, ACCOUNT, "", media_type="document", file_name="кейсы.md")
    await wait_for(lambda: "кейсы (1).md" in files(folder), what="the file from the phone")


async def test_a_file_in_saved_is_downloaded_into_send_and_not_sent_back(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, folder = await drp_app(app_factory, fake, cfg)
    fake.files["скрин.jpg"] = b"\xff\xd8 picture"
    fake.post(ACCOUNT, ACCOUNT, "", media_type="document", file_name="скрин.jpg")
    await wait_for(lambda: "скрин.jpg" in files(folder), what="the file downloaded")
    assert (folder / "скрин.jpg").read_bytes() == b"\xff\xd8 picture"
    await wait_for(lambda: app.db.pool.fetchrow("SELECT 1 FROM drp_files"), what="the file noted")
    row = await app.db.pool.fetchrow("SELECT direction, name FROM drp_files")
    assert (row["direction"], row["name"]) == ("in", "скрин.jpg")
    await asyncio.sleep(1.0)  # several looks at the folder: the downloaded file is not sent back
    assert len(saved(fake)) == 1
    assert not [p for p in (folder / ".drp_tmp").iterdir()]

    # The same name, another content: a second file beside the first one.
    fake.files["скрин.jpg"] = b"\xff\xd8 another"
    fake.post(ACCOUNT, ACCOUNT, "", media_type="document", file_name="скрин.jpg")
    await wait_for(lambda: "скрин (1).jpg" in files(folder), what="the second file")
    # A text message and a message without a file are not downloaded.
    fake.post(ACCOUNT, ACCOUNT, "просто заметка")
    await asyncio.sleep(0.5)
    assert files(folder) == ["скрин (1).jpg", "скрин.jpg"]


async def test_partial_hidden_and_big_files_are_not_sent(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    cfg["modules"]["drop"]["config"]["max_mb"] = 0.001  # ~1 KB
    _, folder = await drp_app(app_factory, fake, cfg)
    (folder / "big.bin").write_bytes(b"x" * 5000)
    (folder / "load.crdownload").write_bytes(b"x")
    (folder / ".hidden").write_bytes(b"x")
    (folder / "small.txt").write_bytes(b"ok")
    await wait_for(lambda: len(saved(fake)) == 1, what="the small file")
    await asyncio.sleep(0.5)
    assert [m.file_name for m in saved(fake)] == ["small.txt"]
    assert skipped("~$doc.docx") and skipped("a.tmp") and not skipped("a.pdf")


def test_tz_body_and_numbers(tmp_path: Path) -> None:
    assert tz_body("тз сделать отчёт") == "сделать отчёт"
    assert tz_body("ТЗ\nстрока 1\nстрока 2 ") == "строка 1\nстрока 2"
    assert tz_body("Тз  два пробела") == "два пробела"
    for text in ("тзсделать", "тз", "тз   ", "tz сделать", "это тз сделать", "", None):
        assert tz_body(text) is None, text
    folder = tmp_path / "tasks"
    assert write_tz(folder, "раз").name == "tz-1.txt"  # the folder is created
    (folder / "tz-7.txt").write_text("x", encoding="utf-8")
    (folder / "заметка.txt").write_text("x", encoding="utf-8")
    assert write_tz(folder, "два").name == "tz-8.txt"  # after the biggest number
    assert (folder / "tz-8.txt").read_text(encoding="utf-8") == "два"


async def test_a_tz_text_in_saved_becomes_a_numbered_file(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], tmp_path: Path) -> None:
    app, folder = await drp_app(app_factory, fake, cfg)
    tasks = tmp_path / "knowledge" / "tasks"
    fake.post(ACCOUNT, ACCOUNT, "тз Первое задание\nвторая строка")
    await wait_for(lambda: (tasks / "tz-1.txt").exists(), what="tz-1.txt")
    assert (tasks / "tz-1.txt").read_text(encoding="utf-8") == "Первое задание\nвторая строка"
    fake.post(ACCOUNT, ACCOUNT, "ТЗ второе")
    await wait_for(lambda: (tasks / "tz-2.txt").exists(), what="tz-2.txt")
    assert (tasks / "tz-2.txt").read_text(encoding="utf-8") == "второе"
    # Not a ТЗ: no space after «тз», a plain note; nothing goes to Send or to Telegram.
    fake.post(ACCOUNT, ACCOUNT, "тзнет")
    fake.post(ACCOUNT, ACCOUNT, "просто заметка")
    await asyncio.sleep(0.5)
    assert sorted(p.name for p in tasks.iterdir()) == ["tz-1.txt", "tz-2.txt"]
    assert files(folder) == []
    rows = await app.db.pool.fetch("SELECT name FROM drp_tz ORDER BY name")
    assert [r["name"] for r in rows] == ["tz-1.txt", "tz-2.txt"]


async def test_the_table_of_saved_sync_is_renamed(app: App) -> None:
    """A database of the old module: svs_files with its rows becomes drp_files (DRP_migrations/001_drp.sql)."""
    sql = (Path(__file__).parents[1] / "DRP_migrations" / "001_drp.sql").read_text(encoding="utf-8")
    async with app.db.pool.acquire() as conn:
        # A schema of its own, rolled back at the end: the tables of the test database are not touched.
        tr = conn.transaction()
        await tr.start()
        await conn.execute("CREATE SCHEMA drp_old; SET LOCAL search_path TO drp_old")
        await conn.execute(
            "CREATE TABLE svs_files (id bigserial PRIMARY KEY, account_id bigint NOT NULL, sha256 text NOT NULL, "
            "name text NOT NULL, size bigint NOT NULL, direction text NOT NULL, msg_id bigint, task_id bigint, "
            "at timestamptz NOT NULL DEFAULT now(), UNIQUE (account_id, sha256))")
        await conn.execute("CREATE INDEX svs_files_name ON svs_files (account_id, name)")
        await conn.execute("INSERT INTO svs_files (account_id, sha256, name, size, direction) "
                           "VALUES (1, 'h', 'a.txt', 3, 'out')")
        await conn.execute(sql)
        assert await conn.fetchval("SELECT to_regclass('svs_files')") is None
        assert await conn.fetchval("SELECT name FROM drp_files") == "a.txt"
        assert await conn.fetchval("SELECT to_regclass('drp_tz')") is not None
        await conn.execute(sql)  # again: nothing breaks
        await tr.rollback()


async def test_a_file_from_the_disk_needs_an_account(app: App) -> None:
    async with app.db.pool.acquire() as conn:
        with pytest.raises(ValueError):
            await insert_outbound(conn, OutboundDraft(chat_id=ACCOUNT, text="", rule="t", file_path="C:/x"),
                                  parent_trace_id=None, module="t", ttl_s=60, config_version="v")
