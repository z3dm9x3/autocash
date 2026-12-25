"""AS 1.5: the debug mode /asd15 (customer, 2026-12-07, D-AS-30) - a mode inside Autosup 1.5, apart from its live work.

A tester (staff of the level support and higher, or a TGID of `debug_users`) writes /asd15 in a private dialog to any
account of the pool. Autosup 1.5 then leads his appeal there, whatever `accounts` says and whatever his role:
- the appeal is marked `debug` (as15_appeals.debug): it counts nowhere and is deleted by /asd15 restart and /asd15 off;
- the cards of logs carry 🧪; the handover to the operator is only a line to the tester;
- the deposits of the tester are every card of the groups with the role `asdebug` (whoever's TGID or MelID they
  name), plus the real deposits of the player of /asd15 as (read only);
- the ticket is a card kept in memory (lost on a restart): nothing of it is written to the database.

Commands: /asd15 (on), /asd15 off, restart, info, ticket, manifest, trace, fast, as, stage, set, reload, help.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from autocash.core import logcard
from autocash.core.commands.rights import deny
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.trace.codes import Reason, Status
from autocash.modules.autosup_1_0 import AS_contract as AS10
from autocash.modules.autosup_1_5 import AS_api, AS_search
from autocash.modules.autosup_1_5.AS_search import Deposit

if TYPE_CHECKING:
    from autocash.core.record import MessageRecord
    from autocash.modules.api import Context
    from autocash.modules.autosup_1_5.AS_module import Autosup15Module

log = logging.getLogger(__name__)

COMMAND = "asd15"
COMMANDS = (COMMAND,)
COMMAND_TYPES = tuple(f"command.{c}" for c in COMMANDS)
GROUP_ROLE = "asdebug"
MARK = "🧪"
TESTER_ROLES = frozenset({"support", "manager", "admin", "dev"})
FAST_WAIT_S = 10.0  # /asd15 fast: a timer of a stage (5 min of DOP<30-FACT) -> 10 s
FAST_TIMEOUT_S = 30.0  # the silence of the player (2 h of MORE) -> 30 s
FAST_REPLY_S = 3.0  # the silence before a reply is read
FAST_DOP_S = 120.0  # fast: the regulation of a deposit, 30 min from the receipt -> 120 s (D-BOT-6)
FAST_WW_S = 180.0  # fast: the regulation of a withdrawal, 48 h from ✅ -> 180 s (D-BOT-6)
PAID = "💯"  # a card of a withdrawal of asdebug with it is paid in full (orders_paid of the live work)
CHUNK = 3800  # a Telegram message holds 4096 characters
MSK = ZoneInfo("Europe/Moscow")

HELP = (f"{MARK} AS 1.5 debug — команды:\n"
        "/asd15 — включить отладку в этом диалоге\n"
        "/asd15 off — выключить, удалить отладочные обращения\n"
        "/asd15 restart — удалить текущее обращение, следующее сообщение начнёт новое\n"
        "/asd15 info — карточка обращения: стадия, таймеры, поля, переходы, журнал\n"
        "/asd15 ticket — карточка тикета\n"
        "/asd15 manifest — категории, типы кейсов, этапы, стадии, переходы, триггеры\n"
        "/asd15 trace [on|off] — строка о каждом шаге\n"
        "/asd15 fast [on|off] — короткие таймеры (10 с, 30 с)\n"
        "/asd15 as <TGID|MelID> | off — ещё и настоящие заявки этого игрока\n"
        "/asd15 stage <КОД> — перейти в стадию\n"
        "/asd15 set category <КОД> | set type <КОД>\n"
        "/asd15 reload — перечитать справочники")


@dataclass(slots=True)
class State:
    trace: bool = False
    fast: bool = False
    as_tg: int | None = None
    as_mel: str | None = None


class Debug:
    def __init__(self, mod: Autosup15Module) -> None:
        self.mod = mod
        self.states: dict[tuple[int, int], State] = {}
        self.tickets: dict[int, dict[str, str]] = {}  # appeal -> the ticket card (memory only)
        self._lines: dict[int, list[str]] = {}  # appeal -> trace lines not sent yet
        self._dirty: set[int] = set()  # debug appeals changed since the last flush
        self._who: dict[int, tuple[int, int, bool]] = {}  # appeal -> (tester, account, debug)
        self._flush_lock = asyncio.Lock()  # one flush at a time: the dialogs have locks of their own (TZ-06)

    @property
    def pool(self) -> Any:
        return self.mod.svc.db.pool

    async def load(self) -> None:
        self.states = {(int(r["tg_id"]), int(r["account_id"])): State(r["trace"], r["fast"], r["as_tg"], r["as_mel"])
                       for r in await self.pool.fetch("SELECT * FROM as15_debug")}

    def state(self, tg_id: int, account_id: int) -> State | None:
        return self.states.get((tg_id, account_id))

    def of(self, row: Any) -> State | None:
        return self.state(int(row["tg_id"]), int(row["account_id"])) if row is not None and row["debug"] else None

    def allowed(self, tg_id: int | None) -> bool:
        if tg_id is None:
            return False
        rt = self.mod.svc.runtime()
        return rt.directory.user_role(tg_id) in TESTER_ROLES or tg_id in self.mod.cfg().debug_users

    # ---- the engine asks ------------------------------------------------------------------------------------------
    def timer(self, row: Any, seconds: float | None, fast: float) -> float | None:
        st = self.of(row)
        return min(seconds, fast) if seconds and st is not None and st.fast else seconds

    def reply_wait(self, row: Any, seconds: float) -> float:
        st = self.of(row)
        return min(seconds, FAST_REPLY_S) if st is not None and st.fast else seconds

    async def _appeal_who(self, appeal_id: int) -> tuple[int, int, bool] | None:
        who = self._who.get(appeal_id)
        if who is None:
            row = await self.pool.fetchrow("SELECT tg_id, account_id, debug FROM as15_appeals WHERE id = $1", appeal_id)
            if row is None:
                return None
            who = self._who[appeal_id] = (int(row["tg_id"]), int(row["account_id"]), bool(row["debug"]))
        return who

    async def journal(self, appeal_id: int, what: str, before: Any, after: Any, note: str) -> None:
        """A step of a debug appeal: its ticket is refreshed at the flush; with /asd15 trace - a line to the tester."""
        who = await self._appeal_who(appeal_id)
        if who is None or not who[2]:
            return
        self._dirty.add(appeal_id)
        st = self.state(who[0], who[1])
        if st is None or not st.trace:
            return
        d = self.mod.directory
        tail = f" ({note})" if note else ""
        if what == "stage":
            s = d.stages.get(str(after))
            step = f"этап {s.step} {d.steps.get(s.step, '')} · " if s else ""
            line = f"▶ {after} — {step}{s.title if s else ''}{tail}"
        elif what == "result":
            line = f"· {before}: результат «{after}»"
        elif what in ("category", "case_type"):
            line = f"◆ {'категория' if what == 'category' else 'тип кейса'}: {before} → {after}"
        elif what == "status":
            line = f"■ статус: {before or '—'} → {after}{tail}"
        elif what == "deposit":
            line = f"💳 заявка {after}{tail}"
        else:
            line = f"· {what}: {before} → {after}{tail}"
        self._lines.setdefault(appeal_id, []).append(line)

    async def flush(self) -> None:
        """Send the trace lines gathered; refresh the tickets of the debug appeals that changed."""
        async with self._flush_lock:
            await self._flush()

    async def _flush(self) -> None:
        dirty, self._dirty = self._dirty, set()
        for appeal_id in dirty:
            try:
                await self.ticket(appeal_id, refresh=True)
            except Exception:
                log.exception("AS1.5 debug: the ticket of #%s", appeal_id)
        lines, self._lines = self._lines, {}
        for appeal_id, rows in lines.items():
            who = await self._appeal_who(appeal_id)
            if who is not None and rows:
                await self.say(who[0], who[1], f"{MARK} #{appeal_id}\n" + "\n".join(rows), key=f"trace:{appeal_id}")

    async def handover(self, row: Any) -> None:
        await self.say(int(row["tg_id"]), int(row["account_id"]),
                       f"{MARK} Обращение #{row['id']} передано оператору (стадия {row['stage']}). Операторов не "
                       "зовём: это отладка. /asd15 restart — начать заново.", key=f"handover:{row['id']}")

    # ---- deposits of a tester --------------------------------------------------------------------------------------
    def _debug_chats(self) -> list[int]:
        rt = self.mod.svc.runtime()
        bare = [g for g, role in rt.directory.groups.items() if role == GROUP_ROLE]
        return [c for b in bare for c in (-int(f"100{b}"), -b)]

    async def group_deposits(self, days: float) -> list[Deposit]:
        """The deposits of the cards in the groups `asdebug`: the newest version of every message, read by the parser
        of orders (orders_parse), grouped by the Deposit ID."""
        chats = self._debug_chats()
        if not chats or not await self.pool.fetchval("SELECT to_regprocedure('orders_parse(text, text)') IS NOT NULL"):
            return []
        rows = await self.pool.fetch(
            "SELECT * FROM (SELECT DISTINCT ON (chat_id, msg_id) chat_id, msg_id, msg_date, file_name, deleted_at, "
            "orders_parse(text, media_type) AS f FROM messages WHERE chat_id = ANY($1::bigint[]) AND msg_date >= $2 "
            "AND text IS NOT NULL ORDER BY chat_id, msg_id, version DESC) x "
            "WHERE deleted_at IS NULL AND f ? 'deposit_id' "
            # The cards the test drive posted there (D-AS-34): own messages of the pool are not stored in messages.
            "UNION ALL SELECT chat_id, delivered_msg_id, coalesce(confirmed_at, created_at), NULL, NULL, "
            "orders_parse(text, NULL) FROM outbound_tasks WHERE rule = 'as1.drive' AND chat_id = ANY($1::bigint[]) "
            "AND delivered_msg_id IS NOT NULL AND created_at >= $2 AND orders_parse(text, NULL) ? 'deposit_id' "
            "ORDER BY 3, 2",
            chats, datetime.now(UTC) - timedelta(days=days))
        found: dict[int, dict[str, Any]] = {}
        for r in rows:
            f = r["f"] if isinstance(r["f"], dict) else json.loads(r["f"])
            try:
                dep = int(f["deposit_id"])
            except (KeyError, ValueError):
                continue
            d = found.setdefault(dep, {"status": "open", "created_at": r["msg_date"], "amount": None})
            kind = f.get("kind")
            if f.get("amount") is not None and d["amount"] is None:
                d["amount"] = _dec(f["amount"])
            if kind == "receipt":
                d.setdefault("receipt_at", r["msg_date"])
                d["chat_id"], d["msg_id"], d["receipt_file"] = r["chat_id"], r["msg_id"], r["file_name"]
                if d["status"] == "open":
                    d["status"] = "receipt"
            outcome = "success" if kind == "accepted" else (
                ("rejected" if "receipt_at" in d else "cancelled") if kind == "cancel" else f.get("outcome"))
            if outcome in ("success", "rejected", "cancelled"):
                d["status"], d["final_at"] = outcome, r["msg_date"]
                d["cancel_reason"] = f.get("cancel_reason")
        return [Deposit(dep, d["amount"], None, d["status"], False, d.get("chat_id"), d.get("msg_id"),
                        d["created_at"], GROUP_ROLE, receipt_file=d.get("receipt_file"), receipt_at=d.get("receipt_at"),
                        final_at=d.get("final_at"), cancel_reason=d.get("cancel_reason"))
                for dep, d in sorted(found.items(), key=lambda x: x[1]["created_at"], reverse=True)]

    async def group_withdrawals(self, days: float) -> list[dict[str, Any]]:
        """The withdrawals of the cards of the groups asdebug (D-BOT-6), by the code, the newest card of a code first:
        chat / msg - its first card; result - success / fail / none of the newest card; at - when that came (✅);
        paid - a card of the code with 💯."""
        chats = self._debug_chats()
        if not chats or not await self.pool.fetchval("SELECT to_regprocedure('orders_parse(text, text)') IS NOT NULL"):
            return []
        rows = await self.pool.fetch(
            "SELECT * FROM (SELECT DISTINCT ON (chat_id, msg_id) chat_id, msg_id, msg_date, text, deleted_at, "
            "orders_parse(text, media_type) AS f FROM messages WHERE chat_id = ANY($1::bigint[]) AND msg_date >= $2 "
            "AND text IS NOT NULL ORDER BY chat_id, msg_id, version DESC) x "
            "WHERE deleted_at IS NULL AND f->>'kind' = 'withdrawal' "
            "UNION ALL SELECT chat_id, delivered_msg_id, coalesce(confirmed_at, created_at), text, NULL, "
            "orders_parse(text, NULL) FROM outbound_tasks WHERE rule = 'as1.drive' AND chat_id = ANY($1::bigint[]) "
            "AND delivered_msg_id IS NOT NULL AND created_at >= $2 "
            "AND orders_parse(text, NULL)->>'kind' = 'withdrawal' "
            "ORDER BY 3, 2", chats, datetime.now(UTC) - timedelta(days=days))
        found: dict[str, dict[str, Any]] = {}
        for r in rows:
            f = r["f"] if isinstance(r["f"], dict) else json.loads(r["f"])
            code = str(f.get("code") or "")
            if not code:
                continue
            w = found.setdefault(code.lower(), {"code": code, "chat": int(r["chat_id"]), "msg": int(r["msg_id"]),
                                                "created": r["msg_date"], "amount": _dec(f.get("amount")),
                                                "result": "none", "at": None, "paid": False})
            result = str(f.get("result") or "none")
            if result != "none" and result != w["result"]:
                w["result"], w["at"] = result, r["msg_date"]
            if PAID in (r["text"] or ""):
                w["paid"] = True
            w["last"] = r["msg_date"]
        return sorted(found.values(), key=lambda w: w["last"], reverse=True)

    async def newest_withdrawal(self, days: float) -> dict[str, Any] | None:
        ws = await self.group_withdrawals(days)
        return ws[0] if ws else None

    async def find_withdrawal(self, codes: list[str]) -> dict[str, Any] | None:
        wanted = {c.lower() for c in codes}
        w = next((w for w in await self.group_withdrawals(self.mod.cfg().candidate_days)
                  if w["code"].lower() in wanted), None)
        return None if w is None else {**w, "debug": True, "by": "code"}

    async def withdrawal_state(self, f: dict[str, Any]) -> tuple[str, datetime | None]:
        """As Engine.withdrawal_state for a withdrawal of asdebug: paid / success / rejected / open / gone."""
        code = str(f.get("ww_code") or "").lower()
        w = next((w for w in await self.group_withdrawals(self.mod.cfg().candidate_days)
                  if w["code"].lower() == code), None)
        if w is None:
            return "gone", None
        if w["paid"]:
            return "paid", w["at"] or w["last"]
        if w["result"] in ("success", "bare_ok"):
            return "success", w["at"]
        if w["result"] in ("fail", "bare_fail"):
            return "rejected", w["at"]
        return "open", None

    async def deposits(self, row: Any, days: float) -> list[Deposit]:
        st = self.of(row)
        out = await self.group_deposits(days)
        if st is not None and st.as_tg is not None:
            seen = {d.deposit_id for d in out}
            out += [d for d in await AS_search.deposits(self.pool, st.as_tg, days=days) if d.deposit_id not in seen]
        return out

    async def deposit_by_id(self, row: Any, number: int) -> Deposit | None:
        for d in await self.group_deposits(self.mod.cfg().candidate_days):
            if d.deposit_id == number:
                return d
        return await AS_search.deposit_by_id(self.pool, number)

    # ---- writing to the tester ------------------------------------------------------------------------------------
    async def say(self, tg_id: int, account_id: int, text: str, *, key: str,
                  entities: list[dict[str, Any]] | None = None) -> None:
        stamp = int(datetime.now(UTC).timestamp() * 1000)
        parts = [text] if entities is not None and len(text) <= CHUNK else _chunks(text)
        for i, part in enumerate(parts):
            await self.mod.outbox(OutboundDraft(
                chat_id=tg_id, text=part, rule="as15.debug", kind="command_reply", via_account=account_id,
                dedup_key=f"as15:debug:{tg_id}:{account_id}:{key}:{stamp}:{i}",
                entities=entities if len(parts) == 1 else None))

    async def send_card(self, tg_id: int, account_id: int, card: logcard.Card, key: str) -> None:
        text, entities = card.render()
        await self.say(tg_id, account_id, text, key=key, entities=entities)

    # ---- /asd15 ---------------------------------------------------------------------------------------------------
    async def command(self, rec: MessageRecord, ctx: Context, *, own: bool = False) -> None:
        """`own`: written by the account of the pool in the dialog - the debug is for the person of the dialog, and
        the account may always; else the tester wrote it to the account (support+ or `debug_users`)."""
        tg, acc = int(rec.chat_id), int(rec.account_id)
        if not own and not self.allowed(rec.sender_id):
            deny(self.mod.svc.notify, self.mod.svc.runtime(), rec.sender_id, rec.chat_id, COMMAND)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        words = (rec.text or "").split()[1:]
        word = words[0].lower() if words else "on"
        rest = words[1:]
        key = f"cmd:{rec.msg_id}"
        st = self.state(tg, acc)
        if word not in ("off", "help", "?"):  # one Autosup leads a dialog (D-AS-54)
            if await AS10.debug_is_on(self.pool, tg, acc):
                return await self.say(tg, acc, f"{MARK} В этом диалоге включена отладка Autosup 1.0. "
                                      "Сначала выключите её: /asd off", key=key)
            if self.mod.led_by_old(tg, acc):
                return await self.say(tg, acc, f"{MARK} На этом аккаунте игроку отвечает Autosup 1.0. "
                                      "Сначала выключите его на аккаунте", key=key)
            foreign = await self.pool.fetchval(AS_api.FOREIGN, tg, acc)
            if foreign is not None and word in ("on", "stage"):
                return await self.say(tg, acc, f"{MARK} В этом диалоге открыто обращение #{foreign}, его ведёт не "
                                      "Autosup 1.5. Сначала его нужно закрыть", key=key)
        if word in ("help", "?"):
            return await self.say(tg, acc, HELP, key=key)
        if word == "manifest":
            return await self.say(tg, acc, await self.manifest(), key=key)
        if word == "reload":
            await self.mod.reload()
            return await self.say(tg, acc, f"{MARK} справочники перечитаны: {len(self.mod.directory.stages)} стадий, "
                                  f"{len(self.mod.directory.transitions)} переходов", key=key)
        if word == "on":
            return await self.on(tg, acc, key)
        if st is None:
            return await self.say(tg, acc, f"{MARK} Отладка в этом диалоге выключена. Включить: /asd15", key=key)
        if word == "off":
            return await self.off(tg, acc, key)
        if word == "restart":
            gone = await self.restart(tg, acc)
            return await self.say(tg, acc, f"{MARK} " + (f"обращение #{gone} удалено" if gone else "обращения нет")
                                  + ". Следующее сообщение откроет новое.", key=key)
        if word == "info":
            return await self.info(tg, acc, key)
        if word == "ticket":
            return await self.ticket_command(tg, acc, key)
        if word in ("trace", "fast"):
            value = (rest[0].lower() != "off") if rest else not getattr(st, word)
            setattr(st, word, value)
            await self.pool.execute(f"UPDATE as15_debug SET {word} = $3 WHERE tg_id = $1 AND account_id = $2",
                                    tg, acc, value)
            return await self.say(tg, acc, f"{MARK} {word}: {'вкл' if value else 'выкл'}", key=key)
        if word == "as":
            return await self.as_player(tg, acc, st, rest, key)
        if word == "stage" and rest:
            return await self.stage(tg, acc, rest[0], key)
        if word == "set" and len(rest) >= 2:
            return await self.set(tg, acc, rest[0].lower(), rest[1], key)
        await self.say(tg, acc, HELP, key=key)

    async def _active(self, tg: int, acc: int) -> Any:
        return await self.pool.fetchrow("SELECT * FROM as15_appeals WHERE tg_id = $1 AND account_id = $2 AND debug "
                                        "AND status <> 'closed'", tg, acc)

    async def on(self, tg: int, acc: int, key: str) -> None:
        was = self.state(tg, acc) is not None
        if not was:
            await self.pool.execute("INSERT INTO as15_debug (tg_id, account_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                                    tg, acc)
            self.states[(tg, acc)] = State()
            live = await self.pool.fetchval("SELECT id FROM as15_appeals WHERE id = (" + AS_api.IS_OPEN + ") "
                                            "AND NOT debug", tg, acc)
            if live is not None:  # one active appeal per player and account: the live one gives way
                await self.mod.engine.close(int(live), "debug")
            self.mod.svc.notify(logcard.card("AS1.5", f"{MARK} debug включён", logcard.NOTICE)
                                .row("тестер", logcard.User(tg), " · аккаунт ", logcard.User(acc)),
                                dedup_key=f"as15:debug:on:{tg}:{acc}:{key}")
        st = self.states[(tg, acc)]
        groups = len(self._debug_chats()) // 2
        await self.say(tg, acc, f"{MARK} Отладка AS 1.5 {'уже ' if was else ''}включена в этом диалоге.\n"
                       f"Заявки — из групп asdebug: {groups}"
                       + (f"; и игрока {st.as_mel or st.as_tg}" if st.as_tg else "")
                       + f"\ntrace {'вкл' if st.trace else 'выкл'} · fast {'вкл' if st.fast else 'выкл'}\n\n" + HELP,
                       key=key)

    async def off(self, tg: int, acc: int, key: str) -> None:
        ids = [int(r["id"]) for r in await self.pool.fetch(
            "SELECT id FROM as15_appeals WHERE tg_id = $1 AND account_id = $2 AND debug", tg, acc)]
        await self._delete(ids)
        await self.pool.execute("DELETE FROM as15_debug WHERE tg_id = $1 AND account_id = $2", tg, acc)
        self.states.pop((tg, acc), None)
        self.mod.svc.notify(logcard.card("AS1.5", f"{MARK} debug выключен", logcard.INFO)
                            .row("тестер", logcard.User(tg), " · аккаунт ", logcard.User(acc))
                            .row("удалено обращений", str(len(ids))), dedup_key=f"as15:debug:off:{tg}:{acc}:{key}")
        await self.say(tg, acc, f"{MARK} Отладка выключена, удалено обращений: {len(ids)}.", key=key)

    async def restart(self, tg: int, acc: int) -> int | None:
        row = await self._active(tg, acc) or await self.pool.fetchrow(
            "SELECT * FROM as15_appeals WHERE tg_id = $1 AND account_id = $2 AND debug ORDER BY id DESC LIMIT 1",
            tg, acc)
        if row is None:
            return None
        await self._delete([int(row["id"])])
        return int(row["id"])

    async def _delete(self, ids: list[int]) -> None:
        if not ids:
            return
        async with self.pool.acquire() as conn, conn.transaction():
            for table in ("as15_journal", "as15_messages"):
                await conn.execute(f"DELETE FROM {table} WHERE appeal_id = ANY($1::bigint[])", ids)
            await conn.execute("DELETE FROM as15_appeals WHERE id = ANY($1::bigint[]) AND debug", ids)
        for i in ids:
            self.tickets.pop(i, None)
            self._lines.pop(i, None)
            self._who.pop(i, None)
            self._dirty.discard(i)

    async def as_player(self, tg: int, acc: int, st: State, rest: list[str], key: str) -> None:
        if not rest or rest[0].lower() == "off":
            st.as_tg = st.as_mel = None
            text = f"{MARK} as: выкл — заявки только из групп asdebug"
        else:
            value = re.sub(r"\D", "", rest[0])
            tg_of = await self.pool.fetchval("SELECT tg_id FROM players_v_links WHERE mel_id = $1 AND state = 'active' "
                                             "ORDER BY tg_id LIMIT 1", value) if value else None
            if tg_of is None and value and await self.pool.fetchval(
                    "SELECT 1 FROM orders_v_deposits WHERE tg_id = $1 LIMIT 1", int(value)):
                tg_of = int(value)
            if tg_of is None:
                return await self.say(tg, acc, f"{MARK} as: не нашёл игрока {rest[0]} (TGID или MelID)", key=key)
            st.as_tg, st.as_mel = int(tg_of), rest[0]
            text = f"{MARK} as: заявки групп asdebug и игрока {rest[0]} (TGID {tg_of})"
        await self.pool.execute("UPDATE as15_debug SET as_tg = $3, as_mel = $4 WHERE tg_id = $1 AND account_id = $2",
                                tg, acc, st.as_tg, st.as_mel)
        await self.say(tg, acc, text, key=key)

    async def stage(self, tg: int, acc: int, code: str, key: str) -> None:
        d = self.mod.directory
        found = next((c for c in d.stages if c.lower() == code.lower()), None)
        if found is None:
            return await self.say(tg, acc, f"{MARK} нет стадии {code}. Список: /asd15 manifest", key=key)
        engine = self.mod.engine
        row = await self._active(tg, acc)
        appeal_id = int(row["id"]) if row is not None else await engine.open(tg, acc, debug=True)
        await self.pool.execute("UPDATE as15_appeals SET status = 'open' WHERE id = $1", appeal_id)
        await self.say(tg, acc, f"{MARK} #{appeal_id}: стадия {found}", key=key)
        result = await engine.enter(appeal_id, found, note="/asd15 stage")
        if result is not None:
            await engine.result(appeal_id, result)

    async def set(self, tg: int, acc: int, what: str, code: str, key: str) -> None:
        d = self.mod.directory
        table = d.categories if what.startswith("cat") else d.case_types if what in ("type", "case_type") else None
        if table is None:
            return await self.say(tg, acc, f"{MARK} /asd15 set category <КОД> | set type <КОД>", key=key)
        found = next((c for c in table if c.lower() == code.lower()), None)
        row = await self._active(tg, acc)
        if found is None or row is None:
            return await self.say(tg, acc, f"{MARK} " + ("нет активного обращения" if row is None else
                                  f"нет кода {code}. Список: /asd15 manifest"), key=key)
        field = "category" if table is d.categories else "case_type"
        await self.pool.execute(f"UPDATE as15_appeals SET {field} = $2 WHERE id = $1", row["id"], found)
        await self.mod.engine.journal(int(row["id"]), field, row[field], found, "/asd15 set")
        await self.say(tg, acc, f"{MARK} #{row['id']}: {field} = {found}", key=key)

    # ---- cards ------------------------------------------------------------------------------------------------------
    async def info(self, tg: int, acc: int, key: str) -> None:
        row = await self._active(tg, acc) or await self.pool.fetchrow(
            "SELECT * FROM as15_appeals WHERE tg_id = $1 AND account_id = $2 AND debug ORDER BY id DESC LIMIT 1",
            tg, acc)
        if row is None:
            return await self.say(tg, acc, f"{MARK} обращения нет: напишите сообщение, оно откроет новое", key=key)
        d = self.mod.directory
        st = self.state(tg, acc) or State()
        now = datetime.now(UTC)
        stage = d.stages.get(row["stage"])
        c = logcard.card("AS1.5", f"{MARK} Обращение #{row['id']} — debug")
        c.row("статус", logcard.Code(row["status"]), f" ({row['close_reason']})" if row["close_reason"] else "")
        c.row("категория", logcard.Code(row["category"]), f" — {d.categories.get(row['category'], '')}")
        types = [r["after"] for r in await self.pool.fetch(
            "SELECT after FROM as15_journal WHERE appeal_id = $1 AND field = 'case_type' ORDER BY id", row["id"])]
        c.row("тип кейса", logcard.Code(row["case_type"]), f" — {d.case_types.get(row['case_type'], ('', '', ''))[2]}")
        c.row("цепочка типов", " → ".join(["N/A", *types]))
        if stage is not None:
            c.row("стадия", logcard.Code(stage.code), f" — {stage.title}")
            c.row("этап", f"{stage.step} {d.steps.get(stage.step, '')}")
            c.row("действие", logcard.Code(stage.action), f" · ждёт {stage.expect or '—'}"
                  f" · таймер {_s(stage.wait_s)} · таймаут {_s(stage.timeout_s)}")
            moves = [f"{res} → " + (t.next_stage or f"закрыть ({t.close})")
                     + (f" +кат {t.set_category}" if t.set_category else "")
                     + (f" +тип {t.set_case_type}" if t.set_case_type else "")
                     for (s, res), t in d.transitions.items() if s == stage.code]
            c.row("переходы", "; ".join(moves) or "—")
        timers = [f"{name} через {int((at - now).total_seconds())} с" for name, at in
                  (("ответ", row["reply_at"]), ("таймер", row["timer_at"]), ("таймаут", row["timeout_at"])) if at]
        c.row("ждём", ", ".join(timers) or "—")
        fields = row["fields"] if isinstance(row["fields"], dict) else json.loads(row["fields"] or "{}")
        c.row("поля", logcard.Code(json.dumps(fields, ensure_ascii=False)) if fields else "—")
        c.row("режим", f"trace {'вкл' if st.trace else 'выкл'} · fast {'вкл' if st.fast else 'выкл'}"
              + (f" · as {st.as_mel}" if st.as_tg else ""))
        c.row("открыто", _msk(row["opened_at"]), f" · стадия с {_msk(row['stage_at'])}")
        jr = await self.pool.fetch("SELECT at, field, before, after, note FROM as15_journal WHERE appeal_id = $1 "
                                   "ORDER BY id DESC LIMIT 12", row["id"])
        for r in reversed(jr):
            c.row(_msk(r["at"]), f"{r['field']}: {r['before'] or '—'} → {r['after']}"
                  + (f" ({r['note']})" if r["note"] else ""))
        msgs = await self.pool.fetch("SELECT msg_date, text, media_type, file_name FROM as15_messages "
                                     "WHERE appeal_id = $1 ORDER BY msg_date DESC, msg_id DESC LIMIT 8", row["id"])
        for m in reversed(msgs):
            body = (m["text"] or "")[:80] or f"[{m['media_type']}] {m['file_name'] or ''}".strip()
            c.row(f"💬 {_msk(m['msg_date'])}", body)
        await self.send_card(tg, acc, c, key)

    async def ticket(self, appeal_id: int, *, refresh: bool = False) -> dict[str, str] | None:
        """The ticket of a debug appeal: a card kept in memory, refreshed with every change of the appeal."""
        if not refresh:
            return self.tickets.get(appeal_id)
        row = await self.pool.fetchrow("SELECT * FROM as15_appeals WHERE id = $1 AND debug", appeal_id)
        if row is None or row["category"] == "N/A":
            return self.tickets.get(appeal_id)
        d = self.mod.directory
        klass = await self.pool.fetchval("SELECT class FROM as15_case_types WHERE code = $1", row["case_type"])
        stage = d.stages.get(row["stage"])
        fields = row["fields"] if isinstance(row["fields"], dict) else json.loads(row["fields"] or "{}")
        t: dict[str, str] = {
            "Тикет": f"DBG-{appeal_id} (в памяти, не в БД)",
            "Обращение": f"#{appeal_id}, открыто {_msk(row['opened_at'])}",
            "Категория": f"{d.categories.get(row['category'], row['category'])} ({row['category']})",
            "Класс": {"consultation": "консультация", "problem": "проблематика"}.get(klass or "", "—"),
            "Тип кейса": f"{row['case_type']} — {d.case_types.get(row['case_type'], ('', '', ''))[2]}",
            "Этап": f"{stage.step} {d.steps.get(stage.step, '')}" if stage else "—",
            "Стадия": row["stage"],
            "Статус": row["status"] + (f" ({row['close_reason']})" if row["close_reason"] else ""),
            "Игрок (тестер)": str(row["tg_id"]),
            "Аккаунт": str(row["account_id"]),
        }
        st = self.state(int(row["tg_id"]), int(row["account_id"]))
        if st is not None and st.as_tg:
            t["Как игрок"] = f"{st.as_mel} (TGID {st.as_tg})"
        dep_id = fields.get("deposit_id")
        dep = await self.deposit_by_id(row, int(dep_id)) if dep_id else None
        if dep is not None:
            t["Заявка"] = f"{dep.deposit_id} · {dep.kassa or '—'} · найдена: {fields.get('found_by', '—')}"
            t["Сумма"] = str(dep.amount) if dep.amount is not None else "—"
            t["Статус заявки"] = dep.status
            if dep.receipt_at is not None:
                minutes = int((datetime.now(UTC) - dep.receipt_at).total_seconds() // 60)
                t["Чек"] = f"{_msk(dep.receipt_at)} ({minutes} мин назад)" + (
                    f", файл {dep.receipt_file}" if dep.receipt_file else "")
                t["Регламент"] = f"зачисление до {_msk(dep.receipt_at + timedelta(minutes=30))} МСК"
        elif dep_id:
            t["Заявка"] = f"{dep_id} (не найдена сейчас)"
        n = await self.pool.fetchval("SELECT count(*) FROM as15_messages WHERE appeal_id = $1", appeal_id)
        t["Сообщений игрока"] = str(n)
        t["Обновлён"] = _msk(datetime.now(UTC))
        self.tickets[appeal_id] = t
        return t

    async def ticket_command(self, tg: int, acc: int, key: str) -> None:
        row = await self._active(tg, acc) or await self.pool.fetchrow(
            "SELECT * FROM as15_appeals WHERE tg_id = $1 AND account_id = $2 AND debug ORDER BY id DESC LIMIT 1",
            tg, acc)
        t = await self.ticket(int(row["id"]), refresh=True) if row is not None else None
        if t is None:
            return await self.say(tg, acc, f"{MARK} тикета нет: он появляется, когда определена категория", key=key)
        c = logcard.card("AS1.5", f"{MARK} Тикет {t['Тикет'].split()[0]}")
        for label, value in t.items():
            if label != "Тикет":
                c.row(label, value)
        await self.send_card(tg, acc, c, key)

    async def manifest(self) -> str:
        """Every directory of the manifest, as it is in PostgreSQL now."""
        p = self.pool
        out = [f"{MARK} Манифест AS 1.5 (PostgreSQL)", "", "КАТЕГОРИИ"]
        out += [f"  {r['code']} — {r['title']}" for r in await p.fetch("SELECT * FROM as15_categories ORDER BY code")]
        out += ["", "ТИПЫ КЕЙСОВ (код — название · категория · ступень · класс)"]
        out += [f"  {r['code']} — {r['title']} · {r['category']} · {r['level']} · {r['class'] or '—'}"
                for r in await p.fetch("SELECT * FROM as15_case_types ORDER BY category, level, code")]
        out += ["", "ЭТАПЫ"]
        out += [f"  {r['step']} {r['title']}" for r in await p.fetch("SELECT * FROM as15_steps ORDER BY step")]
        out += ["", "СТАДИИ (код · этап · тип · действие · ждёт · таймер · таймаут)"]
        for r in await p.fetch("SELECT * FROM as15_stages ORDER BY step, code"):
            out.append(f"  {r['code']} · {r['step']} · {r['case_type'] or 'общая'} · {r['action']} · "
                       f"{r['expect'] or '—'} · {_s(r['wait_s'])} · {_s(r['timeout_s'])} — {r['title']}")
        out += ["", "ПЕРЕХОДЫ (стадия: результат → куда, что ставит)"]
        for r in await p.fetch("SELECT * FROM as15_transitions ORDER BY stage, result = '*', result"):
            out.append(f"  {r['stage']}: {r['result']} → {r['next_stage'] or 'закрыть (' + r['close'] + ')'}"
                       + (f" +кат {r['set_category']}" if r["set_category"] else "")
                       + (f" +тип {r['set_case_type']}" if r["set_case_type"] else ""))
        out += ["", "ТРИГГЕРЫ КАТЕГОРИЙ"]
        for r in await p.fetch("SELECT * FROM as15_triggers ORDER BY category, id"):
            out.append(f"  {r['category']} · {r['name']}: " + (f"медиа {r['media']}" if r["media"] else r["pattern"])
                       + (f" (кроме {r['unless']})" if r["unless"] else ""))
        out += ["", "ОТВЕТЫ"]
        answers: dict[str, list[str]] = {}
        for r in await p.fetch("SELECT kind, text FROM as15_answers ORDER BY kind, text"):
            answers.setdefault(r["kind"], []).append(r["text"])
        out += [f"  {kind}: {', '.join(texts)}" for kind, texts in answers.items()]
        out += ["", "СЛОВАРЬ (значение: слова)"]
        words: dict[str, list[str]] = {}
        for r in await p.fetch("SELECT norm, word FROM as15_words ORDER BY norm, word"):
            words.setdefault(r["norm"], []).append(r["word"])
        out += [f"  {norm}: {', '.join(ws)}" for norm, ws in words.items()]
        out += ["", "ПУЛЫ ФРАЗ"]
        pools: dict[str, list[str]] = {}
        for r in await p.fetch("SELECT pool, text FROM as15_phrases ORDER BY pool, text"):
            pools.setdefault(r["pool"], []).append(r["text"])
        out += [f"  {pool}: " + " | ".join(texts) for pool, texts in pools.items()]
        from autocash.modules.autosup_1_5.AS_engine import ACTIONS

        out += ["", "ДЕЙСТВИЯ: " + ", ".join(sorted(ACTIONS))]
        return "\n".join(out)


def _dec(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _s(seconds: float | None) -> str:
    if not seconds:
        return "—"
    if seconds >= 3600:
        return f"{seconds / 3600:g} ч"
    return f"{seconds / 60:g} мин" if seconds >= 60 else f"{seconds:g} с"


def _msk(at: datetime | None) -> str:
    return at.astimezone(MSK).strftime("%d.%m %H:%M:%S") if at else "—"


def _chunks(text: str) -> list[str]:
    out: list[str] = []
    cur = ""
    for line in text.split("\n"):
        while len(line) > CHUNK:
            out.append(cur) if cur else None
            cur = ""
            out.append(line[:CHUNK])
            line = line[CHUNK:]
        if len(cur) + len(line) + 1 > CHUNK:
            out.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out
