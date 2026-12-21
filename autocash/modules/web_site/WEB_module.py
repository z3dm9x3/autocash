"""WEB: /web on | off - raise and fold the site of the kassas (autocash/web/kassa_site; WEB_readme.md, D-WEB-2).

The site is a process of its own (its queries never slow Autocash down). "On" is a flag file in the data folder: the
site runs while it exists and stops by itself when it is removed - no process is killed. While the flag is there and
nothing answers on the port (the computer was restarted, the site crashed), the module starts the site again.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from autocash import platform
from autocash.core import logcard
from autocash.core.commands.rights import deny
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services

log = logging.getLogger(__name__)

PREFIX = "WEB"
NAME = "web_site"
COMMAND = "web"
ROLES = frozenset({"admin", "dev"})  # the site shows the money of the kassas to the internet
FLAG = "web.on"
LOG = "kassa_site.log"
RESTART_REQUEST = "rac.request"  # the site asks for a restart of Autocash (its button of the sync, D-WEB-3)
HELP = ("/web on — поднять сайт касс\n"
        "/web off — свернуть сайт\n"
        "/web — состояние")


class WEBConfig(BaseModel):
    port: int = Field(default=8080, ge=1, le=65535)
    public_url: str = "https://dnd-bg.tailea916f.ts.net/"  # Tailscale Funnel to 127.0.0.1:port; empty: not shown
    start_wait_s: float = 25.0  # how long /web on waits for the site to answer
    stop_wait_s: float = 10.0
    retry_s: float = 60.0  # the site that is not up is started again at most this often


class WebSiteModule(Module):
    name: ClassVar[str] = NAME
    retry_safe: ClassVar[bool] = False
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    commands_any_chat: ClassVar[list[str]] = [COMMAND]
    commands_logs_chat: ClassVar[list[str]] = [COMMAND]
    config_model: ClassVar[type[BaseModel] | None] = WEBConfig
    periodic_s: ClassVar[float | None] = 3.0  # the request of a restart from the site is taken this fast
    timeout_s: ClassVar[float] = 60.0

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._started_at = float("-inf")

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> WEBConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return WEBConfig.model_validate(mod.config if mod is not None else {})

    def flag(self) -> Path:
        return platform.data_dir() / FLAG

    # ---- the process of the site ----------------------------------------------------------------------------
    async def listening(self, port: int) -> bool:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 2.0)
        except (OSError, TimeoutError):
            return False
        writer.close()
        return True

    def spawn(self, port: int) -> None:
        command = [sys.executable, "-m", "autocash.web.kassa_site.server", str(port), str(self.flag())]
        platform.spawn_detached(command, platform.ROOT, platform.data_dir() / LOG)
        self._started_at = time.monotonic()

    async def _wait(self, port: int, up: bool, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while await self.listening(port) is not up:
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.3)
        return True

    async def on(self) -> str:
        cfg = self.cfg()
        url = f"\n{cfg.public_url}" if cfg.public_url else ""
        ours = self.flag().exists()
        self.flag().write_text("on", "utf-8")
        if await self.listening(cfg.port):
            note = "" if ours else "\nОн был запущен вручную: /web off такой процесс не остановит."
            return f"{PREFIX}: сайт уже поднят.{url}{note}"
        self.spawn(cfg.port)
        if await self._wait(cfg.port, True, cfg.start_wait_s):
            return f"{PREFIX}: сайт поднят.{url}"
        return f"{PREFIX}: сайт не поднялся за {cfg.start_wait_s:.0f} с, причина — в data/{LOG}."

    async def off(self) -> str:
        cfg = self.cfg()
        self.flag().unlink(missing_ok=True)
        if await self._wait(cfg.port, False, cfg.stop_wait_s):
            return f"{PREFIX}: сайт свёрнут."
        return (f"{PREFIX}: на порту {cfg.port} всё ещё кто-то отвечает — это процесс, запущенный не через /web. "
                "Остановите его вручную.")

    async def status(self) -> str:
        cfg = self.cfg()
        up = await self.listening(cfg.port)
        url = f"\n{cfg.public_url}" if up and cfg.public_url else ""
        wanted = "" if up or not self.flag().exists() else " (должен быть поднят, перезапускаю)"
        return f"{PREFIX}: сайт {'поднят' if up else 'свёрнут'}{wanted}.{url}\n{HELP}"

    # ---- events -----------------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type != f"command.{COMMAND}" or rec.origin == "system" or rec.source != "live":
            return  # the history (/scan) raises and folds nothing
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in ROLES:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        args = [str(a).lower() for a in rec.fields.get("args") or []]
        word = args[0] if args else ""
        async with self._lock:
            if word in ("on", "off"):
                text = await (self.on() if word == "on" else self.off())
                log.info("WEB: /web %s by %s: %s", word, rec.sender_id, text.splitlines()[0])
                done = logcard.card("WEB", "Сайт касс: поднят" if word == "on" else "Сайт касс: свёрнут",
                                    logcard.NOTICE)
                if rec.sender_id is not None:
                    done = done.row("Кто", logcard.User(rec.sender_id))
                self.svc.notify(done)
            elif word == "":
                text = await self.status()
            else:
                text = HELP
        ctx.reply(text, rule=f"command.{COMMAND}", kind="command_reply")

    def restart_requested(self) -> None:
        """The site wrote `rac.request` (the button «Не синхронизировано» / «Перезагрузить Autocash?»): the restart
        of /rac; the file is removed first, so one request is one restart."""
        request = platform.data_dir() / RESTART_REQUEST
        if not request.exists():
            return
        try:
            who = request.read_text("utf-8").strip()[:200] or "сайт касс"
            request.unlink()
        except OSError as exc:
            self.svc.error("web.restart", exc=exc)
            return
        log.warning("WEB: the site asks for a restart (%s)", who)
        self.svc.restart(who)

    async def periodic(self) -> None:
        self.restart_requested()
        cfg = self.cfg()
        if not self.flag().exists() or time.monotonic() - self._started_at < cfg.retry_s:
            return
        async with self._lock:
            if self.flag().exists() and not await self.listening(cfg.port):
                log.warning("WEB: the site is on but does not answer: starting it")
                self.spawn(cfg.port)
