"""kassa_site: the login and the ban, the API behind the login, past days read once and today again, the counter of
the day and the tab «Переключатели» (D-WEB-3; the SQL of both - WEB_tests/WEB_test_switches.py on a real PostgreSQL)."""

from __future__ import annotations

import secrets
import shutil
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocash.modules.orders.orders_contract import ORS_board
from autocash.web.kassa_site import auth, data, server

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
    assert "Переключатели" in page and 'id="counter"' in page and 'id="switches-rows"' in page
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
