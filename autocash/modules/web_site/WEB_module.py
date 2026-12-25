"""WEB: /web on | off - raise and fold the site of the kassas (autocash/web/kassa_site; WEB_readme.md, D-WEB-2).

The site is a process of its own (its queries never slow Autocash down). "On" is the switch `web` of the registry of
the core (D-CORE-1; the site shows it and may not turn it off - it would cut the site itself). The flag file in the
data folder follows the switch: the site runs while it exists and stops by itself when it is removed - no process is
killed. While the switch is on and nothing answers on the port (the computer was restarted, the site crashed), the
module starts the site again.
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
from autocash.core.commands.rights import deny
from autocash.core.telegram.api import RawEvent
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.web_site import WEB_access, WEB_login
from autocash.modules.web_site import WEB_commands as site_commands

log = logging.getLogger(__name__)

PREFIX = "WEB"
NAME = "web_site"
COMMAND = "web"
ROLES = frozenset({"admin", "dev"})  # the site shows the money of the kassas to the internet
FLAG = "web.on"
SWITCH = "web"  # the switch of the registry (D-CORE-1): default off, as before
LOG = "kassa_site.log"
RESTART_REQUEST = "rac.request"  # the site asks for a restart of Autocash (its button of the sync, D-WEB-3)
HELP = ("/web on — поднять сайт касс\n"
        "/web off — свернуть сайт\n"
        "/web — состояние\n"
        "/web cmd on | off — команды из поиска сайта\n"
        "/web tg on | off — вход через личку Дмитрия вместо пароля")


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
    migrations: ClassVar[Path | None] = Path(__file__).parent / "WEB_migrations"
    config_model: ClassVar[type[BaseModel] | None] = WEBConfig
    periodic_s: ClassVar[float | None] = 3.0  # the request of a restart from the site is taken this fast
    timeout_s: ClassVar[float] = 60.0
    express_path = True  # `login` and `logout` written to Dmitry in private (D-WEB-11)

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._started_at = float("-inf")
        self._logins: WEB_login.Logins | None = None
        self._login_lock = asyncio.Lock()
        self._soon: asyncio.Task[None] | None = None

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> WEBConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return WEBConfig.model_validate(mod.config if mod is not None else {})

    def flag(self) -> Path:
        return platform.data_dir() / FLAG

    async def start(self) -> None:
        # The state of before the registry - the flag file - is taken once, when the row is new (D-CORE-1).
        await self.svc.switches.register(SWITCH, title="Сайт касс", default=False, initial=self.flag().exists(),
                                         site=False, module=PREFIX)
        await self.svc.switches.register(site_commands.SWITCH, title="Команды из поиска сайта", command="/web cmd",
                                         default=False, site=False, module=PREFIX)
        await self.svc.switches.register(WEB_access.SWITCH, title="Вход на сайт через Telegram", command="/web tg",
                                         default=False, site=False, module=PREFIX)
        WEB_login.set_flag(platform.data_dir(), self.svc.switches.is_on(WEB_access.SWITCH))
        self._logins = WEB_login.Logins(self.svc, platform.data_dir(), self._hurry)

    async def stop(self) -> None:
        if self._soon is not None and not self._soon.done():
            self._soon.cancel()
            await asyncio.gather(self._soon, return_exceptions=True)

    # ---- the login by Telegram (WEB_login.py) -----------------------------------------------------------------
    def express(self, event: RawEvent, origin: str, received: float) -> None:
        if self._logins is not None:
            self._logins.message(event)

    def _hurry(self) -> None:
        """A code is on its way: looked at in a second, not at the next tick."""
        if self._soon is None or self._soon.done() or self._soon is asyncio.current_task():
            self._soon = asyncio.create_task(self._look(1.0), name="web-login-soon")

    async def _look(self, after_s: float = 0.0) -> None:
        if after_s:
            await asyncio.sleep(after_s)
        if self._logins is None:
            return
        try:
            async with self._login_lock:
                await self._logins.run()
        except Exception as exc:  # the site is kept up whatever happens to a login
            log.warning("WEB: the logins of the site: %s", type(exc).__name__)
            self.svc.error("web.login", exc=exc)

    async def tg(self, word: str, who: int | None) -> str:
        if word in ("on", "off"):
            on = word == "on"
            if on and not self.svc.switches.is_on(WEB_access.SWITCH) and self._logins is not None:
                await self._logins.close_all()
            await self.svc.switches.set(WEB_access.SWITCH, on, who)
            WEB_login.set_flag(platform.data_dir(), on)
        if self.svc.switches.is_on(WEB_access.SWITCH):
            return f"{PREFIX}: вход на сайт — через личку Дмитрия, пароль не действует."
        return f"{PREFIX}: вход на сайт — по паролю."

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
        wanted = "" if up or not self.svc.switches.is_on(SWITCH) else " (должен быть поднят, перезапускаю)"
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
                await self.svc.switches.set(SWITCH, word == "on", rec.sender_id)  # the card of logs: the registry's
                text = await (self.on() if word == "on" else self.off())
                log.info("WEB: /web %s by %s: %s", word, rec.sender_id, text.splitlines()[0])
            elif word == "cmd":
                to = args[1] if len(args) > 1 else ""
                if to in ("on", "off"):
                    await self.svc.switches.set(site_commands.SWITCH, to == "on", rec.sender_id)
                on = self.svc.switches.is_on(site_commands.SWITCH)
                text = f"{PREFIX}: команды из поиска сайта {'включены' if on else 'выключены'}."
            elif word == "tg":
                text = await self.tg(args[1] if len(args) > 1 else "", rec.sender_id)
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
        try:
            await site_commands.run(self.svc)
        except Exception as exc:  # the site is kept up whatever happens to a command
            log.exception("WEB: the commands of the site")
            self.svc.error("web.command", exc=exc)
        await self._look()
        if (platform.data_dir() / WEB_access.FLAG).exists() != self.svc.switches.is_on(WEB_access.SWITCH):
            WEB_login.set_flag(platform.data_dir(), self.svc.switches.is_on(WEB_access.SWITCH))
        cfg = self.cfg()
        on = self.svc.switches.is_on(SWITCH)
        if on != self.flag().exists():  # the flag follows the switch (a change of the table by hand)
            if on:
                self.flag().write_text("on", "utf-8")
            else:
                self.flag().unlink(missing_ok=True)
        if not on or time.monotonic() - self._started_at < cfg.retry_s:
            return
        async with self._lock:
            if self.svc.switches.is_on(SWITCH) and not await self.listening(cfg.port):
                log.warning("WEB: the site is on but does not answer: starting it")
                self.spawn(cfg.port)
