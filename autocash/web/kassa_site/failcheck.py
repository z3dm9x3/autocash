"""kassa_site: the tab Support -> Failcheck (D-WEB-16) - the failchecks of Cashcard: the list, a card, the numbers.

Everything of Cashcard goes through its contract (`CK_contract.fail`): the reads and the one change, `act`, in a READ
WRITE transaction. Autocash shows a change under the card in Telegram by itself.

The ticket: the address of a new issue of YouTrack with the text of a «Retention» request, as the tab «Создать тикет»
makes it (l0.js), but the amount - by the rule of a failcheck (customer 2026-12-25). The site only makes the address:
the issue is made by the person in YouTrack. A test card gets a page of the site instead - never that address.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from autocash.modules.cashcard import CK_contract as CK
from autocash.web.kassa_site.data import MSK

F = CK.fail
YOUTRACK = "https://youtrack.office.lan/newIssue"
PROJECT = "M1M"
COMMANDS = {
    F.FREEBET: (
        "добавить Доска Support Mobcash",
        "Проект Mobcash Support Mobcash",
        "Направление обработки Retention",
        "Вид задачи по Retention Фрибеты",
        "Статус задачи Новый запрос",
    ),
    F.FREESPIN: (
        "relates to RGC-674",
        "отображается для Mobcash (1X/MB) Team",
        "добавить Доска Support Mobcash",
        "Проект Mobcash Support Mobcash",
        "Направление обработки Retention",
        "Вид задачи по Retention Фриспины",
        "Статус задачи Новый запрос",
    ),
}
TITLES = {F.FREEBET: "Начисление фрибетов для: MobCash", F.FREESPIN: "Запрос для:  Mobcash"}
SPINS = 10  # a failcheck always gives 10 (the table is for the referrals)
STEP, DOWN_BELOW = 50, 20  # a freebet: a rest below 20 goes down to 50s, from 20 - up
SMALL = 1000  # «меньше 1000»: up to and with it, as on the board in Telegram
TOP = 10
DAY = timedelta(days=1)


class FailcheckError(ValueError):
    """The text is for the page; `status` - of the answer."""

    def __init__(self, text: str, status: int = 400) -> None:
        super().__init__(text)
        self.status = status


def freebet(amount: Any) -> int:
    """2003 -> 2000, 2020 -> 2050; never less than 50."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"))
    base = int(value // STEP) * STEP
    return max(base if value - base < DOWN_BELOW else base + STEP, STEP)


def reward(kind: str, amount: Any) -> int:
    return freebet(amount) if kind == F.FREEBET else int(Decimal(str(amount)).quantize(Decimal("0.01")))


def ticket(row: dict[str, Any], today: date) -> tuple[str, str]:
    """The title and the text of the ticket."""
    who, reason = str(row["mel_id"]), str(row["reason"]).strip()
    amount = str(reward(row["kind"], row["amount"]))
    if row["kind"] == F.FREEBET:
        lines = ["РФ", amount, "RUB", "1", "без депа",
                 "купон состоящий из трех событий, каждое из которых с коэффициентом не менее 1,4", "неделя",
                 who, reason]
    else:
        lines = [who, "РФ", "RUB", amount, f"{SPINS} с вейджером 15", "Sweeet Bonanza 1000",
                 f"с даты создания в течение 7 дней в формате с {today:%d.%m} до {today + 7 * DAY:%d.%m}",
                 reason, reason]
    return TITLES[row["kind"]], "\n".join(lines)


def missing(row: dict[str, Any]) -> str:
    """Why there is no ticket yet; empty - there may be one."""
    if row["state"] != F.CHOSEN:
        return "Ссылка доступна, когда выбран фрибет или фриспин"
    lacks = [name for name, value in (("причину", row["reason"]), ("MelID", row["mel_id"]), ("сумму", row["amount"]))
             if value is None or not str(value).strip()]
    return f"Укажите {', '.join(lacks)}: ответом на карточку в Telegram" if lacks else ""


def ticket_url(row: dict[str, Any], today: date) -> str | None:
    if missing(row):
        return None
    if row["test"]:
        return f"/api/failcheck/{row['id']}/stub"
    title, text = ticket(row, today)
    return f"{YOUTRACK}?" + urlencode([("project", PROJECT), ("summary", title), ("description", text),
                                       *(("c", c) for c in COMMANDS[row["kind"]])])


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(MSK).strftime("%d.%m.%Y %H:%M") if value is not None else None


def moment(day: date) -> datetime:
    return datetime.combine(day, day_time(0), MSK)


def _sum(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"n": len(rows), "sum": round(float(sum((r["amount"] or Decimal(0) for r in rows), Decimal(0))), 2)}


def _median(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    middle = statistics.median(values)
    return {"s": middle, "text": CK.duration(middle), "n": len(values)}


def _seconds(start: datetime | None, end: datetime | None) -> float | None:
    return max((end - start).total_seconds(), 0.0) if start is not None and end is not None else None


def totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Every failcheck, credited, waiting, refused; the times from the card to the choice and to the credit."""
    by = {s: [r for r in rows if r["state"] == s] for s in (F.NEW, F.CHOSEN, F.DONE, F.REFUSED)}
    chosen = [s for r in rows if (s := _seconds(r["created_at"], r["chosen_at"])) is not None]
    final = [s for r in by[F.DONE] if (s := _seconds(r["created_at"], r["final_at"])) is not None]
    return {"all": _sum(rows), "done": _sum(by[F.DONE]), "refused": _sum(by[F.REFUSED]),
            "open": _sum(by[F.NEW] + by[F.CHOSEN]), "new": _sum(by[F.NEW]), "chosen": _sum(by[F.CHOSEN]),
            "to_choice": _median(chosen), "to_final": _median(final)}


def numbers(rows: list[dict[str, Any]], before: list[dict[str, Any]] | None, deposits: dict[str, int],
            start: date, end: date, now: datetime) -> dict[str, Any]:
    """The tab «Статистика»; `before` - the period of the same length before this one, None - there was nothing yet."""
    def kassa(r: dict[str, Any]) -> str:
        return r["kassa"] or "—"

    kassas = []
    for name in {kassa(r) for r in rows}:
        own = [r for r in rows if kassa(r) == name]
        states = Counter(r["state"] for r in own)
        kassas.append({"kassa": name, **_sum(own), "done": states[F.DONE], "refused": states[F.REFUSED],
                       "open": states[F.NEW] + states[F.CHOSEN], "deposits": deposits.get(name, 0)})
    kinds = {}
    for kind in (F.FREEBET, F.FREESPIN):
        own = [r for r in rows if r["kind"] == kind and r["state"] == F.DONE and r["amount"] is not None]
        kinds[kind] = {**_sum(own), "credited": sum(reward(kind, r["amount"]) for r in own)}
    days: dict[date, list[dict[str, Any]]] = {start + i * DAY: [] for i in range((end - start).days + 1)}
    for r in rows:
        days[r["created_at"].astimezone(MSK).date()].append(r)
    waiting = sorted((r for r in rows if r["state"] in (F.NEW, F.CHOSEN)), key=lambda r: r["created_at"])
    players = Counter(r["mel_id"] for r in rows if r["mel_id"])
    reasons = Counter((r["reason"] or "").strip() or "Без причины" for r in rows)
    people: Counter[int] = Counter(r["closed_by"] for r in rows
                                   if r["state"] in (F.DONE, F.REFUSED) and r["closed_by"] is not None)
    return {
        "now": totals(rows), "before": totals(before) if before is not None else None,
        "small": _sum([r for r in rows if r["amount"] is None or r["amount"] <= SMALL]),
        "big": _sum([r for r in rows if r["amount"] is not None and r["amount"] > SMALL]),
        "kinds": kinds, "kassas": sorted(kassas, key=lambda k: (-k["n"], k["kassa"])),
        "days": [{"day": d.isoformat(), **_sum(own), "done": sum(r["state"] == F.DONE for r in own),
                  "refused": sum(r["state"] == F.REFUSED for r in own)} for d, own in days.items()],
        "waiting": [{"id": r["id"], "state": r["state"], "mel_id": r["mel_id"], "amount": float(r["amount"] or 0),
                     "age": CK.duration((now - r["created_at"]).total_seconds())} for r in waiting[:TOP]],
        "players": [{"mel_id": m, **_sum([r for r in rows if r["mel_id"] == m])}
                    for m, n in players.most_common(TOP) if n > 1],
        "reasons": [{"reason": text, "n": n} for text, n in reasons.most_common(TOP)],
        "people": [{"tg_id": who, "n": n} for who, n in people.most_common(TOP)],
    }


class FailcheckData:
    roles = F.ROLES  # who may change a failcheck

    def __init__(self, pool: Any, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.pool = pool
        self.clock = clock

    def today_date(self) -> date:
        return self.clock().astimezone(MSK).date()

    async def first_day(self) -> date:
        """The day of the first failcheck: the list shows all of them until a period is chosen."""
        found = await F.first_at(self.pool)
        return found.astimezone(MSK).date() if found is not None else self.today_date()

    async def _names(self, ids: set[int]) -> dict[int, str]:
        rows = await self.pool.fetch("SELECT tg_id, username FROM rm_v_users WHERE tg_id = ANY($1::bigint[])",
                                     sorted(ids))
        return {int(r["tg_id"]): f"@{str(r['username']).lstrip('@')}" for r in rows if r["username"]}

    async def _on(self) -> bool:
        return bool(await self.pool.fetchval("SELECT is_on FROM switches WHERE name = $1", F.SWITCH))

    def _row(self, r: dict[str, Any]) -> dict[str, Any]:
        return {"id": r["id"], "day": r["created_at"].astimezone(MSK).strftime("%d.%m"), "mel_id": r["mel_id"],
                "amount": float(r["amount"]) if r["amount"] is not None else None, "kassa": r["kassa"],
                "deposits_ok": r["deposits_ok"], "reason": r["reason"], "state": r["state"], "kind": r["kind"],
                "tg": CK.link(int(r["chat_id"]), r["card_msg_id"]), "yt": ticket_url(r, self.today_date()),
                "yt_why": missing(r), "test": r["test"]}

    async def view(self, start: date, end: date) -> dict[str, Any]:
        """The list: what is ready for a ticket (🕊) above, the rest below, the newest first."""
        rows = await F.rows(self.pool, moment(start), moment(end + DAY))
        rows.sort(key=lambda r: r["state"] != F.CHOSEN)
        return {"rows": [self._row(r) for r in rows], "on": await self._on()}

    async def _one(self, card_id: int) -> dict[str, Any]:
        row = await F.one(self.pool, card_id)
        if row is None:
            raise FailcheckError("Сбойчек не найден или удалён", 404)
        return row

    async def card(self, card_id: int) -> dict[str, Any]:
        row = await self._one(card_id)
        steps = await F.history(self.pool, card_id)
        others = await F.others(self.pool, row)
        ids = {int(i) for i in (row["author"], row["chosen_by"], row["final_by"], row["closed_by"],
                                *(s["actor"] for s in steps)) if i}
        ids |= {int(w) for s in steps for w in (s["note"] or "").split() if w.isdecimal() and len(w) < 16}
        names = await self._names(ids)

        def who(tg_id: Any) -> str | None:
            return names.get(int(tg_id), str(tg_id)) if tg_id else None

        def author(note: str | None) -> str | None:  # «by <id>», «seen by <id>» at the end of a note of Cashcard
            last = (note or "").split()[-1:]
            return who(last[0]) if last and last[0].isdecimal() else None

        source = CK.link(int(row["src_chat"]), row["src_msg"]) if row["src_chat"] is not None else None
        body = {
            **self._row(row), "tg_id": row["tg_id"], "tg_name": row["tg_name"], "deposit_id": row["deposit_id"],
            "created": _iso(row["created_at"]), "author": who(row["author"]), "source": source,
            "chosen": _iso(row["chosen_at"]), "chosen_by": who(row["chosen_by"]),
            "final": _iso(row["final_at"]) if row["state"] == F.DONE else None, "final_by": who(row["final_by"]),
            "refused": _iso(row["closed_at"]) if row["state"] == F.REFUSED else None,
            "refused_by": who(row["closed_by"]) if row["state"] == F.REFUSED else None,
            "order": {"status": row["order_status"], "at": _iso(row["order_at"]), "receipt": _iso(row["receipt_at"]),
                      "final": _iso(row["order_final_at"]), "method": row["method"], "reason": row["cancel_reason"]},
            "reward": reward(row["kind"], row["amount"]) if row["kind"] and row["amount"] is not None else None,
            "history": [{"at": _iso(s["at"]), "event": s["event"], "via": s["via"],
                         "who": who(s["actor"]) if s["event"] == "move" else author(s["note"]),
                         "from": s["state_from"], "to": s["state_to"], "kind_from": s["kind_from"],
                         "kind_to": s["kind_to"]} for s in steps],
            "others": [self._row(r) for r in others]}
        return {"card": body, "on": await self._on()}

    async def stub(self, card_id: int) -> str:
        """The page of a test card in place of YouTrack: what would be in the ticket."""
        row = await self._one(card_id)
        if not row["test"] or missing(row):
            raise FailcheckError("Заглушка есть только у тестовой карточки с выбранной наградой", 404)
        title, text = ticket(row, self.today_date())
        return f"ТЕСТ: тикет не создан, YouTrack не открывался.\n\n{title}\n\n{text}\n"

    async def act(self, card_id: int, body: dict[str, Any], who: Any) -> dict[str, Any]:
        if who.role not in F.ROLES:
            raise FailcheckError("Менять сбойчеки могут support, admin и dev", 403)
        action, state, kind = body.get("action"), body.get("state"), body.get("kind")
        if action not in F.ACTIONS or not isinstance(state, str) or not (kind is None or isinstance(kind, str)):
            raise FailcheckError("Неизвестное действие")
        if not await self._on():
            raise FailcheckError(f"Включите «{F.SWITCH_TITLE}» во вкладке «Переключатели»", 409)
        try:
            async with self.pool.acquire() as con, con.transaction():
                await con.execute("SET TRANSACTION READ WRITE")
                await F.act(con, card_id, action, who.tg_id, "site", expect=(state, kind))
        except F.FailStale as exc:
            raise FailcheckError(str(exc), 409) from exc
        except F.FailError as exc:
            raise FailcheckError(str(exc)) from exc
        return {"row": self._row(await self._one(card_id))}

    async def stats(self, start: date, end: date) -> dict[str, Any]:
        since, until = moment(start), moment(end + DAY)
        rows = [r for r in await F.rows(self.pool, since, until) if not r["test"]]
        before = None
        if await self.first_day() < start:
            length = end - start + DAY
            before = [r for r in await F.rows(self.pool, moment(start - length), since) if not r["test"]]
        deposits = {str(r["kassa"]): int(r["n"]) for r in await self.pool.fetch(
            "SELECT k.kassa, count(*) AS n FROM orders_v_deposits d JOIN orders_v_kassas k ON k.chat_id = d.chat_id "
            "WHERE d.created_at >= $1 AND d.created_at < $2 AND k.kassa IS NOT NULL GROUP BY k.kassa", since, until)}
        body = numbers(rows, before, deposits, start, end, self.clock())
        names = await self._names({p["tg_id"] for p in body["people"]})
        for p in body["people"]:
            p["name"] = names.get(p["tg_id"], str(p["tg_id"]))
            p["tg_id"] = str(p["tg_id"])
        return body
