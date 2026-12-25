"""AS 1.5: Autosup 1.5 - the appeals of players in private dialogs led by the manifest (AS_manifest.md, D-AS-28).

Every private message of a player (a guest or a user: not staff, not a bot) to an account of `accounts` goes into his
active appeal on that account, or opens one. The appeal has a category, a case type and a stage (the directories in
PostgreSQL, AS_directory); the engine (AS_engine) runs the action of the stage and moves by its results.

A copy of Autosup 1.0 that lives beside it (D-AS-54): its own tables (as15_*), keys and commands; off by
default (/as15). An account is led by one version only: 1.5 is silent where 1.0 is on. The test drive and the bot stay
in 1.0.
"""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from autocash.core import logcard
from autocash.core.commands.rights import deny
from autocash.core.outbox.OBX_internal import FAILED_PROTOCOL
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.pool import hours as AS_accounts
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.autosup_1_0 import AS_contract as AS10
from autocash.modules.autosup_1_5 import AS_api, AS_chats, AS_debug, AS_directory, AS_locks, AS_receipt
from autocash.modules.autosup_1_5.AS_engine import Engine, fields_of
from autocash.modules.role_manager.RM_contract import SERVICE_USERS

log = logging.getLogger(__name__)

NAME = "autosup_1_5"
COMMAND = SWITCH = "as15"  # /as15 on | off: the switch of the whole module, off by default
COMMAND_ROLES = frozenset({"admin", "dev"})  # as /drive
HELP = "/as15 on — включить\n/as15 off — выключить\n/as15 — состояние"
CHATS_HELP = "/chats on — включить\n/chats off — выключить\n/chats — состояние"
PLAYER_ROLES = ("guest", "user", "user_vip")  # the only roles Autosup answers (customer, 2026-12-01)
BOT_ROLES = ("bot", "kassa_bot")  # sender roles of bots (Telegram's flag; defaults.senders)
WATCH_EVERY_S = 5.0  # the watching of DOP<30 and of hanging appeals
PRUNE_EVERY_MIN = 10  # free locks of dialogs are dropped this often (TZ-06)


class AS15Config(BaseModel):
    accounts: list[int] = []  # the accounts Autosup 1.5 works on; none - it works nowhere
    open_wait_s: float = 15.0  # the silence of the player after his first message: he says what the question is
    reply_wait_s: float = 15.0  # every reply is read after this much silence (customer 2026-12-02)
    greetings: list[str] = ["Здравствуйте!", "{daypart}"]  # AS_greet: the first message of the day, or after idle
    greeting_idle_hours: float = 5.0
    candidate_days: float = 30.0  # the deposits of the player looked through (D-AS-26)
    success_hours: float = 2.0  # a credited deposit is still a candidate this long
    receipt_window_hours: float = 3.0  # a PDF and the card with the receipt of the same payment (D-AS-24)
    operator_idle_hours: float = 24.0  # an appeal handed to the operator closes after this silence of the player
    debug_users: list[int] = []  # /asd15: testers besides the staff of the level support and higher (D-AS-30)
    operator_tags: list[str] = []  # @usernames called in the logs card «требуется помощь оператора» (D-AS-33)
    # The groups of the KPI line. Customer 2026-12-21 (D-FC-10): the line is not sent to focus - the handover is in
    # `logs` (the ❗ card «требуется помощь оператора»); a role set here still gets it (D-AS-33).
    kpi_roles: list[str] = []
    kpi_text: str = "игроку {user} ({tg}) нужна помощь в обращении #{appeal} с кейсом {case}"
    kpi_unknown_text: str = "игроку {user} ({tg}) нужна помощь в обращении #{appeal} с неизвестным кейсом"
    accounts_dir: str = ""  # deprecated: pool.accounts_dir (TZ-13 part 1); set - wins
    # One-shot catch-up at start (customer 2026-12-08): the dialogs of `accounts` where the player wrote since this UTC
    # moment and the account has not answered after him are taken as if the messages came now. None - off.
    catchup_since: datetime | None = None
    # «Добрый день» of the operator (D-AS-38, as D-AS-21 of 0.5): exactly this text from the account in a private
    # dialog - Autosup takes the dialog: the player's messages since the last message of the account (at most
    # `start_hours`) become the appeal; an appeal at the operator is closed and taken again. No second greeting.
    reply_ttl_s: float = 300.0  # a reply not sent this long is dropped, the appeal goes to the operator (D-AS-39)
    open_gap_s: float = 90.0  # answers kept for the start of the working hours: one dialog in this long (D-AS-51)
    start_texts: list[str] = ["Добрый день"]
    taken_reaction: str = "👀"  # on the player's message with the case when Autosup takes the appeal (D-AS-41)
    operator_pause_min: float = 30.0  # the operator wrote to the player this recently - no new appeal (D-AS-40)
    start_hours: float = 24.0
    tick_timeout_s: float = 30.0  # one appeal in `periodic`: its tick / watcher at most this long (TZ-06)
    # The accounts of the test drive of Autosup 1.0 (D-AS-34); the first is the test player: its side of these dialogs
    # is never led by Autosup.
    drive_accounts: list[int] = []
    # The part «Chat» (AS_chats, D-AS-55), switched by /chats.
    duplicate_hours: float = 3.0  # the flag «duplicate»: the player writes into several of his chats within this term
    history_gap_min: int = 60  # messages older than this before the last one are a history to compare with


class Autosup15Module(Module):
    name: ClassVar[str] = NAME
    private_dialogs: ClassVar[bool] = True
    config_model: ClassVar[type[BaseModel] | None] = AS15Config
    migrations: ClassVar[Path | None] = Path(__file__).parent / "AS_migrations"
    # The appeals are kept by Ticket System (TZ-13 part 3, D-AS-45): its store is migrated first, connected or not.
    migrate_after: ClassVar[dict[str, Path]] = {"ticket_system": Path(__file__).parents[1] / "ticket_system" /
                                                "TS_migrations"}
    periodic_s: ClassVar[float | None] = 1.0
    timeout_s: ClassVar[float] = 15.0  # handle(): a dialog waits for its own lock only (TZ-06)
    # A message to the player that the Outbox could not send at all (TZ-09): the appeal goes to the operator.
    protocols: ClassVar[list[str]] = [FAILED_PROTOCOL]
    # /asd15 - the debug mode, in private dialogs (D-AS-30); /as15 on|off - the switch of the module (D-AS-54);
    # /chats on|off - the part «Chat», for all accounts whatever /as15 says (D-AS-55).
    commands: ClassVar[list[str]] = [*AS_debug.COMMANDS, COMMAND, AS_chats.SWITCH]
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}", f"command.{AS_chats.SWITCH}"]
    commands_any_chat: ClassVar[list[str]] = [COMMAND, AS_chats.SWITCH]
    commands_logs_chat: ClassVar[list[str]] = [COMMAND, AS_chats.SWITCH]

    def __init__(self) -> None:
        self.directory = AS_directory.Directory()
        self.engine = Engine(self)
        self.debug = AS_debug.Debug(self)
        self.chats = AS_chats.Chats(self)
        # A lock per dialog (tg_id, account) instead of one of the module (TZ-06, D-AS-45); the PDF of a receipt is
        # read outside of them.
        self.locks = AS_locks.DialogLocks()
        self.pdf = AS_locks.PdfCache(self._read_pdf)
        self._pruned_at = datetime.min.replace(tzinfo=UTC)
        self._watch_at = datetime.min.replace(tzinfo=UTC)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> AS15Config:
        mod = self.svc.runtime().config.modules.get(NAME)
        return AS15Config.model_validate(mod.config if mod is not None else {})

    def old_on(self, account_id: int) -> bool:
        """Autosup 1.0 leads the players of the account (the config or the site)."""
        old = AS10.bound()
        return old is not None and bool(old.on(account_id))

    def led_by_old(self, tg_id: int, account_id: int, sender_role: str | None = None) -> bool:
        """Autosup 1.0 answers this person on this account."""
        return self.old_on(account_id) and bool(AS10.bound().person(tg_id, sender_role))

    def on(self, account_id: int) -> bool:
        """Autosup 1.5 leads the players of the account: /as15 is on, the account is in `accounts` of its config and
        Autosup 1.0 does not lead it (D-AS-54). The switch Autosup of the site is the one of 1.0, not read here."""
        return (self.svc.switches.is_on(SWITCH) and account_id in self.cfg().accounts
                and not self.old_on(account_id))

    async def start(self) -> None:
        await self.svc.switches.register(SWITCH, title="Autosup 1.5", default=False, site=False, module="AS1.5")
        await self.svc.switches.register(AS_chats.SWITCH, title="Чаты Autosup 1.5", default=False, site=False,
                                         module="AS1.5")
        await self.reload()
        await self.debug.load()
        self.chats.start()
        AS_api.bind(self)
        if self.cfg().catchup_since is not None and self.cfg().accounts:
            since = self.cfg().catchup_since
            assert since is not None
            self._catchup_task = asyncio.create_task(self.catchup(since))

    async def stop(self) -> None:
        await self.chats.stop()

    async def catchup(self, since: datetime) -> None:
        """Take the unanswered messages of players since `since` (D-AS-37): per dialog, the messages after the last
        message of the account; a dialog with an open appeal or answered by the account is skipped."""
        await asyncio.sleep(20)  # the roles and the directory of the App are loaded
        pool = self.svc.db.pool
        taken = 0
        for acc in [a for a in self.cfg().accounts if self.on(a)]:
            chats = await pool.fetch(
                "SELECT chat_id, max(received_at) FILTER (WHERE sender_id = chat_id) AS p, "
                "max(received_at) FILTER (WHERE sender_id = account_id) AS a FROM messages "
                "WHERE account_id = $1 AND chat_id > 0 AND received_at >= $2 AND event = 'new' GROUP BY chat_id",
                acc, since)
            for c in chats:
                chat = int(c["chat_id"])
                if c["p"] is None or (c["a"] is not None and c["a"] > c["p"]):
                    continue
                if await pool.fetchval(AS_api.IS_OPEN, chat, acc):
                    continue
                msgs = await pool.fetch(
                    "SELECT DISTINCT ON (msg_id) msg_id, msg_date, text, media_type, file_name, sender_role, origin "
                    "FROM messages WHERE account_id = $1 AND chat_id = $2 AND sender_id = chat_id AND event = 'new' "
                    "AND received_at >= $3 AND received_at > coalesce($4, $3) ORDER BY msg_id, version DESC",
                    acc, chat, since, c["a"])
                if not msgs or msgs[0]["origin"] != "external" or not self.person(chat, msgs[0]["sender_role"]):
                    continue
                if self.debug.state(chat, acc) is not None:
                    continue
                log.warning("AS1.5: catch-up of %s on %s: %s messages", chat, acc, len(msgs))
                taken += await self._take_backlog(chat, acc, msgs)
        log.warning("AS1.5: catch-up since %s: %s dialogs taken", since, taken)

    @asynccontextmanager
    async def session(self, tg_id: int, account_id: int) -> AsyncIterator[Engine]:
        """The engine for another module: under the lock of the dialog (player, bot), the debug journal
        flushed (TZ-06)."""
        async with self.locks.of(tg_id, account_id):
            try:
                yield self.engine
            finally:
                await self.debug.flush()

    async def on_protocol(self, protocol: str, subject: int, data: dict[str, Any]) -> None:
        """`outbox.failed` of a task of this module (TZ-09, D-OBX-15): a message of an appeal (`as15:<appeal>:…`) was
        not delivered (INTERNAL_ERROR) - the appeal goes to the operator, as after the 3rd failure of a stage (D-AS-31).
        Idempotent: an appeal already with the operator or closed is left as it is."""
        if protocol != FAILED_PROTOCOL:
            return
        m = re.match(r"as15:(\d+):", str(data.get("dedup_key") or ""))
        if m is None:
            return
        appeal_id = int(m.group(1))
        first = await self.engine.appeal(appeal_id)
        if first is None:
            return
        async with self.locks.row(first):
            try:
                row = await self.engine.appeal(appeal_id)
                if row is None or row["status"] in ("closed", "operator"):
                    return
                await self.engine.journal(appeal_id, "outbox", None, "failed",
                                          f"задача {subject}: {data.get('reason')} ({data.get('rule')})")
                await self.engine.enter(appeal_id, "HANDOVER",
                                        note=f"сообщение игроку не доставлено: {data.get('reason')}")
            finally:
                await self.debug.flush()

    async def reload(self) -> None:
        """Read the directories of the manifest again (after a change in the database)."""
        self.directory = await AS_directory.load(self.svc.db.pool)
        log.info("AS1.5: %s stages, %s transitions, %s triggers; accounts %s", len(self.directory.stages),
                 len(self.directory.transitions), len(self.directory.triggers), self.cfg().accounts or "none")

    async def outbox(self, draft: OutboundDraft) -> None:
        assert self.svc.outbox is not None
        await self.svc.outbox(draft, NAME)

    def opens_at(self, account_id: int, at: datetime) -> datetime | None:
        """None - the account works at `at`; else the start of its next working hours."""
        schedule = self.schedule(account_id)
        return None if schedule.is_open(at) else schedule.next_open(at)

    @property
    def service_users(self) -> frozenset[int]:
        return frozenset(SERVICE_USERS)

    def schedule(self, account_id: int) -> AS_accounts.Schedule:
        """The working hours (account.yaml, as Autosup 0.5 and away read it). A broken file - the default hours."""
        try:
            schedule, _ = AS_accounts.load(AS_accounts.accounts_dir(self.svc.runtime(), self.cfg().accounts_dir),
                                           account_id)
        except AS_accounts.ScheduleError:
            log.warning("AS1.5: account.yaml of %s is broken, the default hours", account_id)
            schedule = AS_accounts.DEFAULT
        return schedule

    def person(self, tg_id: int, sender_role: str | None) -> bool:
        """A player: the role guest or user - not staff, not a bot, not a service account (D-AS-12)."""
        rt = self.svc.runtime()
        if tg_id in SERVICE_USERS or tg_id in rt.config.defaults.senders or tg_id in rt.directory.bots:
            return False
        return sender_role not in BOT_ROLES and rt.directory.user_role(tg_id) in PLAYER_ROLES

    async def _take_backlog(self, chat: int, acc: int, msgs: list[Any]) -> int:
        """The messages of the player (rows of `messages`) open a new appeal, taken as if they came now."""
        now = datetime.now(UTC)
        async with self.locks.of(chat, acc):
            try:
                back = await self.engine.returning(chat, acc, debug=False)
                # Started by the operator (D-AS-41): a mixed question is asked, not handed back to him.
                appeal_id = await self.engine.open(chat, acc, "RETURN" if back else "GREET", debug=False,
                                                   fields={**(back or {}), "forced": True})
                for m in msgs:
                    await self.engine.take(int(appeal_id), int(m["msg_id"]), now, m["text"] or "", m["media_type"],
                                           m["file_name"])
                return 1
            except Exception:
                log.exception("AS1.5: the backlog of %s", chat)
                return 0
            finally:
                await self.debug.flush()

    async def operator_start(self, chat: int, acc: int, msg_id: int, at: datetime) -> None:
        """«Добрый день» of the operator (D-AS-38): the appeal at work stays; one at the operator is closed; the
        player's messages after the last message of the account before `at` (at most `start_hours`) are taken."""
        pool = self.svc.db.pool
        if await self._not_ours(chat, acc):
            return
        row = await pool.fetchrow("SELECT id, status FROM as15_appeals WHERE id = (" + AS_api.FIND_OPEN + ")",
                                  chat, acc)
        if row is not None and row["status"] != "operator":
            self._card(f"«Добрый день» в диалоге {chat}: обращение #{row['id']} уже в работе автосапа")
            return
        if row is not None:
            async with self.locks.of(chat, acc):
                await self.engine.close(int(row["id"]), "operator_start")
        # By the number of the message: the numbers of a private dialog go in order, the seconds may be equal.
        last = await pool.fetchval("SELECT max(msg_id) FROM messages WHERE chat_id = $1 AND account_id = $2 "
                                   "AND sender_id = $2 AND event = 'new' AND msg_id < $3", chat, acc, msg_id)
        since = at - timedelta(hours=self.cfg().start_hours)
        msgs = await pool.fetch(
            "SELECT DISTINCT ON (msg_id) msg_id, msg_date, text, media_type, file_name FROM messages "
            "WHERE account_id = $1 AND chat_id = $2 AND sender_id = $2 AND event = 'new' AND msg_id < $3 "
            "AND msg_id > coalesce($4::bigint, 0) AND msg_date > $5 ORDER BY msg_id, version DESC",
            acc, chat, msg_id, last, since)
        if not msgs:
            self._card(f"«Добрый день» в диалоге {chat}: сообщений игрока без ответа нет — автосап ждёт его вопроса")
            return
        self._card(f"«Добрый день»: оператор запустил автосап в диалоге {chat} ({len(msgs)} сообщ.)")
        await self._take_backlog(chat, acc, list(msgs))

    async def unanswered(self, chat: int, acc: int, before: int) -> list[Any]:
        """The player's messages before the message `before`, after the last message of the account, at most
        `start_hours` old and in no appeal yet."""
        pool = self.svc.db.pool
        last = await pool.fetchval("SELECT max(msg_id) FROM messages WHERE chat_id = $1 AND account_id = $2 "
                                   "AND sender_id = $2 AND event = 'new' AND msg_id < $3", chat, acc, before)
        return list(await pool.fetch(
            "SELECT DISTINCT ON (m.msg_id) m.msg_id, m.text, m.media_type, m.file_name FROM messages m "
            "WHERE m.account_id = $1 AND m.chat_id = $2 AND m.sender_id = $2 AND m.event = 'new' AND m.msg_id < $3 "
            "AND m.msg_id > coalesce($4::bigint, 0) AND m.msg_date > now() - make_interval(secs => $5::float8) "
            "AND NOT EXISTS (SELECT 1 FROM ts_v_appeal_messages x WHERE x.tg_id = $2 AND x.account_id = $1 "
            "AND x.msg_id = m.msg_id AND x.direction = 'in') ORDER BY m.msg_id, m.version DESC",
            acc, chat, before, last, self.cfg().start_hours * 3600))

    async def operator_busy(self, chat: int, acc: int, before: int) -> bool:
        """The account wrote to the player by hand (origin human, not «Добрый день») within operator_pause_min."""
        mins = self.cfg().operator_pause_min
        if mins <= 0:
            return False
        return bool(await self.svc.db.pool.fetchval(
            "SELECT 1 FROM messages WHERE chat_id = $1 AND account_id = $2 AND sender_id = $2 AND origin = 'human' "
            "AND event = 'new' AND msg_id < $3 AND NOT (coalesce(text, '') = ANY($4::text[])) "
            "AND msg_date > now() - make_interval(secs => $5::float8) LIMIT 1",
            chat, acc, before, self.cfg().start_texts, mins * 60))

    def _card(self, text: str) -> None:
        self.svc.notify(logcard.card("AS1.5", text, logcard.NOTICE))

    async def _not_ours(self, chat: int, acc: int) -> bool:
        """The dialog has an open appeal of Autosup 1.0 or of the bot: 1.5 leaves it alone (D-AS-54)."""
        foreign = await self.svc.db.pool.fetchval(AS_api.FOREIGN, chat, acc)
        if foreign is None:
            return False
        log.warning("AS1.5: the dialog of %s on %s is left alone: its open appeal #%s is not of 1.5",
                    chat, acc, foreign)
        return True

    # ---- the switch -----------------------------------------------------------------------------------------------
    async def _switch_command(self, event: Event, ctx: Context) -> None:
        """/as15 on | off, /as15 - the state (the rights and the places of /drive); /chats - the same."""
        rec = event.record
        chats = event.msg_type == f"command.{AS_chats.SWITCH}"
        name, title, one = ((AS_chats.SWITCH, "Чаты Autosup 1.5", "ы") if chats else (SWITCH, "Autosup 1.5", ""))
        if rec.origin == "system" or rec.source != "live":
            return
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in COMMAND_ROLES:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, name)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        args = (rec.text or "").split()[1:]
        word = args[0].lower() if len(args) == 1 else ""
        if word in ("on", "off"):
            changed = await self.svc.switches.set(name, word == "on", rec.sender_id or 0)
            text = f"{title} {'' if changed else 'уже '}{self._state(word == 'on', one)}"
            if word == "on" and not chats:
                text += f"\n{self._where()}"
        elif args:
            text = CHATS_HELP if chats else HELP
        else:
            state = self._state(self.svc.switches.is_on(name), one)
            text = (f"{title} {state}\n{await self.chats.summary()}\n{CHATS_HELP}" if chats else
                    f"{title} {state}\n{self._where()}\n{HELP}")
        ctx.reply(text, rule=f"command.{name}", kind="command_reply")

    @staticmethod
    def _state(on: bool, many: str) -> str:
        return ("включены" if on else "выключены") if many else ("включён" if on else "выключен")

    def _where(self) -> str:
        accounts = self.cfg().accounts
        if not accounts:
            return "Аккаунтов в конфиге нет: игрокам не отвечает"
        return "Аккаунты: " + ", ".join(f"{a} (ведёт Autosup 1.0)" if self.old_on(a) else str(a) for a in accounts)

    # ---- intake -------------------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type in self.subscriptions:
            await self._switch_command(event, ctx)
            return
        if rec.chat_id <= 0 or rec.event != "new" or rec.source == "backfill":
            return
        if self.svc.accounts().get(rec.account_id) == "bot":
            return  # the dialogs of a bot of the pool are led by the module bot (botsup, D-BOT-5)
        drive = self.cfg().drive_accounts
        if drive and rec.account_id == drive[0] and rec.chat_id in drive:
            return  # the test player (the first of drive_accounts) never leads its own dialogs with the tested
        # /asd15: written by the account of the pool itself in any private dialog (for the person of the dialog), or by
        # a tester to the account (D-AS-30).
        own = rec.sender_id == rec.account_id and rec.origin == "human"
        # A test player that is itself an account of the pool (drive_accounts, D-AS-34): its messages come as
        # «human», not «external»; in the dialog of another account it is a person like any other.
        external = rec.origin == "external" or (
            rec.origin == "human" and rec.sender_id != rec.account_id and rec.sender_id in self.cfg().drive_accounts)
        if event.msg_type in AS_debug.COMMAND_TYPES and (own or (rec.sender_id == rec.chat_id
                                                                 and external)):
            async with self.locks.of(rec.chat_id, rec.account_id):  # the dialog of the tester
                await self.debug.command(rec, ctx, own=own)
                await self.debug.flush()
            return
        if own and self.on(rec.account_id) and (rec.text or "").strip() in self.cfg().start_texts:
            if await AS10.debug_is_on(self.svc.db.pool, rec.chat_id, rec.account_id):
                return
            at = datetime.fromtimestamp(rec.msg_date, UTC)
            await self.operator_start(rec.chat_id, rec.account_id, rec.msg_id, at)
            return
        if own:  # the operator answered an undelivered appeal: from now on the player's silence counts (D-AS-51)
            await self.svc.db.pool.execute(
                "UPDATE as15_appeals SET fields = fields - 'stale', last_msg_at = now() WHERE tg_id = $1 "
                "AND account_id = $2 AND status = 'operator' AND fields ? 'stale'", rec.chat_id, rec.account_id)
        if rec.sender_id != rec.chat_id or not external:
            return
        # The debug mode (/asd15): Autosup 1.5 leads the tester on any account, whatever his role (D-AS-30).
        debug = self.debug.state(rec.chat_id, rec.account_id) is not None
        if debug:
            if rec.sender_role in BOT_ROLES or self.led_by_old(rec.chat_id, rec.account_id, rec.sender_role):
                return
        elif not self.on(rec.account_id) or not self.person(rec.chat_id, rec.sender_role):
            return
        pool = self.svc.db.pool
        if await AS10.debug_is_on(pool, rec.chat_id, rec.account_id):  # /asd: Autosup 1.0 leads the dialog (D-AS-54)
            async with self.locks.of(rec.chat_id, rec.account_id):
                mine = await pool.fetchval("SELECT id FROM as15_appeals WHERE id = (" + AS_api.IS_OPEN + ")",
                                           rec.chat_id, rec.account_id)
                if mine is not None:  # one open appeal per dialog: ours gives way, as the live one to /asd in 1.0
                    await self.engine.close(int(mine), "debug")
                await self.debug.flush()
            return
        row = await pool.fetchrow("SELECT media_type, file_name FROM messages WHERE chat_id = $1 AND msg_id = $2 "
                                  "AND account_id = $3 ORDER BY version DESC LIMIT 1", rec.chat_id, rec.msg_id,
                                  rec.account_id)
        at = datetime.fromtimestamp(rec.msg_date, UTC)
        if row is not None and row["media_type"] == "pdf":
            self.pdf.start(rec.account_id, rec.chat_id, rec.msg_id)  # read in the background, outside the lock
        async with self.locks.of(rec.chat_id, rec.account_id):
            if await self._not_ours(rec.chat_id, rec.account_id):
                return
            appeal_id = await pool.fetchval(AS_api.FIND_OPEN, rec.chat_id, rec.account_id)
            card = None
            if appeal_id is not None and not debug and AS_receipt.order_numbers(rec.text or ""):
                card = await pool.fetchval("SELECT status FROM as15_appeals WHERE id = $1", appeal_id)
            if card == "operator" and not await self.operator_busy(rec.chat_id, rec.account_id, rec.msg_id):
                # The card of the order from the player while the operator is silent (D-AS-43): Autosup takes it.
                await self.engine.close(int(appeal_id), "card")
                appeal_id = await self.engine.open(rec.chat_id, rec.account_id, "GREET", debug=False)
                await self.engine.take(int(appeal_id), rec.msg_id, at, rec.text or "", None, None)
                await self.engine.result(int(appeal_id), "DOP")
                await self.debug.flush()
                return
            if appeal_id is None and not debug and await self.operator_busy(rec.chat_id, rec.account_id, rec.msg_id):
                return  # the operator leads this dialog himself (D-AS-40); «Добрый день» hands it to Autosup
            if appeal_id is None:
                # Back within 24 h after an appeal with an order closed by his silence: «по этой заявке?» (D-AS-31).
                back = await self.engine.returning(rec.chat_id, rec.account_id, debug=debug)
                appeal_id = await self.engine.open(rec.chat_id, rec.account_id, "RETURN" if back else "GREET",
                                                   debug=debug, fields=back)
                if not back and not debug:
                    # The player's earlier messages with no answer of the account (D-AS-39): the question may be there.
                    for m in await self.unanswered(rec.chat_id, rec.account_id, rec.msg_id):
                        await self.engine.take(int(appeal_id), int(m["msg_id"]), at, m["text"] or "",
                                               m["media_type"], m["file_name"])
            await self.engine.take(int(appeal_id), rec.msg_id, at, rec.text or "",
                                   row["media_type"] if row else None, row["file_name"] if row else None)
            await self.debug.flush()

    # ---- the waiting of the stages -----------------------------------------------------------------------------
    async def periodic(self) -> None:
        """Ticks and watchers without a lock of the module (TZ-06): every appeal under the lock of its dialog, at most
        `tick_timeout_s`; a tick that hangs is left for the next round, the others go on."""
        limit = self.cfg().tick_timeout_s
        for appeal_id in await self.engine.due():
            await self.under_lock(appeal_id, lambda a=appeal_id: self.engine.tick(a), limit, "tick")
        now = datetime.now(UTC)
        # The watchers (D-AS-31): DOP<30 at the end of its regulation; appeals that hang. Each appeal under its lock.
        if now >= self._watch_at:
            self._watch_at = now + timedelta(seconds=WATCH_EVERY_S)
            for job in (self.engine.watch, self.engine.stuck, self.engine.stale):
                try:
                    await job()
                except Exception:
                    log.exception("AS1.5: %s", job.__name__)
        idle = now - timedelta(hours=self.cfg().operator_idle_hours)
        for r in await self.svc.db.pool.fetch(
                "SELECT id FROM as15_appeals WHERE status = 'operator' AND origin = 'pool' "
                "AND NOT (fields ? 'stale') "  # our answer did not reach him: not his silence (D-AS-51)
                "AND coalesce(last_msg_at, stage_at) < $1",
                idle):
            await self.under_lock(int(r["id"]), lambda a=int(r["id"]): self._close_idle(a, idle), limit, "idle")
        if now - self._pruned_at > timedelta(minutes=PRUNE_EVERY_MIN):
            self._pruned_at = now
            self.locks.prune()
        await self.debug.flush()

    async def _close_idle(self, appeal_id: int, idle: datetime) -> None:
        row = await self.engine.appeal(appeal_id)
        if (row is not None and row["status"] == "operator" and "stale" not in fields_of(row)
                and (row["last_msg_at"] or row["stage_at"]) < idle):
            await self.engine.close(appeal_id, "ignored", silent=True)

    async def under_lock(self, appeal_id: int, work: Any, timeout_s: float, what: str) -> None:
        """`work()` for one appeal under the lock of its dialog, at most `timeout_s` (TZ-06)."""
        row = await self.engine.appeal(appeal_id)
        if row is None:
            return
        try:
            async with self.locks.row(row):
                await asyncio.wait_for(work(), timeout_s)
        except TimeoutError:
            log.warning("AS1.5: appeal #%s %s timeout", appeal_id, what)
        except Exception:
            log.exception("AS1.5: appeal #%s, %s", appeal_id, what)

    async def _read_pdf(self, account_id: int, tg_id: int, msg_id: int) -> str | None:
        """The text of the PDF of the player (downloaded by the account of the dialog, PDFR); None: not read. Runs in
        the background (AS_locks.PdfCache), never under the lock of a dialog (TZ-06)."""
        from autocash.modules.pdf_reader import PDFR_contract

        download = self.svc.download
        if download is None:
            return None
        with tempfile.TemporaryDirectory(prefix="as15_receipt_") as folder:
            path = await download(account_id, tg_id, msg_id, str(Path(folder) / "receipt.pdf"), urgent=True)
            return None if path is None else await PDFR_contract.to_text(path)
