"""AW: the away reply - a submodule of Autosup that works on its own (AW_readme.md, D-AS-19, customer 2026-12-03).

A private message of a player (role guest / user / user_vip; not staff, not a bot, not a service account) written out
of the working hours of the account (its account.yaml, AS_accounts) gets the away text, once per non-working period
of that account. It does not depend on the Autosup switch /as on|off: an account with Autosup off still answers
out of its hours. The tickets, the ID and the flow stay in Autosup.

Every write to Telegram is an Outbox task.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.pool.pool import ACCOUNT_ADDED
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.autosup import AS_accounts
from autocash.modules.autosup.AS_accounts import Schedule, ScheduleError
from autocash.modules.role_manager.RM_module import SERVICE_USERS

log = logging.getLogger(__name__)

PREFIX = "AW"
NAME = "away"
DEBUG_COMMANDS = ("command.asd", "command.ads")  # /asd of Autosup 1.0 (D-AS-30): never an away reply
PLAYER_ROLES = ("guest", "user", "user_vip")  # the same people Autosup talks to (D-AS-12)
BOT_ROLES = ("bot", "kassa_bot")


class AWConfig(BaseModel):
    # Out of the working hours of the account, once per non-working period (customer, 2026-11-27).
    away_text: str = "Здравствуйте! Сейчас нерабочее время. Мы ответим вам в рабочие часы."
    # The folders of the accounts with account.yaml; None: the one of Autosup (`modules.autosup.config`).
    accounts_dir: str | None = None
    # Accounts that never send the away reply (a test account brought into the pool, D-AW-2, 2026-12-08).
    skip_accounts: list[int] = []


class AwayModule(Module):
    name: ClassVar[str] = NAME
    protocols: ClassVar[list[str]] = [ACCOUNT_ADDED]
    private_dialogs: ClassVar[bool] = True
    config_model: ClassVar[type[BaseModel] | None] = AWConfig

    def __init__(self) -> None:
        self.schedules: dict[int, Schedule] = {}
        self._debug_table = False  # as1_debug of Autosup 1.0 exists

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> AWConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return AWConfig.model_validate(mod.config if mod is not None else {})

    def _dir(self) -> Path:
        own = self.cfg().accounts_dir
        if own:
            return Path(own)
        autosup = self.svc.runtime().config.modules.get("autosup")
        return Path(str((autosup.config if autosup is not None else {}).get("accounts_dir") or "accounts"))

    async def start(self) -> None:
        if await self.svc.db.pool.fetchval("SELECT to_regclass('as_away') IS NULL"):
            raise RuntimeError("AW needs the table as_away of Autosup: add `autosup` to `modules` of the configuration")
        for account_id in AS_accounts.account_ids(self._dir()):
            self._read(account_id)

    def _read(self, account_id: int) -> None:
        try:
            schedule, _ = AS_accounts.load(self._dir(), account_id)
        except ScheduleError as exc:
            self.schedules.pop(account_id, None)
            log.warning("AW: the account %s keeps the default hours: %s", account_id, exc)
            return
        self.schedules[account_id] = schedule

    def schedule(self, account_id: int) -> Schedule:
        return self.schedules.get(account_id, AS_accounts.DEFAULT)

    async def on_protocol(self, protocol: str, subject: int, data: dict[str, Any]) -> None:
        if protocol == ACCOUNT_ADDED:
            self._read(subject)  # a new account of the pool: its hours

    def person(self, tg_id: int, sender_role: str | None) -> bool:
        rt = self.svc.runtime()
        if tg_id in SERVICE_USERS or tg_id in rt.config.defaults.senders or tg_id in rt.directory.bots:
            return False
        if sender_role in BOT_ROLES:
            return False
        return rt.directory.user_role(tg_id) in PLAYER_ROLES

    async def _in_debug(self, tg_id: int, account_id: int) -> bool:
        pool = self.svc.db.pool
        if not self._debug_table:
            self._debug_table = bool(await pool.fetchval("SELECT to_regclass('as1_debug') IS NOT NULL"))
            if not self._debug_table:
                return False
        return bool(await pool.fetchval("SELECT 1 FROM as1_debug WHERE tg_id = $1 AND account_id = $2",
                                        tg_id, account_id))

    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        tg_id = int(rec.sender_id or 0)
        if (rec.chat_id <= 0 or rec.sender_id != rec.chat_id or rec.origin != "external" or rec.event != "new"
                or rec.source == "backfill" or event.msg_type in DEBUG_COMMANDS
                or not self.person(tg_id, rec.sender_role)):
            return
        if rec.account_id in self.cfg().skip_accounts:
            return
        if self.svc.accounts().get(rec.account_id) == "bot":
            return  # a bot of the pool answers by its own menu (D-BOT-2)
        schedule = self.schedule(rec.account_id)
        at = datetime.fromtimestamp(rec.msg_date, UTC)
        if schedule.is_open(at):
            return
        if await self._in_debug(tg_id, rec.account_id):
            return  # the dialog is in the debug mode of Autosup 1.0 (/asd): no away reply
        since = schedule.closed_since(at)
        first = await self.svc.db.pool.fetchval(
            "INSERT INTO as_away (tg_id, account_id, sent_at) VALUES ($1, $2, $3) ON CONFLICT (tg_id, account_id) "
            "DO UPDATE SET sent_at = EXCLUDED.sent_at WHERE as_away.sent_at < $4 RETURNING 1",
            tg_id, rec.account_id, at, since)
        if not first:
            return  # already answered in this non-working period
        create = self.svc.outbox
        if create is None:
            raise RuntimeError("the Outbox is not available to the module")
        # The key of the Autosup away of before (autosup:away:…): no second reply in a period that began before.
        await create(OutboundDraft(chat_id=tg_id, text=self.cfg().away_text, rule="away", kind="client_reply",
                                   via_account=rec.account_id,
                                   dedup_key=f"autosup:away:{tg_id}:{rec.account_id}:{int(since.timestamp())}"),
                     NAME)
