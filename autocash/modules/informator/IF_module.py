"""IF - Informator: mailings of the bot to groups and to players (IF_readme.md, D-IF-1).

The dialog is the bot's («ℹ️ Informator ℹ️» for admin / dev, BOT_informator.py); a draft becomes a mailing
(`IF_store.create`), and this module sends it through the Outbox, priority 7, `sender any`:

  * groups (dop / ww / sup): the text (with the picture from cbc db, if there is one) goes to every chosen group;
  * players: the text goes ONCE into the group info, then for every player a task `/send_to_user <TGID>` as an answer
    to that text, one after another (the next goes when the platform answered the one before); for all players -
    one answer `/mailing`. Players get no pictures. The answer of the platform «Пользователь с id … не найден» makes
    the player «not sent»;
  * the report «Рассылка №N / дата время / Отправлено / Не отправлено / Текст» goes to the author in the bot and,
    for players, into the group info.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.informator import IF_text as T

log = logging.getLogger(__name__)
NAME = "informator"
TASK_FIELDS = "status, finished_at, reason_code, delivered_msg_id, account_id"
NOT_FOUND = "не найден"  # the platform: «Пользователь с id … не найден.»


REPLY_WINDOW = 100_000  # messages: the answer of the platform is among the latest ones (D-IF-1)


class IFConfig(BaseModel):
    priority: int = 7  # the mailing itself (customer 2026-12-16); the report goes at the common priority
    window: int = 1  # commands for players on their way at once (1: the next one after the answer of the platform)
    reply_wait_s: float = 10.0  # how long the answer of the platform to a command is waited for
    pic_wait_s: float = 180.0  # how long the card of the picture in cbc db is waited for
    text_wait_s: float = 900.0  # how long an account of the pool for the group info is waited for
    timezone: str = "Europe/Moscow"


class InformatorModule(Module):
    name: ClassVar[str] = NAME
    config_model: ClassVar[type[BaseModel] | None] = IFConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "IF_migrations"
    periodic_s: ClassVar[float | None] = 2.0
    retry_safe: ClassVar[bool] = False

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> IFConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return IFConfig.model_validate(mod.config if mod is not None else {})

    async def handle(self, event: Event, ctx: Context) -> None:
        """IF takes no messages: the dialog is the bot's, the answers of the platform are read from `messages`."""

    # ---- the tick ------------------------------------------------------------------------------------------------
    async def periodic(self) -> None:
        if self.svc.outbox is None:
            return
        for row in await self.svc.db.pool.fetch(
                "SELECT * FROM if_mailings WHERE state IN ('queued', 'running') ORDER BY id"):
            try:
                await self.mailing(dict(row))
            except Exception as exc:
                log.exception("IF: mailing %s", row["id"])
                self.svc.error("if.mailing", exc=exc)

    async def mailing(self, m: dict[str, Any]) -> None:
        pool = self.svc.db.pool
        if m["state"] == "queued":
            await pool.execute("UPDATE if_mailings SET state = 'running' WHERE id = $1", m["id"])
        items = await self._items(m["id"])
        if m["category"] == "player":
            await self._players(m, items)
        else:
            await self._groups(m, items)
        items = await self._items(m["id"])
        if not any(i["state"] in ("wait", "queued", "delivered") for i in items):
            await self._finish(m, items)

    async def _items(self, mailing_id: int) -> list[dict[str, Any]]:
        return [dict(r) for r in await self.svc.db.pool.fetch(
            "SELECT * FROM if_items WHERE mailing_id = $1 ORDER BY id", mailing_id)]

    async def _set(self, item_id: int, state: str, reason: str | None = None, **more: Any) -> None:
        sets = ", ".join(["state = $2", "reason = $3", *(f"{c} = ${i + 4}" for i, c in enumerate(more))])
        await self.svc.db.pool.execute(f"UPDATE if_items SET {sets} WHERE id = $1", item_id, state, reason,
                                       *more.values())

    async def _task(self, key: str | None) -> dict[str, Any] | None:
        row = await self.svc.db.pool.fetchrow(
            f"SELECT {TASK_FIELDS} FROM outbound_tasks WHERE dedup_key = $1", key)
        return dict(row) if row is not None else None

    async def _send(self, draft: OutboundDraft) -> None:
        assert self.svc.outbox is not None
        await self.svc.outbox(draft, NAME)

    # ---- groups --------------------------------------------------------------------------------------------------
    async def _groups(self, m: dict[str, Any], items: list[dict[str, Any]]) -> None:
        age = (datetime.now(UTC) - m["created_at"]).total_seconds()
        for it in items:
            if it["state"] == "wait":
                await self._queue_group(m, it, age)
            elif it["state"] == "queued":
                task = await self._task(it["dedup_key"])
                if task is not None and task["finished_at"] is not None:
                    if task["status"] == "delivered":
                        await self._set(it["id"], "sent")
                    else:
                        await self._set(it["id"], "failed", str(task["reason_code"] or task["status"]))

    async def _queue_group(self, m: dict[str, Any], it: dict[str, Any], age: float) -> None:
        cfg, chat = self.cfg(), int(it["chat_id"])
        via: int | None = None
        card: tuple[int, int] | None = None
        if m["cbc_pic"] is not None:
            card = await C.pic_card(self.svc.db.pool, int(m["cbc_pic"]))
            if card is None:
                if age > cfg.pic_wait_s:
                    await self._set(it["id"], "failed", "нет картинки в cbc db")
                return  # the card of the picture is made by CBC: waited for
            chats = self.svc.chats()
            ready = sorted(a for a in self.svc.accounts()
                           if a in chats.get(chat, ([], None))[0] and a in chats.get(card[0], ([], None))[0])
            if not ready:
                await self._set(it["id"], "failed", "нет аккаунта пула в группе и в cbc db")
                return
            via = ready[(int(m["id"]) + int(it["id"])) % len(ready)]
        draft = OutboundDraft(
            chat_id=chat, text=m["plain"], entities=_entities(m["entities"]) or None, rule="if.group", kind="bulk",
            priority=cfg.priority, sender="any", via_account=via, dedup_key=it["dedup_key"],
            media_chat_id=card[0] if card else None, media_msg_id=card[1] if card else None)
        await self._send(draft)
        await self._set(it["id"], "queued")

    # ---- players -------------------------------------------------------------------------------------------------
    async def _players(self, m: dict[str, Any], items: list[dict[str, Any]]) -> None:
        if m["text_msg"] is None:
            await self._text(m, items)
            return
        cfg = self.cfg()
        now = datetime.now(UTC)
        for it in items:
            if it["state"] == "queued":
                task = await self._task(it["dedup_key"])
                if task is None or task["finished_at"] is None:
                    continue
                if task["status"] != "delivered":
                    await self._set(it["id"], "failed", str(task["reason_code"] or task["status"]))
                elif it["kind"] == "all" or task["delivered_msg_id"] is None:
                    await self._set(it["id"], "sent")
                else:
                    await self._set(it["id"], "delivered", None, msg_id=task["delivered_msg_id"], delivered_at=now)
            elif it["state"] == "delivered":
                await self._answer(m, it, now, cfg)
        fresh = await self._items(m["id"])
        busy = sum(1 for i in fresh if i["state"] in ("queued", "delivered"))
        for it in [i for i in fresh if i["state"] == "wait"][:max(0, cfg.window - busy)]:
            await self._send(OutboundDraft(
                chat_id=int(m["info_chat"]), text="/mailing" if it["kind"] == "all" else f"/send_to_user {it['tg_id']}",
                rule="if.command", kind="bulk", priority=cfg.priority, sender="user",
                via_account=int(m["account_id"]), reply_to=int(m["text_msg"]), dedup_key=it["dedup_key"]))
            await self._set(it["id"], "queued")

    async def _answer(self, m: dict[str, Any], it: dict[str, Any], now: datetime, cfg: IFConfig) -> None:
        """The platform answers a command with a message to it: «Сообщение отправлено пользователю …» or
        «Пользователь с id … не найден». No answer in time - the command went, the player is counted as sent."""
        reply = await self.svc.db.pool.fetchval(
            "SELECT text FROM messages WHERE chat_id = $1 AND reply_to = $2 AND event = 'new' "
            "AND ingest_id > (SELECT max(ingest_id) FROM messages) - $3 ORDER BY ingest_id LIMIT 1",
            int(m["info_chat"]), int(it["msg_id"]), REPLY_WINDOW)  # no index by reply_to: only the fresh tail
        if reply is not None:
            if NOT_FOUND in str(reply).lower():
                await self._set(it["id"], "failed", str(reply)[:200])
            else:
                await self._set(it["id"], "sent")
        elif (now - it["delivered_at"]).total_seconds() > cfg.reply_wait_s:
            await self._set(it["id"], "sent", "нет ответа платформы")

    async def _text(self, m: dict[str, Any], items: list[dict[str, Any]]) -> None:
        """The text into the group info: once, by one account that writes the commands too."""
        pool, cfg = self.svc.db.pool, self.cfg()
        age = (datetime.now(UTC) - m["created_at"]).total_seconds()
        if m["text_key"] is None:
            chat = int(m["info_chat"])
            accounts = self.svc.accounts()
            users = sorted(a for a in self.svc.chats().get(chat, ([], None))[0] if accounts.get(a) == "user")
            if not users:
                if age > cfg.text_wait_s:
                    await self._fail_all(m, "нет пользовательского аккаунта пула в группе info")
                return
            card: tuple[int, int] | None = None
            if m["cbc_pic"] is not None and any(i["kind"] == "all" for i in items):
                # «Всем» - /mailing takes a picture (customer 2026-12-16); /send_to_user does not
                card = await C.pic_card(pool, int(m["cbc_pic"]))
                if card is None:
                    if age > cfg.pic_wait_s:
                        await self._fail_all(m, "нет картинки в cbc db")
                    return
                in_db = self.svc.chats().get(card[0], ([], None))[0]
                users = [a for a in users if a in in_db]
                if not users:
                    await self._fail_all(m, "нет пользовательского аккаунта пула в группе info и в cbc db")
                    return
            account, key = users[int(m["id"]) % len(users)], f"if:{m['id']}:text"
            await self._send(OutboundDraft(
                chat_id=chat, text=m["plain"], entities=_entities(m["entities"]) or None, rule="if.text",
                kind="bulk", priority=cfg.priority, sender="user", via_account=account, dedup_key=key,
                media_chat_id=card[0] if card else None, media_msg_id=card[1] if card else None))
            await pool.execute("UPDATE if_mailings SET text_key = $2, account_id = $3 WHERE id = $1",
                               m["id"], key, account)
            return
        task = await self._task(m["text_key"])
        if task is None or task["finished_at"] is None:
            return
        if task["status"] != "delivered":
            await self._fail_all(m, f"текст не отправлен: {task['reason_code'] or task['status']}")
        elif task["delivered_msg_id"] is None:
            await self._fail_all(m, "номер сообщения с текстом неизвестен")
        else:
            await pool.execute("UPDATE if_mailings SET text_msg = $2, account_id = $3 WHERE id = $1",
                               m["id"], task["delivered_msg_id"], task["account_id"])

    async def _fail_all(self, m: dict[str, Any], reason: str) -> None:
        await self.svc.db.pool.execute(
            "UPDATE if_items SET state = 'failed', reason = $2 WHERE mailing_id = $1 AND state IN ('wait', 'queued')",
            m["id"], reason)
        await self.svc.db.pool.execute("UPDATE if_mailings SET error = $2 WHERE id = $1", m["id"], reason)

    # ---- the end -------------------------------------------------------------------------------------------------
    async def _finish(self, m: dict[str, Any], items: list[dict[str, Any]]) -> None:
        cfg = self.cfg()
        sent = sum(1 for i in items if i["state"] == "sent")
        failed = [str(i["title"] or i["ref"] or i["tg_id"] or i["chat_id"]) for i in items if i["state"] == "failed"]
        text = T.report(int(m["id"]), datetime.now(UTC), sent, failed, str(m["plain"]), cfg.timezone)
        await self._send(OutboundDraft(chat_id=int(m["author"]), text=text, rule="if.report", kind="client_reply",
                                       via_account=int(m["bot_id"]), sender="bot",
                                       dedup_key=f"if:{m['id']}:report:author"))
        if m["category"] == "player" and m["info_chat"] is not None:
            await self._send(OutboundDraft(chat_id=int(m["info_chat"]), text=text, rule="if.report", kind="notify",
                                           sender="any", dedup_key=f"if:{m['id']}:report:info"))
        await self.svc.db.pool.execute(
            "UPDATE if_mailings SET state = $2, finished_at = now() WHERE id = $1", m["id"],
            "failed" if sent == 0 and failed else "done")
        log.info("IF: mailing %s done: sent %s, not sent %s", m["id"], sent, len(failed))


def _entities(value: Any) -> list[dict[str, Any]]:
    data = json.loads(value) if isinstance(value, str) else value
    return list(data or [])
