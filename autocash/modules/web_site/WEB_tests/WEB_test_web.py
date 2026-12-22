"""WEB: /web on | off raises and folds the site of the kassas; only admin / dev (D-WEB-2); the state is the switch
`web` of the registry (D-CORE-1), the flag file follows it."""

from __future__ import annotations

import asyncio
import socket
from typing import Any

import pytest

from autocash import platform
from autocash.core.app import App
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.web_site.WEB_module import FLAG, RESTART_REQUEST, WebSiteModule
from tests.conftest import LOGS, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

DEV, MANAGER = 8002, 8003


class FakeSite:
    """Stands for the process of the site: a port that listens while the flag is there."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.server: asyncio.Server | None = None
        self.spawned = 0
        self.tasks: set[asyncio.Task[None]] = set()

    def spawn(self, module: WebSiteModule) -> None:
        self.spawned += 1
        task = asyncio.create_task(self.run(module))
        self.tasks.add(task)

    async def run(self, module: WebSiteModule) -> None:
        self.server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", self.port)
        while module.flag().exists():
            await asyncio.sleep(0.05)
        self.server.close()
        await self.server.wait_closed()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def web_app(app_factory: AppFactory, config: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
                  tmp_path: Any) -> tuple[App, FakeSite, WebSiteModule]:
    monkeypatch.setattr(platform, "_data", tmp_path)
    site = FakeSite(free_port())
    monkeypatch.setattr(WebSiteModule, "spawn", lambda self, port: site.spawn(self))
    config["modules"] = {"role_manager": {}, "web_site": {"config": {"port": site.port, "public_url": "https://x/"}}}
    module = WebSiteModule()
    app = await started(app_factory(cfg=config, modules=[RoleManagerModule({DEV: "dev", MANAGER: "manager"}), module]))
    return app, site, module


async def ask(fake: FakeTelegram, text: str, expect: str, sender: int = DEV) -> str:
    before = len(sent_by(fake, LOGS))
    fake.post(LOGS, sender, text)
    await wait_for(lambda: any(expect in t for _, t in sent_by(fake, LOGS)[before:]), timeout=30, what=text)
    return next(t for _, t in sent_by(fake, LOGS)[before:] if expect in t)


async def test_web_on_and_off(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                              monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    app, site, module = await web_app(app_factory, config, monkeypatch, tmp_path)
    assert "сайт свёрнут" in await ask(fake, "/web", "сайт")
    row = await app.db.pool.fetchrow("SELECT * FROM switches WHERE name = 'web'")
    assert (row["is_on"], row["site"], row["command"], row["title"]) == (False, False, "/web", "Сайт касс")
    text = await ask(fake, "/web on", "сайт поднят")
    assert "https://x/" in text and site.spawned == 1 and (tmp_path / FLAG).exists()
    assert app.switches.is_on("web") and await app.db.pool.fetchval(
        "SELECT changed_by FROM switches WHERE name = 'web'") == str(DEV)
    await wait_for(lambda: any("Сайт касс — включено" in t for _, t in sent_by(fake, LOGS)), timeout=30,
                   what="the card of the registry in logs")
    assert "уже поднят" in await ask(fake, "/web on", "уже поднят")
    assert site.spawned == 1
    await ask(fake, "/web off", "сайт свёрнут")
    assert not (tmp_path / FLAG).exists() and not await module.listening(site.port)
    assert not app.switches.is_on("web")


async def test_only_admin_and_dev(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                  monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    _, site, _ = await web_app(app_factory, config, monkeypatch, tmp_path)
    fake.post(LOGS, MANAGER, "/web on")
    fake.post(LOGS, PLAYER, "/web on")
    await ask(fake, "/web", "сайт свёрнут")  # the answer to the dev comes after: the others got none
    assert site.spawned == 0 and not (tmp_path / FLAG).exists()
    assert sum("сайт поднят" in t for _, t in sent_by(fake, LOGS)) == 0


async def test_a_site_that_is_on_and_silent_is_started_again(app_factory: AppFactory, fake: FakeTelegram,
                                                             config: dict[str, Any],
                                                             monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    app, site, module = await web_app(app_factory, config, monkeypatch, tmp_path)
    await module.periodic()
    assert site.spawned == 0  # off: nothing to raise
    await app.switches.set("web", True, DEV)  # on, but the computer was restarted: nothing listens
    await module.periodic()
    assert (tmp_path / FLAG).exists()  # the flag follows the switch
    await wait_for(lambda: site.spawned == 1, timeout=10, what="started again")
    await app.switches.set("web", False, DEV)
    await module.periodic()
    assert not (tmp_path / FLAG).exists()


async def test_the_flag_of_before_the_registry_is_migrated(app_factory: AppFactory, fake: FakeTelegram,
                                                           config: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
                                                           tmp_path: Any) -> None:
    (tmp_path / FLAG).write_text("on", "utf-8")  # the site was up before the registry
    app, site, module = await web_app(app_factory, config, monkeypatch, tmp_path)
    assert app.switches.is_on("web")
    await module.periodic()
    await wait_for(lambda: site.spawned == 1, timeout=10, what="kept up")
    await app.switches.set("web", False, DEV)
    await module.periodic()


async def test_the_site_asks_for_a_restart(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                           monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """D-WEB-3: the button of the sync writes rac.request; the module takes it like /rac - once."""
    app, _, module = await web_app(app_factory, config, monkeypatch, tmp_path)
    asked: list[str] = []
    monkeypatch.setattr(app.commands, "restart_later", asked.append)
    module.svc.restart = app.commands.restart_later
    module.restart_requested()
    assert asked == []
    (tmp_path / RESTART_REQUEST).write_text("сайт касс (1.2.3.4)", "utf-8")
    module.restart_requested()
    module.restart_requested()
    assert asked == ["сайт касс (1.2.3.4)"] and not (tmp_path / RESTART_REQUEST).exists()
