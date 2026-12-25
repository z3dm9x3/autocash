"""WEB: the login of the site by Telegram (D-WEB-11), from the page to the private dialog and back: the fake Telegram, a
real PostgreSQL, the server of the site."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from autocash.core.app import App
from autocash.modules.web_site import WEB_access as access
from autocash.modules.web_site import WEB_commands as W
from autocash.modules.web_site import WEB_login as L
from autocash.modules.web_site.WEB_module import WebSiteModule
from autocash.web.kassa_site import auth, server
from autocash.web.kassa_site.accounts import AccountsData
from autocash.web.kassa_site.l0 import L0Data
from autocash.web.kassa_site.logins import FAILED, Attempts, LoginData
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, wait_for

from .WEB_test_web import DEV, ask, web_app

LENA, SUP, PLAYER, CASHER = 8101, 8102, 8103, 8104
PASSWORD = "the password"


class Site:
    """The site and the dialogs with Dmitry; `browser()` - one more browser."""

    def __init__(self, app: App, module: WebSiteModule, fake: FakeTelegram, folder: Path, pool: Any) -> None:
        self.app, self.module, self.fake, self.dir, self.pool = app, module, fake, folder, pool
        salt = b"0" * 16
        self.logins = LoginData(pool, folder)
        self.guard = auth.Guard("dmitry", salt, auth.hash_password(PASSWORD, salt))
        self.server = TestServer(server.make_app(
            self.guard, None, AccountsData(pool, folder, folder), None, L0Data(folder), None, None, self.logins))
        self.browsers: list[Any] = []

    async def browser(self) -> Any:
        c: Any = TestClient(self.server, cookie_jar=CookieJar(unsafe=True))
        await c.start_server()
        self.browsers.append(c)
        return c

    async def start(self, c: Any, login: str) -> tuple[int, dict[str, Any]]:
        res = await c.post("/api/login/start", json={"login": login})
        return res.status, await res.json()

    async def state(self, c: Any) -> dict[str, Any]:
        await self.module._look()
        found: dict[str, Any] = await (await c.get("/api/login/state")).json()
        return found

    def last(self, person: int, pattern: str) -> str:
        for _, text in reversed(sent_by(self.fake, person)):
            if found := re.search(pattern, text):
                return found.group(1)
        return ""

    async def ask_code(self, c: Any, login: str, person: int) -> str:
        assert await self.start(c, login) == (200, {"state": "wait"})

        async def ready() -> bool:
            return (await self.state(c))["state"] == "code"
        await wait_for(ready, what="the code")
        return self.last(person, r"(?<!\d)(\d{6})(?!\d)")

    async def enter(self, login: str, person: int) -> Any:
        c = await self.browser()
        code = await self.ask_code(c, login, person)
        assert (await c.post("/api/login/code", json={"code": code})).status == 200
        return c

    async def once(self, person: int, text: str) -> str:
        """The login for one time Dmitry answers with."""
        n = len(sent_by(self.fake, person))
        self.fake.post(person, person, text)
        await wait_for(lambda: len(sent_by(self.fake, person)) > n, what="the answer")
        return self.last(person, r"логин: `?([A-Z0-9]{8})")

    async def later(self, person: int) -> None:
        """The codes of a person of long ago: the limit does not count them."""
        await self.app.db.pool.execute("UPDATE web_logins SET made_at = made_at - interval '1 hour' WHERE tg_id = $1",
                                       person)


@pytest.fixture
async def site(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], pg_dsn: str,
               monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.setattr(L, "ACCOUNT", ACCOUNT)
    monkeypatch.setattr(L, "NAMES_S", 0.0)
    monkeypatch.setattr(server, "FAIL_DELAY_S", 0.0)
    for person, name in ((LENA, "lena"), (SUP, "helper"), (PLAYER, "player"), (CASHER, "cash"), (DEV, "boss")):
        fake.add_chat(person, "private", name, members=(ACCOUNT,))
        fake.usernames[name] = person
    app, _, module = await web_app(app_factory, config, monkeypatch, tmp_path)
    for person, role in ((LENA, "manager"), (SUP, "support"), (PLAYER, "user"), (CASHER, "casher"), (DEV, "dev")):
        await app.db.pool.execute("INSERT INTO rm_users (tg_id, role) VALUES ($1, $2) "
                                  "ON CONFLICT (tg_id) DO UPDATE SET role = EXCLUDED.role", person, role)
        app.store.directory.set_user(person, role)
    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=3, init=server.read_only)
    one = Site(app, module, fake, tmp_path, pool)
    await ask(fake, "/web tg on", "через личку", DEV)
    yield one
    for c in one.browsers:
        await c.close()
    await pool.close()


async def test_the_code(site: Site) -> None:
    c, other = await site.browser(), await site.browser()
    code = await site.ask_code(c, "@Lena", LENA)
    assert len(code) == 6
    for wrong in (other, c):  # a stranger's browser with the right code; a wrong code
        bad = code if wrong is other else f"{(int(code) + 1) % 1_000_000:06d}"
        assert (await wrong.post("/api/login/code", json={"code": bad})).status == 401
    assert (await c.get("/api/l0")).status in (401, 405)
    assert (await c.post("/api/login/code", json={"code": code})).status == 200
    assert 'data-open="tickets kassas"' in await (await c.get("/")).text()
    await c.post("/logout")
    assert (await c.post("/api/login/code", json={"code": code})).status == 401  # one time
    # in no journal and in no log; the event of the login is
    await wait_for(lambda: site.app.db.pool.fetchval("SELECT bool_and(hidden) FROM web_logins"), what="erased")
    tasks = await site.app.db.pool.fetch("SELECT text FROM outbound_tasks")
    assert not any(code in r["text"] for r in tasks)
    await wait_for(lambda: any("Вход на сайт" in t for _, t in sent_by(site.fake, LOGS)), what="the card")
    assert not any(code in t for _, t in sent_by(site.fake, LOGS))
    kept = await site.app.db.pool.fetchval("SELECT secret FROM web_logins WHERE kind = 'code'")
    assert code not in kept


async def test_nobody_learns_who_has_access(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    c = await site.browser()
    for login in ("player", "cash", "nobody_here"):
        site.logins.attempts = Attempts()
        assert await site.start(c, login) == (200, {"state": "wait"})
        assert (await site.state(c)) == {"state": "wait"}  # refused already, not told
        await site.app.db.pool.execute("UPDATE web_logins SET created_at = now() - interval '61 seconds'")
        assert (await site.state(c)) == {"state": "failed", "error": FAILED}
    assert sent_by(site.fake, PLAYER) == [] and sent_by(site.fake, CASHER) == []
    # the send did not come through: the same words
    site.logins.attempts = Attempts()

    async def broken(*args: Any) -> list[Any]:
        return []
    monkeypatch.setattr(site.module.svc, "read_messages", broken)
    assert await site.start(c, "lena") == (200, {"state": "wait"})
    await site.state(c)
    await site.app.db.pool.execute("UPDATE web_logins SET created_at = now() - interval '61 seconds'")
    assert (await site.state(c)) == {"state": "failed", "error": FAILED}


async def test_the_login_for_one_time(site: Site) -> None:
    c = await site.browser()
    site.fake.post(PLAYER, PLAYER, "login player")  # no access: silence
    site.fake.post(SUP, SUP, "login lena")  # somebody else's
    first = await site.once(LENA, "login lena")
    second = await site.once(LENA, "/login @Lena")
    assert first and second and first != second
    assert (await site.start(c, first))[1] == {"state": "wait"}  # cancelled by the new one: a name like any other
    assert await site.start(c, second.lower()) == (200, {"state": "in"})
    assert (await c.get("/api/sync")).status == 200
    d = await site.browser()
    assert (await site.start(d, second))[1] == {"state": "wait"}
    assert sent_by(site.fake, PLAYER) == [] and sent_by(site.fake, SUP) == []
    await wait_for(lambda: sum("Отказ во входе" in t for _, t in sent_by(site.fake, LOGS)) == 2, what="the refusals")
    # `logout` ends all the sessions
    site.fake.post(LENA, LENA, "logout")

    async def out() -> bool:
        return bool((await c.get("/api/sync")).status == 401)
    await wait_for(out, what="signed out")


async def test_the_limits(site: Site) -> None:
    c = await site.browser()
    code = await site.ask_code(c, "lena", LENA)
    n = len(sent_by(site.fake, LENA))
    site.logins.attempts = Attempts()
    d = await site.browser()
    await site.start(d, "lena")  # again within a minute: nothing is sent
    await site.state(d)
    assert len(sent_by(site.fake, LENA)) == n
    site.logins.attempts = Attempts()
    clock = [1000.0]
    site.logins.attempts.clock = lambda: clock[0]
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    assert [(await c.post("/api/login/code", json={"code": wrong})).status for _ in range(3)] == [401, 401, 429]
    assert (await c.post("/api/login/code", json={"code": code})).status == 429
    assert (await site.start(c, "helper"))[0] == 429
    clock[0] += 181
    assert (await c.post("/api/login/code", json={"code": code})).status == 401  # its three tries are gone
    await site.later(LENA)
    e = await site.browser()
    code = await site.ask_code(e, "lena", LENA)
    await site.app.db.pool.execute("UPDATE web_logins SET expires_at = now() WHERE state = 'sent'")
    assert (await e.post("/api/login/code", json={"code": code})).status == 401  # too late
    # requests side by side are counted: guesses without waiting for the answers
    site.logins.attempts = Attempts()
    f = await site.browser()
    assert [(await site.start(f, f"guess{i}"))[0] for i in range(4)] == [200, 200, 200, 429]


async def test_the_sections(site: Site) -> None:
    lena, sup, boss = [await site.enter(*x) for x in (("lena", LENA), ("helper", SUP), ("boss", DEV))]
    page = await (await sup.get("/")).text()
    assert 'data-page="rucash"' in page and "/accounts.js" not in page and 'data-page="switches"' not in page

    async def status(c: Any, path: str) -> int:
        return int((await c.get(path)).status)
    for path in ("/api/board", "/api/content", "/api/accounts", "/api/switches", "/api/changelog", "/content.js",
                 "/api/access", "/api/command/token-0001", "/api/content/pic/1-1.jpg"):
        assert await status(lena, path) == 403, path
    assert (await lena.post("/api/restart", json={})).status == 403
    assert [await status(sup, p) for p in ("/api/changelog", "/api/accounts", "/api/switches", "/api/content")] == [
        200, 403, 403, 403]
    data = await (await lena.get("/l0/data.js")).text()
    assert "SITE_CARDS = [];" in data and "SITE_TEMPLATES = null;" in data  # only the kassas of the shared program

    # one cell of the table: at once, only by admin and dev, told in logs
    cell = {"row": "manager", "section": "changelog", "on": True}
    assert (await lena.post("/api/access", json=cell)).status == 403
    assert (await boss.post("/api/access", json=cell)).status == 200
    assert await status(lena, "/api/changelog") == 200
    assert (await boss.post("/api/access", json={**cell, "row": "dev", "on": False})).status == 400
    await wait_for(lambda: any("manager: Что нового — включено" in t for _, t in sent_by(site.fake, LOGS)),
                   what="the card of the access")
    # Accounts open for a support does not let him give roles
    await boss.post("/api/access", json={"row": "support", "section": "accounts", "on": True})
    role = {"account": str(SUP), "role": {"role": "admin", "sub": None}}
    assert await status(sup, "/api/accounts") == 200
    assert (await sup.post("/api/account", json=role)).status == 403

    # the mark content: only Content for a manager without a code; the role taken off closes the site at once
    await site.app.db.pool.execute("UPDATE rm_users SET content = true WHERE tg_id = $1", LENA)
    assert 'data-open="content"' in await (await lena.get("/")).text()
    await site.app.db.pool.execute("UPDATE rm_users SET role = 'user', content = false WHERE tg_id = $1", LENA)
    assert await status(lena, "/api/sync") == 401
    await site.app.db.pool.execute("UPDATE web_login_sessions SET expires_at = now()")
    assert await status(boss, "/api/sync") == 401


async def test_the_password_and_the_switch(site: Site) -> None:
    c = await site.browser()
    form = {"login": "dmitry", "password": PASSWORD}
    await c.post("/login", data=form)
    assert (await c.get("/api/sync")).status == 401  # the password is off
    await ask(site.fake, "/web tg off", "по паролю", DEV)
    await c.post("/login", data=form)
    assert (await c.get("/api/sync")).status == 200
    assert (await c.post("/api/login/start", json={"login": "lena"})).status == 409
    assert 'data-boss="1"' in await (await c.get("/")).text()
    await ask(site.fake, "/web tg on", "через личку", DEV)
    assert (await c.get("/api/sync")).status == 401
    await ask(site.fake, "/web tg off", "по паролю", DEV)
    assert (await c.get("/api/sync")).status == 401  # and the sessions of before do not come back


async def test_the_commands_have_the_rights_of_the_person(site: Site) -> None:
    svc = site.module.svc
    W.allowed(svc, DEV, "status")
    for who in (SUP, LENA, None):
        with pytest.raises(W.Refused):
            W.allowed(svc, who, "status")


def test_the_defaults_and_a_broken_table(tmp_path: Path) -> None:
    def see(role: str, content: bool = False, code: str | None = None) -> set[str]:
        return set(access.sections(access.load(tmp_path), role, content, code))
    assert see("manager") == see("manager", code="lena") == {"tickets", "kassas"}
    assert see("manager", True) == {"content"} and see("manager", True, "lena") == {"content", "tickets", "kassas"}
    assert see("user") == see("casher") == see("new_role") == set()
    assert see("admin") == see("dev") == set(access.SECTIONS)
    assert set(access.SECTIONS) - see("support") == {"switches", "accounts", "content"}
    (tmp_path / access.FILE).write_text("{", "utf-8")
    with pytest.raises(access.AccessError):
        access.load(tmp_path)
