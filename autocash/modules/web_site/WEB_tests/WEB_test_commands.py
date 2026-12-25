"""WEB: a command typed in the search of the site (D-WEB-10) runs in Telegram as of the customer, once; its answer goes
back; off by default; what changes rights, an old request and an unknown command are refused."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg
import pytest

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.web_site import WEB_commands as W
from autocash.modules.web_site.WEB_module import WebSiteModule
from autocash.web.kassa_site.commands import PER_MINUTE, CommandData, CommandError
from autocash.web.kassa_site.server import read_only
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for

from .WEB_test_web import DEV, ask, web_app

PANEL = -5455


async def commands_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                       monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[App, WebSiteModule]:
    fake.echo = False  # as Telethon: no update about an own message
    monkeypatch.setattr(W, "ACCOUNT", ACCOUNT)
    fake.add_chat(PANEL, "group", "Control Panel", members=(ACCOUNT,))
    app, _, module = await web_app(app_factory, config, monkeypatch, tmp_path)
    app.store.directory.set_group(bare_group_id(PANEL), "command")
    app.store.directory.set_user(ACCOUNT, "admin")
    return app, module


async def test_a_command_of_the_site(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], pg_dsn: str,
                                     monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app, module = await commands_app(app_factory, fake, config, monkeypatch, tmp_path)
    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=2, init=read_only)
    try:
        site = CommandData(pool)

        async def run(token: str, text: str) -> dict[str, Any]:
            await site.add({"token": token, "text": text}, "test")
            await module.periodic()
            return await site.state(token)

        async def typed() -> int:
            return int(await app.db.pool.fetchval(
                "SELECT count(*) FROM outbound_tasks WHERE rule = 'web.command' AND status = 'delivered'"))

        off = await run("token-off", "/status")
        assert off == {"state": "refused", "answer": W.OFF}
        assert "включены" in await ask(fake, "/web cmd on", "команды из поиска сайта", DEV)
        for i, (text, why) in enumerate([("/web off", "только в Telegram"), ("/GROLE 1 kassa", "только в Telegram"),
                                         ("/nosuch", "Нет такой"), ("/sta**t**us", "не команда")]):
            said = await run(f"token-no{i}", text)
            assert said["state"] == "refused" and why in said["answer"], text
        assert await typed() == 0

        await run("token-help", "/status")
        await wait_for(typed, what="typed in Telegram")

        async def answered() -> str:
            await module.periodic()
            return str((await site.state("token-help"))["answer"])
        await wait_for(answered, timeout=30, what="the answer")
        await site.add({"token": "token-help", "text": "/status"}, "test")  # the request is repeated
        await module.periodic()
        assert await typed() == 1
        monkeypatch.setattr(W, "ANSWER_S", 0)
        await module.periodic()
        assert (await site.state("token-help"))["state"] == "done"

        # Autocash was down: the command of long ago is not run
        await site.add({"token": "token-old", "text": "/status"}, "test")
        await app.db.pool.execute("UPDATE web_commands SET created_at = now() - interval '2 minutes' "
                                  "WHERE token = 'token-old'")
        assert "не ответил" in (await site.state("token-old"))["answer"]
        await module.periodic()
        assert (await site.state("token-old"))["state"] == "refused" and await typed() == 1
        assert LOGS != PANEL
    finally:
        await pool.close()


async def test_a_wrong_request() -> None:
    site = CommandData(None)
    for body in ({"token": "x", "text": "/status"}, {"token": "token-0001", "text": "help"},
                 {"token": "token-0001", "text": "/a\n/b"}, {"token": "token-0001", "text": "/" + "a" * 500}):
        with pytest.raises(CommandError):
            await site.add(body, "test")
    import time
    site.times.extend([time.monotonic()] * PER_MINUTE)
    with pytest.raises(CommandError, match="часто"):
        await site.add({"token": "token-0001", "text": "/status"}, "test")
