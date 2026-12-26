"""kassa_site: the login and the ban, the API behind the login, past days read once and today again, the counter of
the day and the tab «Переключатели» (D-WEB-4; the SQL of both - WEB_tests/WEB_test_switches.py on a real PostgreSQL)."""

from __future__ import annotations

import asyncio
import re
import secrets
import shutil
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocash.core.pool import switches
from autocash.modules.autosup_1_0.AW import AW_templates
from autocash.modules.autosup_1_0.EW import EW_module, EW_stats
from autocash.modules.orders.orders_contract import ORS_board
from autocash.modules.web_site import WEB_access as access
from autocash.web.kassa_site import auth, data, server, support
from autocash.web.kassa_site.accounts import AccountsData
from autocash.web.kassa_site.content import ContentError
from autocash.web.kassa_site.l0 import L0Data

PASSWORD = "correct-horse-battery"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeData:
    def __init__(self) -> None:
        self.toggled: list[tuple[str, bool, str]] = []
        self.rows = [{"name": "qk", "title": "QuickKast", "command": "/qk", "on": True, "since": "21.12.2026 10:00",
                      "by": "8002", "site": True},
                     {"name": "web", "title": "Сайт касс", "command": "/web", "on": True, "since": "21.12.2026 09:00",
                      "by": None, "site": False}]

    def today_date(self) -> date:
        return date(2026, 12, 15)

    async def counter(self) -> dict[str, int]:
        return {"deposits": 5, "success": 1, "rejected": 2, "in_work": 2, "withdrawals": 3}

    async def switches(self) -> list[dict[str, Any]]:
        return self.rows

    async def set_switch(self, name: str, on: bool, login: str) -> bool:
        self.toggled.append((name, on, login))
        return any(r["name"] == name and r["site"] for r in self.rows)

    async def deposits(self, start: date, end: date) -> dict[str, Any]:
        return {"rows": [{"kassa": "Blade", "on": True, "turnover": 5.0, "lines": ["Заявок: 1"]}],
                "balance": {"deposits": 5.0, "withdrawals": 2.0, "withdrawals_count": 1, "net": 3.0}}

    async def withdrawals(self, start: date, end: date) -> dict[str, Any]:
        return {"rows": [{"kassa": "Blade", "on": False, "turnover": 0.0, "lines": []}],
                "balance": {"deposits": 5.0, "withdrawals": 2.0, "withdrawals_count": 1, "net": 3.0}}


@pytest.fixture
async def client() -> Any:
    server.FAIL_DELAY_S = 0.0
    salt = secrets.token_bytes(16)
    guard = auth.Guard("dmitry", salt, auth.hash_password(PASSWORD, salt), clock=Clock())
    fake = FakeData()
    async with TestClient(TestServer(server.make_app(guard, fake))) as c:
        c.clock = guard.clock  # type: ignore[attr-defined]
        c.fake = fake  # type: ignore[attr-defined]
        yield c


async def login(client: Any, password: str, forwarded: str = "") -> Any:
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    return await client.post("/login", data={"login": "dmitry", "password": password}, headers=headers,
                             allow_redirects=False)


async def test_closed_without_a_login(client: Any) -> None:
    r = await client.get("/")
    assert 'action="/login"' in await r.text() and "default-src 'none'" in r.headers["Content-Security-Policy"]
    assert (await client.get("/app.js")).status == 401
    assert (await client.get("/odometer.js")).status == 401
    assert (await client.get("/api/board")).status == 401
    assert (await client.get("/api/switches")).status == 401
    r = await client.post("/api/switch", json={"name": "qk", "on": False})
    assert r.status == 401 and client.fake.toggled == []


async def test_the_counter_of_the_day_and_the_switches(client: Any) -> None:
    await login(client, PASSWORD)
    page = await (await client.get("/")).text()
    assert 'data-page="switches"' in page and 'id="page-switches"' in page and 'id="switches-rows"' in page
    assert page.index('id="balance-num"') < page.index('id="counter"') < page.index('id="on-title"')  # under the number
    assert 'id="crumbs"' in await (await client.get("/autocash/web/switches")).text()  # a page address of its own
    assert page_nesting(page) == {"page-rucash": 0, "page-accounts": 0, "page-support": 0, "page-failcheck": 0,
                                  "page-switches": 0, "page-content": 0, "page-changelog": 0}
    body = await (await client.get("/api/board")).json()
    assert body["counter"] == {"deposits": 5, "success": 1, "rejected": 2, "in_work": 2, "withdrawals": 3}
    rows = (await (await client.get("/api/switches")).json())["rows"]
    assert [(r["title"], r["on"], r["site"]) for r in rows] == [("QuickKast", True, True), ("Сайт касс", True, False)]
    r = await client.post("/api/switch", json={"name": "qk", "on": False})
    assert r.status == 200 and client.fake.toggled == [("qk", False, "dmitry")]  # who: site:<login> in the registry
    r = await client.post("/api/switch", json={"name": "web", "on": False})
    assert r.status == 409  # /web is not turned off from the site
    assert (await client.post("/api/switch", data="name=qk&on=false",
                              headers={"Content-Type": "application/x-www-form-urlencoded"})).status == 415
    assert (await client.post("/api/switch", json={"name": "qk", "on": "no"})).status == 400
    assert (await client.post("/api/switch", json={"on": True})).status == 400
    assert len(client.fake.toggled) == 2


def page_nesting(page: str) -> dict[str, int]:
    """For every page of the site: how many `div`s are open around it. 0 - no page lies inside another (a page inside a
    hidden page is never seen)."""
    depth, found = 0, {}
    for tag in re.finditer(r"<div[^>]*>|</div>", page):
        if tag.group() == "</div>":
            depth -= 1
            continue
        name = re.search(r'id="(page-[a-z]+)"', tag.group())
        if name:
            found[name.group(1)] = depth
        depth += 1
    assert depth == 0
    return found


async def test_login_opens_the_board(client: Any) -> None:
    r = await login(client, PASSWORD)
    assert r.status == 303 and "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Strict" in r.headers["Set-Cookie"]
    page = await (await client.get("/")).text()
    assert "Депозиты" in page and "Выводы" in page and 'id="rec"' in page and 'id="balance-num"' in page
    assert "Odometer" in await (await client.get("/odometer.js")).text()
    font = await client.get("/fraktur.woff2")
    assert font.status == 200 and font.content_type == "font/woff2" and "font-src 'self'" in font.headers[
        "Content-Security-Policy"]
    body = await (await client.get("/api/board?tab=deposits&from=2026-12-14&to=2026-12-15")).json()
    assert body["rows"][0]["kassa"] == "Blade" and body["from"] == "2026-12-14" and body["today"] == "2026-12-15"
    body = await (await client.get("/api/board")).json()  # no dates: today of the server
    assert body["from"] == body["to"] == "2026-12-15"
    assert (await client.get("/api/board?from=2026-13-01")).status == 400
    assert (await client.get("/api/board?from=2024-01-01&to=2026-12-15")).status == 400  # longer than 400 days
    await client.post("/logout", allow_redirects=False)
    assert (await client.get("/api/board")).status == 401


async def test_five_wrong_attempts_ban_for_three_minutes_per_address(client: Any) -> None:
    for _ in range(4):
        assert (await login(client, "wrong", "203.0.113.9")).status == 401
    assert (await login(client, "wrong", "203.0.113.9")).status == 429
    assert (await login(client, PASSWORD, "203.0.113.9")).status == 429  # the right one too, during the ban
    assert (await login(client, PASSWORD, "198.51.100.7")).status == 303  # another address
    client.clock.now += 181
    assert (await login(client, PASSWORD, "203.0.113.9")).status == 303


def test_credentials_are_read_from_the_file(tmp_path: Path) -> None:
    path = tmp_path / auth.CREDENTIALS_FILE
    path.write_text("login:    me\npassword: s3cret-value\n", "utf-8")
    guard = auth.load_guard(path)
    assert guard.login == "me" and guard.check("a", "me", "s3cret-value") is not None
    assert auth.drop_dir().name == "Send"


async def test_past_days_are_read_once_and_today_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[date, date]] = []

    async def read(pool: Any, start: datetime, end: datetime, timeout_ms: int = 30000) -> Any:
        calls.append((start.astimezone(data.MSK).date(), end.astimezone(data.MSK).date()))
        return {"Blade": ORS_board.Part(total=1, ok=1, with_check=1, turnover=100.0, amts=[100.0])}, True

    async def active(pool: Any, kind: str, now: datetime) -> Any:
        return ["Blade", "Kamelot"], {"Kamelot"}

    reads: list[tuple[date, date]] = []

    async def read_withdrawn(self: Any, start: datetime, end: datetime) -> tuple[float, int]:
        reads.append((start.astimezone(data.MSK).date(), end.astimezone(data.MSK).date()))
        return 40.0, 2  # per part: the past days and today each

    monkeypatch.setattr(data.BoardData, "_read_withdrawn", read_withdrawn)
    monkeypatch.setattr(ORS_board, "read", read)
    monkeypatch.setattr(ORS_board, "active", active)
    monkeypatch.setattr(data, "TODAY_TTL_S", 0.0)
    board = data.BoardData(None, clock=lambda: datetime(2026, 12, 15, 9, 0, tzinfo=UTC))
    for _ in range(3):
        body = await board.deposits(date(2026, 12, 10), date(2026, 12, 15))
    past = (date(2026, 12, 10), date(2026, 12, 15))  # 10th..14th: up to the start of the 15th
    today = (date(2026, 12, 15), date(2026, 12, 16))
    assert calls.count(past) == 1 and calls.count(today) == 3
    blade = next(r for r in body["rows"] if r["kassa"] == "Blade")
    assert "Заявок: 2" in blade["lines"] and blade["turnover"] == 200.0  # past + today
    balance = body["balance"]  # the deposits done minus the withdrawals done, past + today
    assert balance == {"deposits": 200.0, "withdrawals": 80.0, "withdrawals_count": 4, "net": 120.0}
    assert reads.count(past) == 1 and reads.count(today) == 3  # the same rule as for the deposits
    assert [r["kassa"] for r in body["rows"]] == ["Kamelot", "Blade"]  # on first, then by turnover
    assert body["rows"][1]["on"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_odometer_and_the_hold_of_the_balance() -> None:
    """The drum counter and the hold of the balance (static/odometer.js), run by node on a stub of the DOM."""
    result = subprocess.run(["node", str(Path(__file__).with_name("test_odometer.js"))], capture_output=True,
                            text=True, encoding="utf-8", timeout=120, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


# The days of a single mailing in words (content.js, D-WEB-14): 2026-12-25 is a Friday.
ONCE_JS = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const pad = (n) => String(n).padStart(2, "0");
const box = {window: {}, localStorage: {getItem: () => null}, $: () => ({}), pad,
  iso: (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`};
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), box);
const once = (at, times, days, dates = []) => {
  const r = box.window.Content.once({days, dates, times}, new Date(at));
  return [r.words, r.times.join(" ")];
};
const is = (got, words, times) => assert.deepStrictEqual(got, [words, times]);
const noon = "2026-12-25T13:00:00";
is(once(noon, ["19:00"], [4]), "сегодня", "19:00");
is(once(noon, ["12:00"], [4]), "в пятницу, 01.01", "12:00");
is(once(noon, ["13:00"], [4]), "в пятницу, 01.01", "13:00");
is(once(noon, ["12:00", "19:00"], [4]), "сегодня", "19:00");
is(once(noon, ["12:00", "19:00"], [4, 5]), "сегодня (только в 19:00) и завтра", "12:00 19:00");
is(once(noon, ["19:00"], [0, 1, 4, 5]), "сегодня, завтра, в понедельник, 28.12 и во вторник, 29.12", "19:00");
is(once(noon, ["12:00"], [3, 4, 5]), "завтра, в четверг, 31.12 и в пятницу, 01.01", "12:00");
is(once(noon, [], [4]), "сегодня", "");
is(once(noon, ["12:00"], [0, 1, 2, 3, 4, 5, 6]), "каждый день, одну неделю", "12:00");
is(once(noon, ["19:00"], [], ["2027-01-15", "2026-12-25", "2026-12-26"]), "сегодня, завтра и 15.01.2027", "19:00");
is(once(noon, ["12:00"], [], ["2026-12-25"]), "", "12:00");
is(once(noon, [], [], []), "", "");
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_days_of_a_mailing_in_words() -> None:
    result = subprocess.run(["node", "-e", ONCE_JS, str(server.STATIC / "content.js")], capture_output=True, text=True,
                            encoding="utf-8", timeout=120, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


class FakePool:
    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        if "rm_v_roles" in sql:
            return [{"code": c, "title": c.capitalize()} for c in ("user", "support", "manager", "admin", "dev")]
        if "rm_v_managers" in sql:
            return [{"code": "bogdan", "name": "Богдан"}, {"code": "danil", "name": "Данил"}]
        added = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
        return [{"account_id": 8201927395, "name": "acc_8201927395 Dmitry RUCASH", "kind": "user", "state": "active",
                 "added_at": added, "role": "dev", "username": None, "manager_code": None, "content": False},
                {"account_id": 8052249908, "name": "acc_8052249908 Alex Support", "kind": "user", "state": "active",
                 "added_at": added, "role": "admin", "username": "mbkasssa_support", "manager_code": None,
                 "content": False},
                {"account_id": 8826131190, "name": "bot_8826131190 Cash_Sup_bot", "kind": "bot", "state": "active",
                 "added_at": added, "role": "user", "username": None, "manager_code": None, "content": False}]


class FakeSupport:
    def today_date(self) -> date:
        return date(2026, 12, 21)

    async def view(self, start: date, end: date) -> dict[str, Any]:
        return {"at": "21.12.2026 16:00", "accounts": {"1": "Alex"}, "topics": [], "previous": None,
                "cells": [[end.isoformat(), 29, "1", 3, 0, 1]]}


@pytest.fixture
async def acc_client(tmp_path: Path) -> Any:
    """The tab Accounts on a project of its own: config with the away of before, no files of the site yet."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "autocash.yaml").write_text(
        "modules:\n  away:\n    config:\n      away_text: Старый текст\n      skip_accounts: [8052249908]\n"
        "  autosup_1_0:\n    config:\n      accounts: [8201927395]\n", "utf-8")
    folder = tmp_path / "accounts" / "acc_8201927395 Dmitry RUCASH"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "11:00-17:00"\nwork_days: [пн, вт, ср, чт, пт]\n', "utf-8")
    server.FAIL_DELAY_S = 0.0
    salt = secrets.token_bytes(16)
    guard = auth.Guard("dmitry", salt, auth.hash_password(PASSWORD, salt), clock=Clock())
    accounts_data = AccountsData(FakePool(), tmp_path / "data", tmp_path)
    async with TestClient(TestServer(server.make_app(guard, FakeData(), accounts_data, FakeSupport()))) as c:
        c.data = accounts_data  # type: ignore[attr-defined]
        yield c


async def test_accounts_closed_without_a_login(acc_client: Any) -> None:
    assert (await acc_client.get("/api/accounts")).status == 401
    assert (await acc_client.get("/accounts.js")).status == 401
    assert (await acc_client.post("/api/account", json={"common": "x"})).status == 401
    assert (await acc_client.get("/api/sync")).status == 401
    assert (await acc_client.post("/api/restart", json={})).status == 401
    assert (await acc_client.get("/api/support")).status == 401
    assert not acc_client.data.restart_path.exists()
    assert 'action="/login"' in await (await acc_client.get("/autocash/web/accounts")).text()  # the login first


async def test_the_accounts_and_their_parameters(acc_client: Any) -> None:
    await login(acc_client, PASSWORD)
    page = await (await acc_client.get("/")).text()
    assert "RUCASH" in page and "Accounts" in page and "/accounts.js" in page and 'data-tab="withdrawals"' in page
    assert 'id="crumbs"' in page and 'id="search"' in page and 'action="/logout"' in page
    for path in ("/autocash/web/rucash/withdrawals", "/autocash/web/accounts/8201927395"):
        assert 'id="crumbs"' in await (await acc_client.get(path)).text()
    body = await (await acc_client.get("/api/accounts")).json()
    got = [(a["title"], a["username"], a["role"], a["away"]["on"], a["autosup"], a["outbox"]) for a in body["accounts"]]
    assert got == [("Дмитрий Rucash", None, "dev", True, True, True),
                   ("Alex", "mbkasssa_support", "admin", False, False, True),
                   ("@cash_sup_bot", "cash_sup_bot", "user", True, False, True)]
    dmitry = body["accounts"][0]
    assert body["common"] == "Старый текст" and dmitry["added"] == "24.11.2026 15:00"
    assert dmitry["hours"]["source"] == "file" and dmitry["hours"]["days"] == [0, 1, 2, 3, 4]
    post = acc_client.post
    assert (await post("/api/account", json={"account": "8201927395", "away": {"mode": "own"}})).status == 200
    assert (await post("/api/account", json={"account": "8201927395", "away": {"text": "Свой"}})).status == 200
    assert (await post("/api/account", json={"account": "8052249908", "away": {"on": True}})).status == 200
    assert (await post("/api/account", json={"common": "Новый общий"})).status == 200
    saved = AW_templates.load(acc_client.data.path)
    assert saved is not None and saved.common == "Новый общий"
    assert (saved.text_for(8201927395), saved.text_for(8052249908)) == ("Свой", "Новый общий")
    assert (await post("/api/account", json={"account": "8201927395", "autosup": False})).status == 200
    assert (await post("/api/account", json={"account": "8201927395", "outbox": False})).status == 200
    r = await post("/api/account", json={"account": "8201927395", "hours": {"start": "10:00", "end": "24:00",
                                                                          "days": [5, 6]}})
    dmitry = (await r.json())["accounts"][0]
    assert (dmitry["autosup"], dmitry["outbox"]) == (False, False)
    assert dmitry["hours"]["source"] == "site" and dmitry["hours"]["days"] == [5, 6]
    assert dmitry["hours"]["end"] == "24:00"
    sw = switches.Switches(acc_client.data.switches_path)
    assert not sw.may_write(8201927395) and sw.may_write(8052249908)
    r = await post("/api/account", json={"account": "8201927395", "hours": None})
    assert (await r.json())["accounts"][0]["hours"]["source"] == "file"


async def test_a_wrong_change_of_an_account(acc_client: Any) -> None:
    await login(acc_client, PASSWORD)
    post = acc_client.post
    assert (await post("/api/account", data="common=x")).status == 415  # a form of another site
    assert (await post("/api/account", json={"common": ""})).status == 400
    assert (await post("/api/account", json={"account": "1", "away": {"mode": "maybe"}})).status == 400
    assert (await post("/api/account", json={"common": "x" * 5000})).status == 400
    assert (await post("/api/account", json={"account": "1", "outbox": "no"})).status == 400
    assert (await post("/api/account", json={"account": "1", "hours": {"start": "18:00", "end": "10:00",
                                                                       "days": [0]}})).status == 400
    assert (await post("/api/account", json={"account": "1", "hours": {"start": "10:00", "end": "18:00",
                                                                       "days": []}})).status == 400
    assert not acc_client.data.path.exists() and not acc_client.data.switches_path.exists()


def test_sessions_live_15_days_and_survive_a_restart(tmp_path: Path) -> None:
    clock = Clock()
    salt = secrets.token_bytes(16)
    digest = auth.hash_password(PASSWORD, salt)
    file = tmp_path / auth.SESSIONS_FILE
    guard = auth.Guard("dmitry", salt, digest, clock=clock, sessions_file=file)
    token = guard.check("1.2.3.4", "dmitry", PASSWORD)
    assert token is not None and token not in file.read_text("utf-8")  # only the hash is kept
    again = auth.Guard("dmitry", salt, digest, clock=clock, sessions_file=file)  # the site restarted
    clock.now += 14 * 24 * 3600
    assert again.valid(token)
    clock.now += 2 * 24 * 3600
    assert not again.valid(token)


async def test_a_role_waits_for_a_restart_and_the_sync_mark(acc_client: Any) -> None:
    await login(acc_client, PASSWORD)
    post = acc_client.post
    body = await (await acc_client.get("/api/accounts")).json()
    manager = next(r for r in body["roles"] if r["code"] == "manager")
    assert [s["code"] for s in manager["subs"]] == ["content", "basic", "bogdan", "danil"]
    assert next(r for r in body["roles"] if r["code"] == "admin")["subs"] is None
    assert body["sync"] == {"synced": True, "pending": 0, "restarting": False}
    r = await post("/api/account", json={"account": "8052249908", "role": {"role": "manager", "sub": "danil"}})
    alex = (await r.json())["accounts"][1]
    assert alex["role"] == "admin" and alex["role_pending"] == {"role": "manager", "sub": "danil"}
    assert (await (await acc_client.get("/api/sync")).json())["synced"] is False
    assert (await post("/api/account", json={"account": "8052249908", "role": {"role": "manager"}})).status == 400
    assert (await post("/api/account", json={"account": "8052249908", "role": {"role": "boss"}})).status == 400
    assert (await post("/api/account", json={"account": "8826131190", "role": {"role": "admin"}})).status == 400
    r = await post("/api/account", json={"account": "8052249908", "role": {"role": "admin", "sub": "x"}})
    assert (await r.json())["accounts"][1]["role_pending"] is None  # the role it has: no wait, the sub ignored
    assert (await (await acc_client.get("/api/sync")).json())["synced"] is True
    assert (await post("/api/restart", data="{}")).status == 415
    r = await post("/api/restart", json={})
    assert r.status == 200 and (await r.json())["restarting"] is True
    assert acc_client.data.restart_path.read_text("utf-8").startswith("сайт касс")


async def test_the_tab_support(acc_client: Any) -> None:
    assert (await acc_client.get("/support.js")).status == 401
    await login(acc_client, PASSWORD)
    page = await (await acc_client.get("/autocash/web/support")).text()
    assert 'data-page="support"' in page and 'id="sync"' in page and 'id="dialog"' in page
    assert 'src="/support.js"' in page and page.index("/app.js") < page.index("/support.js")
    assert "window.Support" in await (await acc_client.get("/support.js")).text()
    get = acc_client.get
    body = await (await get("/api/support")).json()  # no dates: today
    assert (body["from"], body["to"], body["today"]) == ("2026-12-21",) * 3
    assert body["cells"] == [["2026-12-21", 29, "1", 3, 0, 1]] and body["previous"] is None
    body = await (await get("/api/support?from=2026-12-20&to=2026-12-01")).json()
    assert (body["from"], body["to"]) == ("2026-12-01", "2026-12-20")  # put in order
    for query in ("from=2026-13-01", "from=x", "from=2026-12-22", "from=2026-12-01&to=2026-12-22",
                  "from=2025-01-01&to=2026-12-21"):
        res = await get(f"/api/support?{query}")
        assert res.status == 400 and (await res.json())["error"], query


def test_support_is_closed_without_its_section() -> None:
    other = access.Person(1, "x", "manager", frozenset({"rucash"}))
    assert not server.may(other, "/api/support") and not server.may(other, "/support.js")
    assert not server.may(other, "/api/failcheck") and not server.may(other, "/failcheck.js")
    page = server.board_page(other)
    assert "/support.js" not in page and "/app.js" in page  # and app.js does not need it
    one = access.Person(1, "x", "manager", frozenset({"support"}))
    assert server.may(one, "/api/support") and server.may(one, "/support.js")
    assert "/support.js" in server.board_page(one)


class Counted:
    """EW_stats.count_cells: one answered appeal a day since `begins`, and what was asked."""

    def __init__(self, begins: date) -> None:
        self.begins, self.asked = begins, []  # type: tuple[date, list[tuple[datetime, datetime]]]

    async def __call__(self, pool: Any, start: datetime, end: datetime, schedule: Any) -> dict[date, Any]:
        self.asked.append((start, end))
        first, days = start.astimezone(data.MSK).date(), (end - start).days + 1
        return {d: EW_stats.DayCells({(20, 1): [1, 0, 0]}) for d in (first + timedelta(days=i) for i in range(days))
                if d >= self.begins and data.moment(d) < end}


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> Any:
    async def names(pool: Any) -> dict[int, str]:
        return {1: "Alex"}

    counts = Counted(date(2026, 11, 25))
    monkeypatch.setattr(EW_stats, "count_cells", counts)
    monkeypatch.setattr(EW_module, "account_names", names)
    return counts


def msk(day: int, hh: int = 0, mm: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hh, mm, tzinfo=data.MSK)


async def test_support_reads_past_days_once_and_today_after_30_s(counted: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    now, tick = [msk(15, 12, 40)], [100.0]
    monkeypatch.setattr(support.time, "monotonic", lambda: tick[0])
    site = support.SupportData(None, None, clock=lambda: now[0])
    view = await site.view(date(2026, 12, 13), date(2026, 12, 15))
    assert [c[0] for c in view["cells"]] == ["2026-12-13", "2026-12-14", "2026-12-15"]
    assert view["cells"][0] == ["2026-12-13", 20, "1", 1, 0, 0]
    assert view["at"] == "15.12.2026 12:40" and view["accounts"] == {"1": "Alex"}
    assert [c[0] for c in view["previous"]["cells"]] == ["2026-12-10", "2026-12-11", "2026-12-12"]
    assert (msk(15), msk(15, 12, 40)) in counted.asked
    assert (msk(12), msk(12, 12, 40)) in counted.asked  # the last day before - up to the same time, counted by itself
    assert (msk(12), msk(13)) not in counted.asked
    counted.asked.clear()
    tick[0], now[0] = 129.0, msk(15, 12, 41)
    await site.view(date(2026, 12, 13), date(2026, 12, 15))
    assert counted.asked == []  # nothing before 30 s
    tick[0] = 131.0
    assert (await site.view(date(2026, 12, 13), date(2026, 12, 15)))["at"] == "15.12.2026 12:41"
    assert counted.asked == [(msk(15), msk(15, 12, 41)), (msk(12), msk(12, 12, 41))]  # no past day again
    counted.asked.clear()
    await site.view(date(2026, 12, 9), date(2026, 12, 14))  # a longer period: only the days not in memory
    assert counted.asked == [(msk(9), msk(10)), (msk(12), msk(13)), (msk(3), msk(4)), (msk(4), msk(9))]
    counted.asked.clear()
    now[0] = msk(16, 0, 5)  # another Moscow day: the days are read again
    await site.view(date(2026, 12, 14), date(2026, 12, 14))
    assert counted.asked == [(msk(14), msk(15)), (msk(13), msk(14))]


async def test_support_without_a_history_has_nothing_to_compare(counted: Any) -> None:
    site = support.SupportData(None, None, clock=lambda: msk(1, 9))
    assert (await site.view(date(2026, 11, 26), date(2026, 11, 27)))["previous"] is None  # 24.11 - nothing yet
    assert (await site.view(date(2026, 11, 26), date(2026, 11, 26)))["previous"] is not None
    counted.asked.clear()
    await site.view(date(2026, 11, 20), date(2026, 12, 1))
    assert all(a.month == (b - timedelta(seconds=1)).month for a, b in counted.asked)  # a query stays in a month


async def test_support_keeps_a_limited_number_of_days(counted: Any) -> None:
    assert support.KEEP_DAYS == 2 * server.MAX_DAYS
    counted.begins = date(2020, 1, 1)
    site = support.SupportData(None, None, clock=lambda: msk(1, 9))
    view = await site.view(date(2025, 10, 27), date(2026, 11, 30))
    assert len(view["cells"]) == len(view["previous"]["cells"]) == 400
    await site.view(date(2024, 1, 1), date(2024, 3, 1))
    assert len(site.past) == support.KEEP_DAYS


def test_the_index_of_small_deposits() -> None:
    small = data.small_checks(ORS_board.Part(ok=3, amts=[500.0, 1000.0, 5000.0]))
    many = data.small_checks(ORS_board.Part(ok=6, amts=[1000.0] * 6))
    big = data.small_checks(ORS_board.Part(ok=1, amts=[300.0]))
    assert small == 3.2 and many == 6.0 and big == 3.33  # more small deposits win over one smaller


class FakeContent:
    def __init__(self) -> None:
        self.on = False
        self.sent: list[dict[str, Any]] = []

    async def view(self) -> dict[str, Any]:
        return {"targets": [], "sending": self.on}

    async def send(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self.on:
            raise ContentError("Отправка с сайта выключена")
        self.sent.append(body)
        return {"runs": [{"id": 1, "at": "x"}]}

    async def checked(self, runs: list[dict[str, Any]], since: datetime) -> dict[str, Any]:
        return {"ok": False, "error": "нет прав"}

    def set_sending(self, on: bool) -> None:
        self.on = on


@pytest.fixture
async def new_client(tmp_path: Path) -> Any:
    salt = secrets.token_bytes(16)
    guard = auth.Guard("dmitry", salt, auth.hash_password(PASSWORD, salt), clock=Clock())
    app = server.make_app(guard, FakeData(), None, None, L0Data(tmp_path), FakeContent())
    async with TestClient(TestServer(app)) as c:
        c.dir = tmp_path  # type: ignore[attr-defined]
        yield c


async def sign_in(c: Any) -> None:
    await c.post("/login", data={"login": "dmitry", "password": PASSWORD}, allow_redirects=False)


async def test_the_new_tabs_are_behind_the_login(new_client: Any) -> None:
    c = new_client
    for path in ("/l0/", "/l0/data.js", "/l0/l0.js", "/l0/l0-site.js", "/l0/xlsx.full.min.js", "/content.js",
                 "/api/content", "/api/content/text/1", "/api/content/texts", "/api/content/emoji",
                 "/api/content/pic/1-1.jpg", "/api/content/emoji/1.webp", "/api/content/mailings", "/changelog.js",
                 "/api/changelog", "/command.js", "/api/command/token-0001", "/api/content/emoji/state",
                 "/api/content/archive/1.jpg", "/api/content/target/src1"):
        assert (await c.get(path)).status == 401, path
    for path in ("/api/l0", "/api/content/send", "/api/content/cancel", "/api/content/sending",
                 "/api/content/now", "/api/content/text", "/api/content/edit", "/api/content/texts",
                 "/api/content/target", "/api/content/target/src1/invite", "/api/content/target/src1/retry"):
        assert (await c.post(path, json={})).status == 401, path
    assert (await c.get("/night.webp")).status == 200
    assert (await c.get("/fonts/m-latin-400.woff2")).status == 200  # public, like the CSS
    await sign_in(c)
    assert (await c.get("/l0/kassas.json")).status == 404  # only the listed files
    assert (await c.get("/l0/..%2Fboard.html")).status == 404


async def test_the_frame_of_dmitry(new_client: Any) -> None:
    c = new_client
    await sign_in(c)
    res = await c.get("/l0/")
    text, csp = await res.text(), res.headers["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in csp and "script-src 'self';" in csp and "https://clck.ru" in csp
    assert "{markup}" not in text and "<!--" not in text and not re.search(r"\son\w+=", text)
    assert "frame-ancestors 'none'" in (await c.get("/")).headers["Content-Security-Policy"]
    data_js = await (await c.get("/l0/data.js")).text()
    assert data_js.startswith("const EMBEDDED_KASSA_DATABASE = {") and "SITE_TEMPLATES = null" in data_js


async def test_the_data_of_dmitry_are_saved(new_client: Any) -> None:
    c = new_client
    await sign_in(c)
    body = {"kassas": {"version": "Версия", "rows": [{"n": "x" * 100_000}], "archive": []}, "cards": [{"id": "1"}],
            "templates": [{"label": "a", "text": "b"}]}  # bigger than the common limit of a request
    assert (await c.post("/api/l0", json=body)).status == 200
    assert '"label": "a"' in await (await c.get("/l0/data.js")).text()
    assert (await c.post("/api/l0", json={**body, "cards": [{"id": "2"}]})).status == 200
    assert '"1"' in (c.dir / "site_l0.bak").read_text("utf-8")  # the one before is kept
    bads: list[Any] = [{}, {**body, "cards": "x"}, {**body, "kassas": {"rows": [1], "archive": []}}, []]
    for bad in bads:
        assert (await c.post("/api/l0", json=bad)).status == 400
    assert (await c.post("/api/l0", data="{", headers={"Content-Type": "application/json"})).status == 400
    assert (await c.post("/api/l0", data=b"{}")).status == 415
    assert '"id": "2"' in await (await c.get("/l0/data.js")).text()


async def test_the_files_of_the_bank(new_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c = new_client
    monkeypatch.setattr("autocash.modules.combinator.CBC.CBC_bank.FOLDER", c.dir)
    for folder, name in (("pics", "1-17.jpg"), ("emoji", "5368324170671202286.webp")):
        (c.dir / folder).mkdir()
        (c.dir / folder / name).write_bytes(b"picture")
    await sign_in(c)
    pic = await c.get("/api/content/pic/1-17.jpg")
    assert await pic.read() == b"picture" and pic.content_type == "image/jpeg"
    assert "private" in pic.headers["Cache-Control"]
    assert (await c.get("/api/content/emoji/5368324170671202286.webp")).content_type == "image/webp"
    for path in ("pic/2-17.jpg", "pic/..%2F..%2Fpg.env", "pic/1-17.jpg.part", "emoji/index.json", "emoji/1.webp"):
        assert (await c.get(f"/api/content/{path}")).status == 404, path


async def test_content_is_off_until_turned_on(new_client: Any) -> None:
    c = new_client
    await sign_in(c)
    res = await c.post("/api/content/send", json={"token": "x"})
    assert res.status == 400 and "выключена" in (await res.json())["error"]
    assert (await c.post("/api/content/sending", json={"on": "yes"})).status == 400
    assert (await c.post("/api/content/sending", json={"on": True})).status == 200
    sent = await c.post("/api/content/send", json={"token": "x"})
    assert sent.status == 200 and (await sent.json())["check"] == {"ok": False, "error": "нет прав"}  # D-CBC-27
    assert (await c.post("/api/content/send", data="x=1")).status == 415
    assert (await c.post("/api/content/send", json=[1])).status == 400


def test_the_addresses_need_the_right_of_content() -> None:
    for path in ("/api/content/target", "/api/content/target/src1", "/api/content/target/src1/invite",
                 "/api/content/target/src1/retry", "/api/content/texts"):
        assert next(n for prefix, n in server.NEEDS if path.startswith(prefix)) == ("content",), path


async def test_the_site_is_restarted_by_its_button(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "ANSWER_S", 0.0)
    salt = secrets.token_bytes(16)
    guard = auth.Guard("dmitry", salt, auth.hash_password(PASSWORD, salt), clock=Clock())
    again = asyncio.Event()
    async with TestClient(TestServer(server.make_app(guard, FakeData(), again=again))) as c:
        assert (await c.post("/api/site/restart", json={})).status == 401
        await sign_in(c)
        assert 'id="site-restart"' in await (await c.get("/")).text()
        assert (await c.post("/api/site/restart", data="{}")).status == 415
        run = await (await c.get("/api/site/restart")).json()
        assert not again.is_set()  # a look restarts nothing
        res = await c.post("/api/site/restart", json={})
        assert res.status == 200 and await res.json() == run == {"run": server.RUN}
        await asyncio.wait_for(again.wait(), 5)
    flag = tmp_path / "web.on"
    flag.write_text("on", "utf-8")
    assert await server.until_removed(flag, again) is True and flag.exists()
    flag.unlink()
    assert await server.until_removed(flag, asyncio.Event()) is False


async def test_a_site_started_by_hand_is_not_ended(new_client: Any) -> None:
    await sign_in(new_client)
    assert (await new_client.post("/api/site/restart", json={})).status == 409


def test_only_admin_and_dev_restart_the_site() -> None:
    for role in ("admin", "dev", "support", "manager"):
        one = access.Person(1, "x", role, access.ALL)  # every section is open: the role decides
        boss = role in ("admin", "dev")
        assert server.may(one, "/api/site/restart") is boss, role
        page = server.board_page(one)
        assert ("site-restart" in page) is boss and 'id="settings-close"' in page, role


async def test_the_changelog(new_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c = new_client
    await sign_in(c)
    assert 'data-page="changelog"' in await (await c.get("/autocash/web/changelog")).text()
    days = (await (await c.get("/api/changelog")).json())["days"]
    dates = [d["date"] for d in days]
    assert dates == sorted(set(dates), reverse=True) and all(re.fullmatch(r"\d{4}-\d\d-\d\d", d) for d in dates)
    assert all(i["title"].strip() and i["text"].strip() for d in days for i in d["items"])
    file = c.dir / "changelog.json"
    monkeypatch.setattr(server, "STATIC", c.dir)
    assert (await c.get("/api/changelog")).status == 503  # there is no file
    file.write_text('[{"date": "2026-01-01", "items": []}, {"date": "2026-01-02", "items": []}]', "utf-8")
    assert [d["date"] for d in (await (await c.get("/api/changelog")).json())["days"]] == ["2026-01-02", "2026-01-01"]
    file.write_text("[{", "utf-8")
    assert (await c.get("/api/changelog")).status == 503
