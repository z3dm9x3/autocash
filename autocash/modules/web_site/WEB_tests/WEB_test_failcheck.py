"""The tab Support -> Failcheck (failcheck.py, D-WEB-16) on a real PostgreSQL: who sees and changes it, the ticket by
the rule of a failcheck, a test card without an address of YouTrack, the numbers; through read-only connections."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import asyncpg
import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocash.modules.cashcard import CK_contract as CK
from autocash.modules.cashcard.CK_tests.CK_test_buttons import fail_app
from autocash.modules.cashcard.CK_tests.CK_test_cashcard import DEV, FAILCHECK, MANAGER, SUPPORT
from autocash.modules.web_site import WEB_access as access
from autocash.web.kassa_site import failcheck, server
from tests.conftest import AppFactory
from tests.fake_telegram.server import FakeTelegram

F = CK.fail
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)  # Saturday, 12:00 MSK
PEOPLE = {"dev": access.Person(DEV, "dmitry", "dev", access.ALL),
          "support": access.Person(SUPPORT, "alex", "support", frozenset({"support"})),
          "manager": access.Person(MANAGER, "ivan", "manager", frozenset({"support"})),
          "other": access.Person(MANAGER, "oleg", "support", frozenset({"content"}))}


class Logins:
    def on(self) -> bool:
        return True

    async def person(self, token: str | None) -> access.Person | None:
        return PEOPLE.get(token or "")


def row(**kw: Any) -> dict[str, Any]:
    return {"id": 7, "mel_id": "1881400100", "amount": Decimal("2003.00"), "reason": "Чек & не тот\nбанк", "kassa": "A",
            "state": F.CHOSEN, "kind": F.FREEBET, "test": False, "created_at": NOW, "chosen_at": None, "final_at": None,
            "closed_by": None, **kw}


@pytest.mark.parametrize(("amount", "given"), [
    ("2003", 2000), ("2019.99", 2000), ("2020", 2050), ("2049", 2050), ("2050", 2050), ("509.88", 500), ("10", 50)])
def test_a_freebet_goes_to_fifties(amount: str, given: int) -> None:
    assert failcheck.freebet(Decimal(amount)) == given


def test_the_ticket() -> None:
    def parts(r: dict[str, Any]) -> tuple[str, dict[str, str], list[str]]:
        url = urlsplit(failcheck.ticket_url(r, date(2026, 12, 26)) or "")
        pairs = parse_qsl(url.query)
        return f"{url.scheme}://{url.netloc}{url.path}", dict(pairs), [v for k, v in pairs if k == "c"]

    where, query, commands = parts(row())
    assert where == failcheck.YOUTRACK and query["project"] == "M1M" and commands == list(failcheck.COMMANDS[F.FREEBET])
    lines = query["description"].split("\n")
    assert lines[1] == "2000" and lines[7:] == ["1881400100", "Чек & не тот", "банк"]
    _, query, commands = parts(row(kind=F.FREESPIN))
    lines = query["description"].split("\n")
    assert lines[3:5] == ["2003", "10 с вейджером 15"] and "с 26.12 до 02.01" in lines[6]
    assert "Вид задачи по Retention Фриспины" in commands


@pytest.mark.parametrize("lack", [{"state": F.NEW, "kind": None}, {"state": F.DONE}, {"state": F.REFUSED},
                                  {"reason": None}, {"reason": " "}, {"mel_id": None}, {"amount": None}])
def test_no_ticket_yet(lack: dict[str, Any]) -> None:
    assert failcheck.ticket_url(row(**lack), date(2026, 12, 26)) is None and failcheck.missing(row(**lack))
    assert failcheck.ticket_url(row(test=True, **lack), date(2026, 12, 26)) is None


def test_a_test_card_never_has_an_address_of_youtrack() -> None:
    for kind in (F.FREEBET, F.FREESPIN):
        assert failcheck.ticket_url(row(test=True, kind=kind), date(2026, 12, 26)) == "/api/failcheck/7/stub"


def test_the_numbers() -> None:
    hour = timedelta(hours=1)
    rows = [row(id=1, state=F.DONE, chosen_at=NOW + hour, final_at=NOW + 3 * hour, closed_by=5),
            row(id=2, state=F.DONE, kind=F.FREESPIN, amount=Decimal(1000), chosen_at=NOW + 2 * hour,
                final_at=NOW + 5 * hour, closed_by=5, created_at=NOW - 24 * hour, mel_id="2"),
            row(id=3, state=F.REFUSED, kind=None, kassa=None, closed_by=6),
            row(id=4, state=F.NEW, kind=None, reason=None, created_at=NOW - 2 * hour)]
    n = failcheck.numbers(rows, None, {"A": 100}, date(2026, 12, 24), date(2026, 12, 26), NOW)
    now = n["now"]
    assert [now[k]["n"] for k in ("all", "done", "open", "refused", "new", "chosen")] == [4, 2, 1, 1, 1, 0]
    assert now["all"]["sum"] == 7009 and n["before"] is None
    assert (n["small"]["n"], n["big"]["n"]) == (1, 3)  # exactly 1000 is not above 1000
    assert n["kinds"][F.FREEBET] == {"n": 1, "sum": 2003.0, "credited": 2000}
    assert [(k["kassa"], k["n"], k["deposits"]) for k in n["kassas"]] == [("A", 3, 100), ("—", 1, 0)]
    assert [(d["day"], d["n"]) for d in n["days"]] == [("2026-12-24", 0), ("2026-12-25", 1), ("2026-12-26", 3)]
    assert [w["id"] for w in n["waiting"]] == [4]
    assert [(p["mel_id"], p["n"]) for p in n["players"]] == [("1881400100", 3)]
    assert [(p["tg_id"], p["n"]) for p in n["people"]] == [(5, 2), (6, 1)]
    assert now["to_final"]["n"] == 2 and now["to_choice"]["s"] == (1 + 26) / 2 * 3600


async def test_the_tab(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], pg_dsn: str) -> None:
    app = await fail_app(app_factory, fake, config, on=False)
    db = app.db.pool

    async def add(src: int, amount: int, ago: timedelta, reason: str | None = "Не тот чек", test: bool = False) -> int:
        return int(await db.fetchval(
            "INSERT INTO ck_cards (chat_id, role, src_msg_id, author, mel_id, tg_id, tg_name, deposits_ok, kassa, "
            "amount, reason, created_at, card_msg_id, test, queued_at) VALUES ($1, 'failcheck', $2, $3, "
            "'1881400100', 77, 'p', 4, 'MONGI', $4, $5, $6, $2, $7, now()) RETURNING id",
            FAILCHECK, src, SUPPORT, amount, reason, NOW - ago, test))

    old, new = await add(9001, 2003, timedelta(days=2)), await add(9002, 700, timedelta(hours=1), None)
    test = await add(9003, 2020, timedelta(hours=2), test=True)
    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=2, init=server.read_only)
    guard: Any = SimpleNamespace(forget=lambda: None)
    site = server.make_app(guard, None, login_data=Logins(), failcheck_data=failcheck.FailcheckData(pool, lambda: NOW))
    try:
        async with TestClient(TestServer(site)) as c:
            async def ask(who: str, path: str = "", body: Any = None) -> tuple[int, Any]:
                headers = {"Cookie": f"{server.COOKIE}={who}"}
                url = f"/api/failcheck{path}"
                res = await (c.get(url, headers=headers) if body is None else c.post(url, headers=headers, json=body))
                return res.status, await (res.json() if res.content_type == "application/json" else res.text())

            async def press(who: str, card: int, action: str, state: str, kind: str | None = None) -> tuple[int, Any]:
                return await ask(who, f"/{card}", {"action": action, "state": state, "kind": kind})

            for path in ("", "/stats", f"/{old}", f"/{old}/stub"):  # nobody without a login or without the section
                assert (await ask("", path))[0] == 401 and (await ask("other", path))[0] == 403, path
            assert (await press("", old, "freebet", "new"))[0] == 401
            assert (await press("other", old, "freebet", "new"))[0] == 403
            plain = await c.post(f"/api/failcheck/{old}", data="action=freebet",
                                 headers={"Cookie": f"{server.COOKIE}=dev"})
            assert plain.status == 415

            status, got = await ask("support")
            assert status == 200 and (got["from"], got["to"], got["can"], got["on"]) == (
                "2026-12-24", "2026-12-26", True, False)
            assert [r["id"] for r in got["rows"]] == [new, test, old]  # the newest first
            assert got["rows"][2]["day"] == "24.12" and got["rows"][2]["tg"].endswith("/9001")
            assert (await press("dev", old, "freebet", "new"))[0] == 409  # turned off
            await app.switches.set(F.SWITCH, True, DEV)
            assert (await ask("manager"))[1]["can"] is False
            assert (await press("manager", old, "freebet", "new"))[0] == 403

            status, got = await press("support", old, "freebet", "new")
            assert status == 200 and got["row"]["state"] == "chosen" and got["row"]["yt"].startswith(failcheck.YOUTRACK)
            assert [r["id"] for r in (await ask("support"))[1]["rows"]] == [old, new, test]  # 🕊 above
            assert (await press("dev", old, "refuse", "new"))[0] == 409  # the page was old
            assert (await press("dev", new, "done", "new"))[0] == 400  # no reward yet
            assert (await press("dev", old, "drop", "chosen", "freebet"))[0] == 400
            status, got = await press("dev", new, "freespin", "new")
            assert got["row"]["yt"] is None and "причину" in got["row"]["yt_why"]
            assert (await press("dev", old, "done", "chosen", "freebet"))[1]["row"]["yt"] is None

            card = (await ask("support", f"/{old}"))[1]["card"]
            assert [(h["event"], h["via"], h["from"], h["to"]) for h in card["history"]] == [
                ("move", "site", "new", "chosen"), ("move", "site", "chosen", "done")]
            assert card["reward"] == 2000 and card["final"] and [o["id"] for o in card["others"]] == [new]
            assert (await ask("support", "/999999"))[0] == 404 and (await ask("support", "/x"))[0] in (403, 404)

            assert (await ask("support", f"/{test}/stub"))[0] == 404  # nothing is chosen yet
            got = (await press("support", test, "freebet", "new"))[1]["row"]
            assert got["yt"] == f"/api/failcheck/{test}/stub" and got["test"]
            status, text = await ask("support", f"/{test}/stub")
            assert status == 200 and "тикет не создан" in text and "2050" in text and "http" not in text
            assert (await ask("support", f"/{old}/stub"))[0] == 404  # a real one has no stub

            got = (await ask("support", "/stats"))[1]
            assert got["now"]["all"]["n"] == 2 and got["kinds"]["freebet"]["credited"] == 2000  # no test card
            assert (await ask("support", "/stats?from=2026-12-26&to=2026-12-26"))[1]["before"] is not None
            for wrong in ("?from=2026-12-26&to=2026-12-27", "?from=x&to=2026-12-26"):
                assert (await ask("support", wrong))[0] == 400, wrong
    finally:
        await pool.close()
