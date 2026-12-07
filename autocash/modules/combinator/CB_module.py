"""CB: Combinator - a chain of actions assembled from the arguments of /cb (CB_readme.md, D-CB-1..5).

    /cb to:@mbkassa_rucash_bot fwd reply:/mailing        (as an answer to the message to forward)

The module knows HOW to act (forward, send, answer the step before) and in WHICH order; it never knows what
a text means to the receiver. Everything goes through the Outbox, with its limits, FloodWait and fuse:
  1. `handle` (command.cb): rights (staff), parse, a row in `cb_runs`; a mistake is answered at once;
  2. the worker (`periodic`, every PERIODIC_S) moves every open run:
       wait_next -> new: the next forwarded message of the author in that chat is found in `messages`;
       new -> queued:    one account is chosen, the receiver (and a public source) resolved, ONE Outbox task
                         is written with the other steps as its chain: same account, same chat, in order;
       queued -> done / failed: the tasks of the steps are watched by their dedup keys;
  3. the status message: sent once the tasks are queued (or while fwd:next waits), edited at the final,
     then deleted `status_ttl_s` later by the Outbox.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from autocash.core.commands.rights import deny
from autocash.core.directory import STAFF
from autocash.core.outbox.OBX_tasks import OutboundDraft, chain_step
from autocash.core.telegram.api import FloodWait, TelegramError
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.combinator.CB_parser import ParseError, Plan, Source, describe, parse

log = logging.getLogger(__name__)

PREFIX = "CB"
NAME = "combinator"
COMMAND = "cb"
OPEN = ("wait_next", "new", "queued")
FINAL = ("done", "failed")
PERIODIC_S = 0.5


class CBConfig(BaseModel):
    status_ttl_s: float = 300.0  # the status message is deleted this long after its final text
    next_wait_s: float = 300.0  # fwd:next waits this long for the forwarded message
    run_timeout_s: float = 900.0  # a run not final in this time ends failed


class Refused(Exception):
    """A run can not go on: the text is the reason shown in the status."""


def db_source(number: int) -> tuple[int, int]:
    """fwd:db:<n> - a message by its number in the database. STUB (D-CB-4): the database of messages for the
    combinator does not exist yet; when it does, return (chat, message) here."""
    raise Refused(f"fwd:db:{number} — источник «база данных» пока не подключён")


class CombinatorModule(Module):
    name: ClassVar[str] = NAME
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    config_model: ClassVar[type[BaseModel] | None] = CBConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "CB_migrations"
    periodic_s: ClassVar[float | None] = PERIODIC_S

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> CBConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return CBConfig.model_validate(mod.config if mod is not None else {})

    # ---- /cb ---------------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type != f"command.{COMMAND}" or rec.origin == "system":
            return
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in STAFF:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        try:
            plan = parse(rec.text)
            src = self._source_now(plan, rec.chat_id, rec.reply_to)
        except (ParseError, Refused) as exc:
            reply = ctx.reply(f"{PREFIX}: {exc}", rule=f"command.{COMMAND}", kind="command_reply")
            reply.delete_after_s = self.cfg().status_ttl_s
            return
        # Ids of a basic group or a dialog belong to the account that received them (scope): only it can forward.
        src_account = rec.account_id if src is not None and not _shared(src[0]) else None
        ctx.execute(
            "INSERT INTO cb_runs (trace_id, chat_id, cmd_msg_id, cmd_account_id, author, command, state, src_chat, "
            "src_msg, src_account) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10) "
            "ON CONFLICT (trace_id) DO NOTHING",
            rec.trace_id, rec.chat_id, rec.msg_id, rec.account_id, rec.sender_id, rec.text,
            "wait_next" if plan.waits_next else "new", src[0] if src else None, src[1] if src else None, src_account)

    @staticmethod
    def _source_now(plan: Plan, chat_id: int, reply_to: int | None) -> tuple[int, int] | None:
        """The source known from the command itself: the answered message or a t.me/c link. A public link
        is resolved by the worker, fwd:next is waited for."""
        found: tuple[int, int] | None = None
        for src in plan.forwards:
            if src.kind == "db":
                found = db_source(src.msg_id or 0)
            elif src.kind == "reply":
                if reply_to is None:
                    raise Refused("fwd без ссылки пересылает сообщение, на которое отвечает команда: "
                                  "ответьте /cb на нужное сообщение или дайте fwd:<ссылка> / fwd:next")
                found = (chat_id, reply_to)
            elif src.kind == "link" and src.chat_id is not None and src.msg_id is not None:
                found = (src.chat_id, src.msg_id)
        if len({(s.kind, s.chat_id, s.username, s.msg_id) for s in plan.forwards}) > 1:
            raise Refused("пока поддерживается один источник fwd на команду")
        return found

    # ---- the worker --------------------------------------------------------------------------------------
    async def periodic(self) -> None:
        rows = await self.svc.db.pool.fetch("SELECT * FROM cb_runs WHERE NOT closed ORDER BY id")
        for row in rows:
            try:
                await self._advance(dict(row))
            except FloodWait:
                continue  # a read waits for the account: the next tick tries again
            except Exception:
                log.exception("CB: run %s failed to advance", row["id"])

    async def _advance(self, run: dict[str, Any]) -> None:
        cfg = self.cfg()
        age = time.time() - run["created_at"].timestamp()
        if run["state"] in OPEN and age > cfg.run_timeout_s:
            await self._fail(run, f"не завершено за {cfg.run_timeout_s:.0f} с")
        if run["state"] == "wait_next":
            await self._find_next(run, age, cfg)
        if run["state"] == "new":
            try:
                await self._queue(run)
            except Refused as exc:
                await self._fail(run, str(exc))
        if run["state"] == "queued":
            await self._watch(run)
        await self._status(run, cfg)

    async def _set(self, run: dict[str, Any], **values: Any) -> None:
        run.update(values)
        cols = list(values)
        sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(cols))
        await self.svc.db.pool.execute(f"UPDATE cb_runs SET {sets} WHERE id = $1", run["id"], *values.values())

    async def _fail(self, run: dict[str, Any], error: str) -> None:
        log.info("CB: run %s failed: %s", run["id"], error)
        await self._set(run, state="failed", error=error, finished_at=_now())

    async def _find_next(self, run: dict[str, Any], age: float, cfg: CBConfig) -> None:
        """fwd:next: the first forwarded message of the author in the chat after the command (D-CB-4)."""
        row = await self.svc.db.pool.fetchrow(
            "SELECT scope_id, msg_id, account_id FROM messages WHERE chat_id = $1 AND sender_id = $2 AND forwarded "
            "AND version = 0 AND msg_id > $3 AND scope_id IN (0, $4) "
            "AND msg_date >= $5::timestamptz - interval '1 minute' "
            "ORDER BY msg_id LIMIT 1",
            run["chat_id"], run["author"], run["cmd_msg_id"], run["cmd_account_id"], run["created_at"])
        if row is not None:
            await self._set(run, state="new", src_chat=run["chat_id"], src_msg=row["msg_id"],
                            src_account=row["account_id"] if row["scope_id"] else None)
        elif age > cfg.next_wait_s:
            await self._fail(run, f"пересланное сообщение не пришло за {cfg.next_wait_s:.0f} с")

    # ---- new -> queued -----------------------------------------------------------------------------------
    async def _queue(self, run: dict[str, Any]) -> None:
        plan = parse(run["command"])
        svc = self.svc
        account = self._account(run, plan)
        if svc.outbox is None or svc.resolve is None:
            raise Refused("Outbox недоступен")
        to = await self._resolve(account, plan.to, "получатель")
        if to < 0:
            members, _ = svc.chats().get(to, ([], None))
            if account not in members:
                raise Refused(f"аккаунт {account} не состоит в чате получателя {plan.to}")
        src_chat, src_msg = run["src_chat"], run["src_msg"]
        public = next((s for s in plan.forwards if s.kind == "link" and s.username), None)
        if public is not None:
            src_chat, src_msg = await self._resolve(account, public.username or "", "источник"), public.msg_id
        drafts: list[tuple[OutboundDraft, bool]] = []
        for i, step in enumerate(plan.steps):
            key = f"{PREFIX.lower()}:{run['id']}:step:{i}"
            if step.verb == "fwd":
                draft = OutboundDraft(chat_id=to, text="", rule="cb.fwd", via_account=account, action="forward",
                                      fwd_chat_id=src_chat, fwd_msg_id=src_msg, dedup_key=key)
            else:
                draft = OutboundDraft(chat_id=to, text=step.text or "", rule=f"cb.{step.verb}", via_account=account,
                                      dedup_key=key)
            drafts.append((draft, step.verb == "reply"))
        first = drafts[0][0]
        first.chain = [chain_step(d, reply_prev=r) for d, r in drafts[1:]] or None
        await svc.outbox(first, NAME)  # the dedup key: a repeated tick writes nothing more
        await self._set(run, state="queued", target=to, account_id=account, steps=len(drafts), src_chat=src_chat,
                        src_msg=src_msg, queued_at=_now())

    def _account(self, run: dict[str, Any], plan: Plan) -> int:
        """ONE account runs every step (D-CB-3): `from:` if given; else an active user account that sees the
        source, the one that received the command first."""
        active = self.svc.accounts()
        if plan.sender is not None:
            if plan.sender not in active:
                raise Refused(f"from:{plan.sender} — аккаунт не активен или не в пуле")
            candidates = [plan.sender]
        else:
            candidates = [a for a, kind in active.items() if kind == "user"]
        if run["src_account"] is not None:
            candidates = [a for a in candidates if a == run["src_account"]]
            if not candidates:
                raise Refused(f"источник виден только аккаунту {run['src_account']}, он не активен или не выбран")
        elif run["src_chat"] is not None and run["src_chat"] < 0:
            members, _ = self.svc.chats().get(run["src_chat"], ([], None))
            candidates = [a for a in candidates if a in members]
            if not candidates:
                raise Refused(f"ни один активный аккаунт{' ' + str(plan.sender) if plan.sender else ''} "
                              f"не состоит в чате источника {run['src_chat']}")
        if not candidates:
            raise Refused("нет активного аккаунта пула")
        return sorted(candidates, key=lambda a: (a != run["cmd_account_id"], a))[0]

    async def _resolve(self, account: int, ref: int | str, what: str) -> int:
        if isinstance(ref, int):
            return ref
        assert self.svc.resolve is not None
        try:
            return await self.svc.resolve(account, ref)
        except FloodWait:
            raise
        except TelegramError as exc:
            raise Refused(f"{what} {ref}: {exc.code}") from exc

    # ---- queued -> done / failed -------------------------------------------------------------------------
    async def _watch(self, run: dict[str, Any]) -> None:
        keys = [f"{PREFIX.lower()}:{run['id']}:step:{i}" for i in range(run["steps"])]
        rows = {r["dedup_key"]: r for r in await self.svc.db.pool.fetch(
            "SELECT dedup_key, status, reason_code, finished_at FROM outbound_tasks WHERE dedup_key = ANY($1)", keys)}
        plan = parse(run["command"])
        for i, key in enumerate(keys):
            row = rows.get(key)
            if row is None or row["finished_at"] is None:
                return  # this step is still on its way (or not made yet: the one before is not delivered)
            if row["status"] != "delivered":
                await self._fail(run, f"шаг {i + 1} ({plan.steps[i].verb}): {row['reason_code'] or row['status']}")
                return
        await self._set(run, state="done", finished_at=_now())

    # ---- the status message ------------------------------------------------------------------------------
    def _text(self, run: dict[str, Any]) -> str | None:
        head = f"{PREFIX} #{run['id']}"
        state = run["state"]
        if state == "new":
            return None  # answered once the tasks are queued
        if state == "wait_next":
            return f"{head} ⏳ жду пересланное сообщение"
        plan = parse(run["command"])
        what = describe(plan)
        where = f" · {plan.to} · аккаунт {run['account_id']}" if run["account_id"] is not None else ""
        if state == "queued":
            return f"{head} ⏳ поставлено: {what}{where}"
        if state == "done":
            return f"{head} ✅ выполнено: {what}{where}"
        return f"{head} ❌ {run['error']}" + (f"\n{what}{where}" if where else "")

    async def _status(self, run: dict[str, Any], cfg: CBConfig) -> None:
        """Sent once, then edited to the current state; deleted `status_ttl_s` after the final text (D-CB-5)."""
        text = self._text(run)
        if text is None or text == run["shown"]:
            return
        final = run["state"] in FINAL
        key = f"{PREFIX.lower()}:{run['id']}:status"
        sent = await self.svc.db.pool.fetchrow(
            "SELECT status, delivered_msg_id, account_id, finished_at FROM outbound_tasks WHERE dedup_key = $1", key)
        assert self.svc.outbox is not None
        ttl = cfg.status_ttl_s if final else None
        chat = run["chat_id"]
        if sent is None:
            await self.svc.outbox(OutboundDraft(
                chat_id=chat, text=text, rule="cb.status", kind="command_reply", reply_to=run["cmd_msg_id"],
                via_account=run["cmd_account_id"] if chat > 0 else None, dedup_key=key, delete_after_s=ttl), NAME)
            await self._set(run, shown=text, closed=final)
            return
        if sent["finished_at"] is None:
            return  # the status is on its way: edited once Telegram gave it a number
        if sent["status"] != "delivered" or sent["delivered_msg_id"] is None:
            if final:
                await self._set(run, closed=True)  # nothing to edit
            return
        edits = run["edits"] + 1
        await self.svc.outbox(OutboundDraft(
            chat_id=chat, text=text, rule="cb.status.edit", kind="command_reply", action="edit",
            target_msg_id=sent["delivered_msg_id"], via_account=sent["account_id"],
            dedup_key=f"{key}:edit:{edits}", delete_after_s=ttl), NAME)
        await self._set(run, shown=text, edits=edits, closed=final)


def _shared(chat_id: int) -> bool:
    """Supergroups and channels: message ids are the same for every account."""
    return chat_id <= -1_000_000_000_000


def _now() -> datetime:
    return datetime.now(UTC)


__all__ = ["CBConfig", "CombinatorModule", "Source", "db_source"]
