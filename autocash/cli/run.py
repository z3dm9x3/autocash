"""Run Autocash with the pool of Telegram accounts.

    python -m autocash.cli.run [--config config] [--data data]

Accounts come from the directory of encrypted session files named in the config
(`pool.sessions_dir`): a file appearing there adds an account, a file vanishing removes it.
Session files are made by `python -m autocash.cli.login`.

Environment (values are never printed):
    AUTOCASH_PG_DSN            PostgreSQL DSN
    AUTOCASH_SESSION_KEY       base64 key of the session files, or
    AUTOCASH_SESSION_KEY_FILE  path to a file with that key (e.g. a systemd credential)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
from functools import partial
from pathlib import Path
from typing import Any

from autocash import platform
from autocash.bot.BOT_module import BotModule
from autocash.core import logcard
from autocash.core.app import App
from autocash.core.config.loader import ConfigError
from autocash.core.pool.sessions import SessionData
from autocash.core.reactions.module import ReactionsModule
from autocash.core.telegram.api import TelegramClient
from autocash.core.telegram.telethon_client import TelethonClient
from autocash.modules.api import Module
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.autosup_1_0.AW.AW_module import AwayModule
from autocash.modules.autosup_1_0.EW.EW_module import EndworkModule
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.cashcard.CK_module import CashcardModule
from autocash.modules.check_reader.CR_module import CheckReaderModule
from autocash.modules.combinator.CB_module import CombinatorModule
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from autocash.modules.demo.module import DemoModule
from autocash.modules.deposits.module import DepositsModule
from autocash.modules.drop.DRP_module import DropModule
from autocash.modules.focus.FC_module import FocusModule
from autocash.modules.index.IX_module import IndexModule
from autocash.modules.informator.IF_module import InformatorModule
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.quickcast2.QK2_module import QuickCast2Module
from autocash.modules.quickkast.QK_module import QuickKastModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.silent_seeker.SS_module import SilentSeekerModule
from autocash.modules.temp.TEMP_module import TempModule  # TEMP: delete with the module
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from autocash.modules.web_site.WEB_module import WebSiteModule

log = logging.getLogger("autocash")
ROOT = Path(__file__).resolve().parents[2]


# Role Manager is the first module: the others act on groups by their roles.
AVAILABLE: dict[str, type[Module]] = {"role_manager": RoleManagerModule,
                                      "ticket_system": TicketSystemModule, "demo": DemoModule,
                                      "players": PlayersModule, "deposits": DepositsModule,
                                      "reactions": ReactionsModule, "orders": OrdersModule,
                                      "quickkast": QuickKastModule, "quickcast2": QuickCast2Module,
                                      "silent_seeker": SilentSeekerModule, "combinator": CombinatorModule,
                                      "cbc": CBContentModule, "focus": FocusModule,
                                      "index": IndexModule, "cashcard": CashcardModule, "away": AwayModule,
                                      "endwork": EndworkModule, "autosup_1_0": Autosup10Module,
                                      "autosup_1_5": Autosup15Module,
                                      "bot": BotModule, "drop": DropModule,
                                      "check_reader": CheckReaderModule, "informator": InformatorModule,
                                      "temp": TempModule, "web_site": WebSiteModule}  # TEMP: delete with the module


def build_modules(app_config_modules: dict[str, object]) -> list[Module]:
    # A module runs only when the configuration names it (the demo one answers /ping in real chats).
    return [cls() for name, cls in AVAILABLE.items() if name in app_config_modules]


def client_from_session(data: SessionData) -> TelegramClient:
    return TelethonClient.from_string(data.session, data.api_id, data.api_hash, data.bot_token)


RAC_MARK = platform.RAC_MARK
RAC_REPLY = "rac_reply.json"  # the group of /rac: the next start answers there (D-CORE-2)


def restart(stop: asyncio.Event, data: Path, app: App, who: str) -> None:
    """/rac: the platform layer restarts the process (TZ-11): Windows - the watchdog after the exit; Linux - the
    exit, systemd starts it again."""
    log.warning("/rac: restarting (%s)", who)
    with contextlib.suppress(OSError):
        if app.restart_reply is None:  # from the site: no group to answer in
            (data / RAC_REPLY).unlink(missing_ok=True)
        else:
            (data / RAC_REPLY).write_text(json.dumps(app.restart_reply), encoding="utf-8")
    platform.restart(stop, who)


def take_reply(data: Path) -> dict[str, Any] | None:
    """The group of the last /rac, once: the file is removed."""
    path = data / RAC_REPLY
    try:
        raw = path.read_text(encoding="utf-8")
        path.unlink()
        reply = json.loads(raw)
    except (OSError, ValueError):
        return None
    return reply if isinstance(reply, dict) else None


async def run(config: Path, data: Path) -> int:
    dsn = os.environ.get("AUTOCASH_PG_DSN")
    if not dsn:
        log.error("AUTOCASH_PG_DSN is not set")
        return 2
    platform.set_data_dir(data)  # every file the process writes is under --data (TZ-11)
    try:
        app = App(config_path=config, sqlite_path=data / "buffer.sqlite", pg_dsn=dsn, modules=[],
                  client_factory=client_from_session)
    except ConfigError as exc:
        log.error("configuration is invalid: %s", exc)
        return 2
    if not app.store.current.config.pool.sessions_dir:
        log.error("pool.sessions_dir is not set in the configuration: there are no accounts to run")
        return 2
    for module in build_modules(dict(app.store.current.config.modules)):
        app.add_module(module)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows has no loop signal handlers
            loop.add_signal_handler(sig, stop.set)

    app.request_restart = partial(restart, stop, data, app)
    await app.start()
    restarted = data / RAC_MARK
    if restarted.exists():
        with contextlib.suppress(OSError):
            who = restarted.read_text(encoding="utf-8").strip()
            restarted.unlink()
            app.alerts.logs(logcard.card("Ядро", "Autocash перезапущен", logcard.RESTART)
                            .row("команда", logcard.Code("/rac")).row("автор", who)
                            .row("аккаунты", ", ".join(a.name for a in app.pool.live()) or "—"))
    reply = take_reply(data)
    if reply is not None:
        app.commands.restarted_later(reply)
    log.info("intake is running, accounts in the pool: %d", len(app.pool.live()))
    try:
        await stop.wait()
    finally:
        await app.stop()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Autocash: Telegram message processor")
    parser.add_argument("--config", type=Path, default=ROOT / "config", help="YAML file or a directory of *.yaml")
    parser.add_argument("--data", type=Path, default=ROOT / "data", help="directory of the SQLite buffer")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with contextlib.suppress(KeyboardInterrupt):
        raise SystemExit(asyncio.run(run(args.config, args.data)))


if __name__ == "__main__":
    main()
