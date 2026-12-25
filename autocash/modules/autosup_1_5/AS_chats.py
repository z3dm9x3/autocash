"""AS 1.5, part «Chat» (D-AS-55): the facts of every dialog «user (TGID) + account of the pool», the flag «duplicate».

It runs in the background beside the engine, over the base only: `messages` is read from the stored cursor, so nothing
is lost by a stop, and the first run moves the dialogs stored before. It writes nothing to the user and decides nothing.
The only calls to Telegram are the comparisons of the history (`_check`), at the priority of the background.

Everything here may be done again with the same result: a chat is computed from its messages, not added up.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from autocash.core.pool import hours
from autocash.core.storage.pg import is_connection_error
from autocash.core.telegram.api import FloodWait, TelegramError
from autocash.modules.players import players_contract as players
from autocash.modules.ticket_system import TS_contract as TS

if TYPE_CHECKING:
    from autocash.modules.autosup_1_5.AS_module import Autosup15Module

log = logging.getLogger(__name__)

SWITCH = "chats"
DUPLICATE, SOURCE = "duplicate", "chat"  # the flag of an appeal and who sets it (D-TS-19)
TICK_S = 1.0
FLAGS_EVERY_S = 5.0
SWEEP_EVERY_S = 300.0  # what changes without a message: the role, the main MelID, a block
ANSWER_WAIT_S = 120.0  # a message of the system whose task is not finished yet is looked at again this long
BATCH = 200  # chats computed by one query
RECENT = timedelta(days=30)  # a chat with a new message is computed from its messages of this term
EPISODE = timedelta(hours=48)  # the messages looked through for the flag «duplicate»
CHECK_PAGES, PAGE = 5, 100  # one comparison: at most this many pages of the history
SLOW_S = 300.0  # the timeout of the queries over the whole base (the first run)
HISTORY = {"unknown": "неизвестно", "whole": "целая", "partial": "удалена частично", "full": "удалена полностью"}

# Who wrote a message of the account. NULL - not an answer: a command, away, a notice of another module.
_WHO = """
CASE WHEN m.sender_id = c.tg_id THEN 'in'
     WHEN m.is_command THEN NULL
     WHEN m.origin = 'human' THEN 'human'
     WHEN t.module IN ('autosup_1_0', 'autosup_1_5') AND t.kind = 'client_reply' THEN 'autosup'
     WHEN t.module IN ('quickkast', 'quickcast2') THEN 'human' END
"""

# The facts of the chats $1 from their messages since $2 (NULL: all).
_FACTS = f"""
WITH m AS (
    SELECT c.id, m.msg_id, m.msg_date, m.sender_id = c.tg_id AS inbound, {_WHO} AS who,
           m.sender_id <> c.tg_id AND m.origin = 'system' AND t.id IS NULL AS unclear
    FROM as15_chats c
    JOIN messages m ON m.scope_id = c.account_id AND m.chat_id = c.tg_id AND m.event = 'new'
                       AND ($2::timestamptz IS NULL OR m.msg_date >= $2)
    LEFT JOIN LATERAL (
        SELECT o.id, o.module, o.kind FROM outbound_tasks o
        WHERE o.chat_id = c.tg_id AND o.chat_id > 0 AND o.delivered_msg_id = m.msg_id AND m.origin = 'system'
              AND coalesce(o.account_id, o.dialog_account_id) = c.account_id ORDER BY o.id DESC LIMIT 1
    ) t ON true
    WHERE c.id = ANY($1::bigint[])
), said AS (
    SELECT id, msg_id, msg_date, who, lag(who) OVER (PARTITION BY id ORDER BY msg_id) AS before,
           row_number() OVER (PARTITION BY id ORDER BY msg_id DESC) AS back
    FROM m WHERE who IS NOT NULL
), runs AS (
    SELECT *, max(msg_date) FILTER (WHERE who = 'in' AND before IS DISTINCT FROM 'in')
              OVER (PARTITION BY id ORDER BY msg_id) AS asked_at
    FROM said
), answer AS (
    SELECT DISTINCT ON (id) id, msg_date AS answered_at, who AS answered_by,
           extract(epoch FROM msg_date - asked_at)::float8 AS answer_s
    FROM runs WHERE who <> 'in' AND before = 'in' ORDER BY id, msg_id DESC
), facts AS (
    SELECT id, min(msg_date) AS first_msg_at, min(msg_date) FILTER (WHERE inbound) AS first_in_at,
           max(msg_date) FILTER (WHERE inbound) AS last_in_at, max(msg_id) FILTER (WHERE inbound) AS last_in_msg_id,
           max(msg_date) FILTER (WHERE NOT inbound) AS last_out_at,
           max(msg_date) FILTER (WHERE unclear) AS unclear_at
    FROM m GROUP BY id
)
UPDATE as15_chats c SET
    first_msg_at = least(c.first_msg_at, f.first_msg_at), first_in_at = least(c.first_in_at, f.first_in_at),
    last_in_at = greatest(c.last_in_at, f.last_in_at), last_in_msg_id = greatest(c.last_in_msg_id, f.last_in_msg_id),
    last_out_at = greatest(c.last_out_at, f.last_out_at),
    waiting_since = (SELECT r.asked_at FROM runs r WHERE r.id = c.id AND r.back = 1 AND r.who = 'in'),
    answered_at = coalesce(a.answered_at, c.answered_at), answered_by = coalesce(a.answered_by, c.answered_by),
    answer_s = coalesce(a.answer_s, c.answer_s), updated_at = now()
FROM facts f LEFT JOIN answer a ON a.id = f.id
WHERE c.id = f.id
RETURNING c.id, c.tg_id, c.account_id, c.last_in_at, f.unclear_at
"""

# The state of the history (D-AS-55). full: nothing written before the last deletion is left. whole: nothing is deleted
# and there is something to compare with - messages older than the present talk ($2 minutes).
_HISTORY = """
UPDATE as15_chats c SET history = h.state, deletion_found_at = h.found_at
FROM (
    SELECT c.id, d.found_at,
           CASE WHEN d.last_at IS NOT NULL THEN
                    CASE WHEN EXISTS (
                        SELECT 1 FROM messages m WHERE m.scope_id = c.account_id AND m.chat_id = c.tg_id
                               AND m.event = 'new' AND m.msg_date < d.last_at
                               AND NOT EXISTS (SELECT 1 FROM as15_chat_deletions x
                                               WHERE x.chat_no = c.id AND x.msg_id = m.msg_id)
                    ) THEN 'partial' ELSE 'full' END
                WHEN c.history = 'whole' OR c.first_msg_at < c.last_in_at - make_interval(mins => $2::int) THEN 'whole'
                ELSE 'unknown' END AS state
    FROM as15_chats c LEFT JOIN LATERAL (
        SELECT max(deleted_at) AS last_at, max(found_at) AS found_at FROM as15_chat_deletions
        WHERE chat_no = c.id AND NOT by_system
    ) d ON true
    WHERE c.id = ANY($1::bigint[])
) h WHERE h.id = c.id AND (c.history, c.deletion_found_at) IS DISTINCT FROM (h.state, h.found_at)
"""

# A task of the Outbox deleted this message: QuickKast and the others clean up after themselves.
_BY_SYSTEM = """EXISTS (SELECT 1 FROM outbound_tasks o WHERE o.action = 'delete' AND o.chat_id > 0
    AND o.chat_id = c.tg_id AND o.target_msg_id = m.msg_id
    AND c.account_id IN (o.account_id, o.dialog_account_id, o.prefer_account_id))"""


class Chats:
    def __init__(self, mod: Autosup15Module) -> None:
        self.mod = mod
        self.started = datetime.now(UTC)
        self._lock = asyncio.Lock()  # one writer of the chats: the ChatIDs go without gaps
        self._task: asyncio.Task[None] | None = None
        self._again: dict[int, float] = {}  # chat -> until when its answer is looked for again
        self._swept: tuple[int, float] | None = None  # the cursor of the last sweep, its time
        self._flags_at = 0.0
        self._check_after = 0.0
        self._error = ""  # the last error: the same one again is not recorded twice
        self._clean = False  # the flags of a switched off part are taken off

    @property
    def pool(self) -> Any:
        return self.mod.svc.db.pool

    # ---- the task ---------------------------------------------------------------------------------------------
    def start(self) -> None:
        self.started = datetime.now(UTC)
        self._task = asyncio.create_task(self._run(), name="as15-chats")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        while True:
            pause = TICK_S
            try:
                await self.tick()
                self._error = ""
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                pause = 10.0
                if not is_connection_error(exc) and repr(exc) != self._error:
                    self._error = repr(exc)
                    log.exception("AS1.5 chats")
                    self.mod.svc.error("as15.chats", exc=exc)
            await asyncio.sleep(pause)

    async def tick(self) -> None:
        if not self.mod.svc.switches.is_on(SWITCH):
            if not self._clean:
                await self._clear_flags()
                self._clean = True
            return
        self._clean = False
        await self.sync()
        now = time.monotonic()
        if now - self._flags_at >= FLAGS_EVERY_S:
            self._flags_at = now
            await self.flags()
        if now >= self._check_after:
            await self.check_next()

    # ---- the base -> the chats ----------------------------------------------------------------------------------
    async def sync(self) -> None:
        """Everything new in the base since the last time."""
        async with self._lock:
            cur = await self.pool.fetchrow("SELECT ingest_id, deletion_id FROM as15_chat_cursor")
            if cur is None:
                await self._first()
                return
            last, last_del = int(cur["ingest_id"]), int(cur["deletion_id"])
            top = int(await self.pool.fetchval("SELECT coalesce(max(ingest_id), 0) FROM messages"))
            sweep = self._swept is None or time.monotonic() - self._swept[1] >= SWEEP_EVERY_S
            # A sweep reads again what came since the one before: a message committed out of its turn is not lost.
            since = min(last, self._swept[0]) if sweep and self._swept is not None else last
            now = time.monotonic()
            touched = {no for no, until in self._again.items() if until > now}
            self._again = {no: until for no, until in self._again.items() if until > now}
            term = datetime.now(UTC) - RECENT
            if top > since:
                rows = await self.pool.fetch(
                    "SELECT chat_id AS tg_id, account_id, min(msg_date) AS at FROM messages "
                    "WHERE ingest_id > $1 AND ingest_id <= $2 AND chat_id > 0 GROUP BY 1, 2", since, top)
                touched |= set((await self._pairs(rows)).values())
                term = min([term, *(r["at"] for r in rows)])  # an old message may come now: a load of the history
            await self._facts(touched, term)
            top_del = int(await self.pool.fetchval("SELECT coalesce(max(id), 0) FROM message_deletions"))
            if top_del > last_del:
                await self._live_deletions(last_del, top_del)
            if top > last or top_del > last_del:
                await self.pool.execute("UPDATE as15_chat_cursor SET ingest_id = $1, deletion_id = $2",
                                        max(top, last), max(top_del, last_del))
            if sweep:
                await self._sweep()
                self._swept = (last, time.monotonic())

    async def _first(self) -> None:
        """The dialogs stored before become chats, once. The cursor is written last: a stop in the middle - again."""
        top = int(await self.pool.fetchval("SELECT coalesce(max(ingest_id), 0) FROM messages"))
        top_del = int(await self.pool.fetchval("SELECT coalesce(max(id), 0) FROM message_deletions"))
        chats = list((await self._pairs(await self.pool.fetch(
            "SELECT chat_id AS tg_id, account_id, min(msg_date) AS at FROM messages "
            "WHERE chat_id > 0 GROUP BY 1, 2", timeout=SLOW_S))).values())
        for i in range(0, len(chats), BATCH):
            await self._facts(chats[i:i + BATCH], None)
            await asyncio.sleep(0)
        await self._live_deletions(0, top_del)
        await self._sweep()
        await self.pool.execute("INSERT INTO as15_chat_cursor (ingest_id, deletion_id) VALUES ($1, $2)", top, top_del)
        self._swept = (top, time.monotonic())
        log.info("AS1.5 chats: %d dialogs of the base are chats now", len(chats))

    async def _pairs(self, rows: Iterable[Any]) -> dict[tuple[int, int], int]:
        """(TGID, account) -> ChatID; the unknown pairs get theirs in the order of their first messages. The notes to
        oneself and the service account of Telegram are not chats."""
        service = set(self.mod.service_users)
        at = {(int(r["tg_id"]), int(r["account_id"])): r["at"] for r in rows
              if r["tg_id"] != r["account_id"] and int(r["tg_id"]) not in service}
        if not at:
            return {}
        async with self.pool.acquire() as conn, conn.transaction():
            known = await conn.fetch(
                "SELECT c.id, c.tg_id, c.account_id FROM as15_chats c "
                "JOIN unnest($1::bigint[], $2::bigint[]) AS p(t, a) "
                "ON c.tg_id = p.t AND c.account_id = p.a", [k[0] for k in at], [k[1] for k in at])
            out = {(int(r["tg_id"]), int(r["account_id"])): int(r["id"]) for r in known}
            new = sorted((k for k in at if k not in out), key=lambda k: (at[k], k))
            if new:
                made = await conn.fetch(
                    "INSERT INTO as15_chats (tg_id, account_id) SELECT t, a FROM unnest($1::bigint[], $2::bigint[]) "
                    "WITH ORDINALITY AS p(t, a, n) ORDER BY n RETURNING id, tg_id, account_id",
                    [k[0] for k in new], [k[1] for k in new])
                out |= {(int(r["tg_id"]), int(r["account_id"])): int(r["id"]) for r in made}
                # The user has the list of his chats in players (D-PLAYERS-7).
                await players.add_chats(conn, [(int(r["id"]), int(r["tg_id"]), int(r["account_id"])) for r in made])
        return out

    async def _facts(self, chats: Iterable[int], since: datetime | None) -> None:
        ids = sorted(chats)
        if not ids:
            return
        rows = await self.pool.fetch(_FACTS, ids, since, timeout=SLOW_S)
        fresh = datetime.now(UTC) - timedelta(seconds=ANSWER_WAIT_S)
        for r in rows:
            if r["unclear_at"] is not None and r["unclear_at"] > fresh:
                self._again.setdefault(int(r["id"]), time.monotonic() + ANSWER_WAIT_S)
            else:
                self._again.pop(int(r["id"]), None)
        users = self.mod.svc.runtime().directory
        hours_of: dict[int, hours.Schedule] = {}
        values = []
        for r in rows:
            acc = int(r["account_id"])
            if acc not in hours_of:
                hours_of[acc] = self.mod.schedule(acc)
            open_ = None if r["last_in_at"] is None else hours_of[acc].is_open(r["last_in_at"])
            values.append((int(r["id"]), users.user_role(int(r["tg_id"])), open_))
        await self.pool.executemany("UPDATE as15_chats SET role = $2, in_work_hours = $3 WHERE id = $1 "
                                    "AND (role, in_work_hours) IS DISTINCT FROM ($2, $3)", values)
        await self._mels(ids)
        await self.pool.execute(_HISTORY, ids, self.mod.cfg().history_gap_min, timeout=SLOW_S)

    async def _mels(self, ids: list[int] | None) -> None:
        """The main MelID of the user, from players."""
        await self.pool.execute(
            "UPDATE as15_chats c SET mel_id = x.mel_id FROM (SELECT c.id, v.mel_id FROM as15_chats c "
            "LEFT JOIN players_v_main_mels v ON v.ident = c.tg_id::text "
            "WHERE $1::bigint[] IS NULL OR c.id = ANY($1)) x "
            "WHERE x.id = c.id AND c.mel_id IS DISTINCT FROM x.mel_id", ids, timeout=SLOW_S)

    async def _sweep(self) -> None:
        """What changes without a message in the chat."""
        users = self.mod.svc.runtime().directory
        changed = [(int(r["id"]), role) for r in await self.pool.fetch("SELECT id, tg_id, role FROM as15_chats")
                   if (role := users.user_role(int(r["tg_id"]))) != r["role"]]
        if changed:
            await self.pool.executemany("UPDATE as15_chats SET role = $2 WHERE id = $1", changed)
        await self._mels(None)
        await self.pool.execute(
            "UPDATE as15_chats c SET blocked_at = b.at FROM ("
            "  SELECT account_id, chat_id, max(at) AS at FROM ("
            "    SELECT account_id, chat_id, at FROM dialog_marks WHERE mark = 'USER_IS_BLOCKED' UNION ALL "
            "    SELECT coalesce(account_id, dialog_account_id), chat_id, finished_at FROM outbound_tasks "
            "    WHERE chat_id > 0 AND reason_code = 'USER_IS_BLOCKED' AND finished_at IS NOT NULL) x "
            "  GROUP BY 1, 2) b "
            "WHERE c.account_id = b.account_id AND c.tg_id = b.chat_id AND c.blocked_at IS DISTINCT FROM b.at",
            timeout=SLOW_S)
        # The express lane writes its task after the deletion: a fresh one may turn out to be of the system.
        ours = await self.pool.fetch(
            "UPDATE as15_chat_deletions m SET by_system = true FROM as15_chats c WHERE c.id = m.chat_no "
            f"AND NOT m.by_system AND m.found_at > now() - interval '1 hour' AND {_BY_SYSTEM} RETURNING m.chat_no")
        if ours:
            await self._history({int(r["chat_no"]) for r in ours})

    async def _history(self, chats: Iterable[int]) -> None:
        ids = sorted(chats)
        if ids:
            await self.pool.execute(_HISTORY, ids, self.mod.cfg().history_gap_min, timeout=SLOW_S)

    # ---- the deletions --------------------------------------------------------------------------------------------
    async def _live_deletions(self, after: int, upto: int) -> None:
        """The deletions Telegram told of. It names no chat for a private dialog: the number of the message does."""
        rows = await self.pool.fetch(
            "INSERT INTO as15_chat_deletions (chat_no, msg_id, msg_date, deleted_at, how, by_system) "
            f"SELECT DISTINCT ON (c.id, m.msg_id) c.id, m.msg_id, m.msg_date, x.deleted_at, 'live', {_BY_SYSTEM} "
            "FROM message_deletions x JOIN messages m ON m.scope_id = x.scope_id AND m.msg_id = x.msg_id "
            "AND m.chat_id > 0 AND m.event = 'new' "
            "JOIN as15_chats c ON c.account_id = m.scope_id AND c.tg_id = m.chat_id "
            "WHERE x.id > $1 AND x.id <= $2 AND x.scope_id > 0 ON CONFLICT DO NOTHING RETURNING chat_no",
            after, upto, timeout=SLOW_S)
        await self._history({int(r["chat_no"]) for r in rows})

    async def check_next(self) -> None:
        """One chat: the user writes again after a start of Autocash - was anything deleted while it did not work?"""
        read = self.mod.svc.read_history
        users = [a for a, kind in self.mod.svc.accounts().items() if kind == "user"]  # a bot reads no history
        if read is None or not users:
            return
        row = await self.pool.fetchrow(
            "SELECT id, tg_id, account_id, last_in_at FROM as15_chats "
            "WHERE last_in_at > $1::timestamptz - interval '1 hour' "
            "AND (checked_at IS NULL OR checked_at < $1) AND account_id = ANY($2::bigint[]) "
            "AND EXISTS (SELECT 1 FROM messages m WHERE m.scope_id = account_id AND m.chat_id = tg_id "
            "            AND m.sender_id = tg_id AND m.event = 'new' AND m.received_at >= $1 AND m.source = 'live') "
            "ORDER BY last_in_at LIMIT 1", self.started, users)
        if row is None:
            return
        try:
            gone = await self._check(read, int(row["id"]), int(row["tg_id"]), int(row["account_id"]))
        except FloodWait as exc:
            self._check_after = time.monotonic() + exc.seconds + 1
            return
        except TelegramError as exc:
            log.info("AS1.5 chats: the history of chat %s is not compared: %s", row["id"], exc)
            gone = []
        async with self._lock:
            if gone:
                await self.pool.execute(
                    "INSERT INTO as15_chat_deletions (chat_no, msg_id, msg_date, deleted_at, how, by_system) "
                    f"SELECT DISTINCT ON (m.msg_id) c.id, m.msg_id, m.msg_date, $3, 'check', {_BY_SYSTEM} "
                    "FROM as15_chats c JOIN messages m ON m.scope_id = c.account_id AND m.chat_id = c.tg_id "
                    "AND m.event = 'new' WHERE c.id = $1 AND m.msg_id = ANY($2::bigint[]) ON CONFLICT DO NOTHING",
                    row["id"], gone, await self._talk_start(int(row["tg_id"]), int(row["account_id"])))
            await self.pool.execute("UPDATE as15_chats SET checked_at = now() WHERE id = $1", row["id"])
            await self._history([int(row["id"])])

    async def _talk_start(self, tg: int, acc: int) -> datetime:
        """The first message received since the start: everything deleted unseen was deleted before it."""
        at: datetime = await self.pool.fetchval(
            "SELECT min(msg_date) FROM messages WHERE scope_id = $1 AND chat_id = $2 AND event = 'new' "
            "AND received_at >= $3 AND source = 'live'", acc, tg, self.started)
        return at

    async def _check(self, read: Any, no: int, tg: int, acc: int) -> list[int]:
        """The numbers of the messages stored before the start that Telegram has no more. The newest ones are compared
        (`CHECK_PAGES` pages); when none of them is left, the older ones are asked for by one more request."""
        ids = [int(r["msg_id"]) for r in await self.pool.fetch(
            "SELECT DISTINCT m.msg_id FROM messages m WHERE m.scope_id = $1 AND m.chat_id = $2 AND m.event = 'new' "
            "AND m.received_at < $3 AND NOT EXISTS (SELECT 1 FROM as15_chat_deletions d WHERE d.chat_no = $4 "
            "AND d.msg_id = m.msg_id) ORDER BY m.msg_id", acc, tg, self.started, no)]
        if not ids:
            return []
        recent = ids[-CHECK_PAGES * PAGE // 2:]
        there: set[int] = set()
        after, covered = recent[0] - 1, recent[0] - 1
        for _ in range(CHECK_PAGES):
            page = await read(acc, tg, after, PAGE)
            if not page:
                covered = recent[-1]
                break
            there |= {int(e.msg_id) for e in page}
            after = covered = max(int(e.msg_id) for e in page)
            if covered >= recent[-1]:
                break
        gone = [i for i in recent if i <= covered and i not in there]
        if len(gone) == len(recent) < len(ids):
            first = await read(acc, tg, 0, 1)
            left = int(first[0].msg_id) if first else ids[-1] + 1
            gone = [i for i in ids if i < left or i >= recent[0]]
        return gone

    # ---- the flag «duplicate» -------------------------------------------------------------------------------------
    async def flags(self) -> None:
        """The player writes into several of his chats within `duplicate_hours`: the open appeals of all of them but the
        first one get the flag. He is silent everywhere for that long - it is taken off."""
        cfg = self.mod.cfg()
        gap, now = timedelta(hours=cfg.duplicate_hours), datetime.now(UTC)
        rows = await self.pool.fetch(
            "SELECT c.id, c.tg_id, c.account_id, c.role, c.last_in_at, n.player_id FROM as15_chats c "
            "JOIN accounts a ON a.account_id = c.account_id AND a.kind = 'user' "  # not the chats of the support bot
            "LEFT JOIN players_v_nodes n ON n.kind = 'tg' AND n.value = c.tg_id::text WHERE c.last_in_at > $1",
            now - EPISODE)
        people: dict[tuple[str, int], list[Any]] = defaultdict(list)
        for r in rows:
            if self.mod.person(int(r["tg_id"]), None):
                key = ("tg", int(r["tg_id"])) if r["player_id"] is None else ("player", int(r["player_id"]))
                people[key].append(r)
        many = [chats for chats in people.values()
                if len(chats) > 1 and max(c["last_in_at"] for c in chats) > now - gap]
        wanted: dict[int, str] = {}
        if many:
            wanted = await self._duplicates(many, gap, now)
        standing = {int(r["appeal_id"]): r["status"] for r in await self.pool.fetch(
            "SELECT f.appeal_id, a.status FROM ts_v_appeal_flags f JOIN ts_v_appeals a ON a.id = f.appeal_id "
            "WHERE f.flag = $1 AND f.source = $2 AND f.cleared_at IS NULL", DUPLICATE, SOURCE)}
        async with self.pool.acquire() as conn:
            for appeal, reason in wanted.items():
                if appeal not in standing:
                    await TS.set_flag(conn, appeal, DUPLICATE, SOURCE, reason)
            for appeal, status in standing.items():
                if appeal not in wanted:
                    why = ("обращение закрыто" if status not in ("open", "operator") else
                           f"игрок не пишет в разные чаты {cfg.duplicate_hours:g} ч")
                    await TS.clear_flag(conn, appeal, DUPLICATE, SOURCE, why)

    async def _duplicates(self, many: list[list[Any]], gap: timedelta, now: datetime) -> dict[int, str]:
        """Open appeal -> the reason of its flag."""
        ids = [int(c["id"]) for chats in many for c in chats]
        said: dict[int, list[datetime]] = defaultdict(list)
        for r in await self.pool.fetch(
                "SELECT c.id, m.msg_date FROM as15_chats c JOIN messages m ON m.scope_id = c.account_id "
                "AND m.chat_id = c.tg_id AND m.sender_id = c.tg_id AND m.event = 'new' AND m.msg_date > $2 "
                "WHERE c.id = ANY($1::bigint[])", ids, now - EPISODE):
            said[int(r["id"])].append(r["msg_date"])
        sent = await self.pool.fetch(
            "SELECT c.id, x.at FROM as15_chat_redirects x JOIN as15_chats c ON c.tg_id = x.tg_id "
            "AND c.account_id = x.account_id WHERE c.id = ANY($1::bigint[]) AND x.at > $2", ids, now - EPISODE)
        out: dict[int, str] = {}
        for chats in many:
            first, began, others = talk({int(c["id"]): said[int(c["id"])] for c in chats}, gap)
            others -= {int(r["id"]) for r in sent if began is not None and r["at"] >= began - gap}
            if first is None or began is None or not others:
                continue
            found = await self.pool.fetch(
                "SELECT v.appeal_id FROM as15_v_chat_appeals v JOIN ts_v_appeals a ON a.id = v.appeal_id "
                "WHERE v.open AND a.origin = 'pool' AND NOT a.debug GROUP BY v.appeal_id "
                "HAVING bool_or(v.chat_no = ANY($1::bigint[])) AND NOT bool_or(v.chat_no = $2)", sorted(others), first)
            for r in found:
                at = began.astimezone(hours.MSK)
                out[int(r["appeal_id"])] = f"первым написал в чат №{first}, {at:%d.%m %H:%M} МСК"
        return out

    async def _clear_flags(self) -> None:
        async with self.pool.acquire() as conn:
            for r in await conn.fetch("SELECT appeal_id FROM ts_v_appeal_flags WHERE flag = $1 AND source = $2 "
                                      "AND cleared_at IS NULL", DUPLICATE, SOURCE):
                await TS.clear_flag(conn, int(r["appeal_id"]), DUPLICATE, SOURCE, "чаты выключены")

    # ---- reads ----------------------------------------------------------------------------------------------------
    async def card(self, tg_id: int, account_id: int) -> dict[str, Any] | None:
        """The chat as it is now, for the processing of an appeal: what the base got a moment ago is in it. None - no
        such chat or the part is off."""
        if not self.mod.svc.switches.is_on(SWITCH):
            return None
        await self.sync()
        return await of(self.pool, tg_id, account_id)

    async def summary(self) -> str:
        """For /chats."""
        rows = await self.pool.fetch("SELECT history, count(*) AS n FROM as15_chats GROUP BY 1")
        by = {r["history"]: int(r["n"]) for r in rows}
        if not by:
            return "Чатов пока нет"
        flags = await self.pool.fetchval("SELECT count(*) FROM ts_v_appeal_flags WHERE flag = $1 AND source = $2 "
                                         "AND cleared_at IS NULL", DUPLICATE, SOURCE)
        return (f"Чатов: {sum(by.values())}\nИстория: "
                + ", ".join(f"{HISTORY[k]} — {by[k]}" for k in HISTORY if k in by) + f"\nФлаг «дубль»: {flags}")


def talk(said: dict[int, list[datetime]], gap: timedelta) -> tuple[int | None, datetime | None, set[int]]:
    """The present talk of a player: his messages (chat -> times) back from the last one while the pauses are shorter
    than `gap`. Returns the chat he wrote into first, when, and the other chats of the talk."""
    line = sorted((at, no) for no, times in said.items() for at in times)
    if not line:
        return None, None, set()
    start = len(line) - 1
    while start > 0 and line[start][0] - line[start - 1][0] < gap:
        start -= 1
    began, first = line[start]
    return first, began, {no for _, no in line[start:]} - {first}


# ---- the contract (AS_contract) ------------------------------------------------------------------------------------
async def of(db: Any, tg_id: int, account_id: int) -> dict[str, Any] | None:
    """The row of as15_v_chats of the pair."""
    row = await db.fetchrow("SELECT * FROM as15_v_chats WHERE tg_id = $1 AND account_id = $2", tg_id, account_id)
    return None if row is None else dict(row)


async def find(db: Any, *, tg_id: int | None = None, mel_id: str | None = None, account_id: int | None = None,
               since: datetime | None = None, until: datetime | None = None) -> list[dict[str, Any]]:
    """Chats by the TGID, any MelID of the user, the account and the term the user wrote in; the newest first."""
    rows = await db.fetch(
        "SELECT v.* FROM as15_v_chats v WHERE ($1::bigint IS NULL OR v.tg_id = $1) "
        "AND ($2::text IS NULL OR v.tg_id IN "
        "     (SELECT tg_id FROM players_v_links WHERE mel_id = $2 AND state = 'active')) "
        "AND ($3::bigint IS NULL OR v.account_id = $3) "
        "AND ($4::timestamptz IS NULL OR v.last_in_at >= $4) AND ($5::timestamptz IS NULL OR v.first_in_at <= $5) "
        "ORDER BY v.last_in_at DESC NULLS LAST, v.chat_no", tg_id, mel_id, account_id, since, until)
    return [dict(r) for r in rows]


async def set_pinned(conn: Any, chat_no: int, mel_id: str | None, msg_id: int | None = None) -> None:
    """The processing pinned a MelID in the chat (None - unpinned it)."""
    await conn.execute("UPDATE as15_chats SET pinned_mel_id = $2, pinned_msg_id = $3, "
                       "pinned_at = CASE WHEN $2::text IS NULL THEN NULL ELSE now() END WHERE id = $1",
                       chat_no, mel_id, msg_id)


async def add_redirect(conn: Any, tg_id: int, account_id: int) -> None:
    """Autosup sends the user to this account itself: his chat there is not a duplicate in this talk."""
    await conn.execute("INSERT INTO as15_chat_redirects (tg_id, account_id) VALUES ($1, $2)", tg_id, account_id)
