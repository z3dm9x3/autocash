"""kassa_site: the site of the kassas - the card of /stat of every kassa, live, behind a login (README.md).

  * aiohttp, listens on 127.0.0.1 only; published by `tailscale funnel --bg 8080` (customer, 2026-12-15);
  * PostgreSQL of Autocash read only (`default_transaction_read_only`), through the contract of orders (D-ARCH-4);
  * the login: auth.py (5 wrong attempts from one address -> a ban of 3 minutes);
  * the tab Accounts (accounts.py): the accounts of the pool and their parameters (files under the data folder,
    not the database; D-AW-3, D-POOL-SW-1, D-RM-33, customer 2026-12-21); the request of a restart of Autocash
    (`rac.request`, taken by the module web_site like /rac, D-WEB-3);
  * the tab Support (support.py): the report of /endwork now;
  * the tab «Переключатели»: the switches of the registry of the core (D-WEB-4, D-CORE-1) - the only thing the
    site writes to the database.

Run: the command /web on of Autocash (module web_site); by hand, from the project root:
    python -m autocash.web.kassa_site.server [port]      (default 8080)
The DSN: $AUTOCASH_PG_DSN, else the line AUTOCASH_PG_DSN= of secrets/AutoCash Secrets/pg.env next to the project.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import asyncpg
from aiohttp import web

from autocash.modules.autosup_1_0.AW import AW_templates
from autocash.web.kassa_site.accounts import AccountsData, ChangeError
from autocash.web.kassa_site.auth import ROOT, SESSION_SECONDS, SESSIONS_FILE, Guard, load_guard
from autocash.web.kassa_site.data import MSK, BoardData
from autocash.web.kassa_site.support import SupportData

log = logging.getLogger("kassa_site")
STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "ks_session"
FAIL_DELAY_S = 0.5  # a wrong password is answered this much slower
MAX_BODY = 32768  # an away template is up to 4000 characters (UTF-8, JSON)
MAX_DAYS = 400  # the longest period of one request
GUARD: web.AppKey[Guard] = web.AppKey("guard", Guard)
DATA: web.AppKey[Any] = web.AppKey("data", object)
ACCOUNTS: web.AppKey[Any] = web.AppKey("accounts", object)
SUPPORT: web.AppKey[Any] = web.AppKey("support", object)

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                               "connect-src 'self'; "
                               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def page(name: str) -> str:
    return (STATIC / name).read_text("utf-8")


def who(request: web.Request) -> str:
    """The client; X-Forwarded-For counts only when the request comes from the local proxy (Tailscale)."""
    peer = request.remote or ""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if peer in ("127.0.0.1", "::1") and forwarded:
        return forwarded.split(",")[0].strip()
    return peer


def signed_in(request: web.Request) -> bool:
    return request.app[GUARD].valid(request.cookies.get(COOKIE))


def cookie(response: web.StreamResponse, request: web.Request, token: str, max_age: int) -> None:
    secure = request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    response.set_cookie(COOKIE, token, max_age=max_age, path="/", httponly=True, samesite="Strict", secure=secure)


def login_page(status: int, message: str = "") -> web.Response:
    text = page("login.html").replace("{message}", f'<p class="error">{message}</p>' if message else "")
    return web.Response(status=status, text=text, content_type="text/html")


@web.middleware
async def headers(request: web.Request, handler: Any) -> web.StreamResponse:
    response: web.StreamResponse = await handler(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


async def index(request: web.Request) -> web.Response:
    if signed_in(request):
        return web.Response(text=page("board.html"), content_type="text/html")
    return login_page(200)


async def style(request: web.Request) -> web.Response:
    return web.Response(text=page("style.css"), content_type="text/css")


async def font(request: web.Request) -> web.Response:
    """The blackletter of the big number (KaTeX_Fraktur Bold, MIT: static/fraktur-LICENSE.txt); public like the CSS."""
    return web.Response(body=(STATIC / "fraktur-bold.woff2").read_bytes(), content_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=86400"})


def script_of(name: str) -> Any:
    async def handler(request: web.Request) -> web.Response:
        if not signed_in(request):
            return web.Response(status=401)
        return web.Response(text=page(name), content_type="text/javascript")

    return handler


async def login(request: web.Request) -> web.StreamResponse:
    guard = request.app[GUARD]
    client = who(request)
    left = guard.banned_for(client)
    if left:
        return login_page(429, f"Слишком много попыток. Подождите {left} с.")
    form = await request.post()
    name = str(form.get("login") or "")[:200]
    password = str(form.get("password") or "")[:200]
    token = await asyncio.to_thread(guard.check, client, name, password)  # scrypt off the loop
    if token is not None:
        response = web.HTTPSeeOther("/")
        cookie(response, request, token, SESSION_SECONDS)
        return response
    await asyncio.sleep(FAIL_DELAY_S)
    left = guard.banned_for(client)
    return login_page(429 if left else 401, f"Слишком много попыток. Подождите {left} с." if left
                      else "Неверный логин или пароль.")


async def logout(request: web.Request) -> web.StreamResponse:
    request.app[GUARD].logout(request.cookies.get(COOKIE))
    response = web.HTTPSeeOther("/")
    cookie(response, request, "", 0)
    return response


def parse_day(text: str | None, default: date) -> date:
    if not text:
        return default
    return date.fromisoformat(text)


async def board(request: web.Request) -> web.Response:
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    data = request.app[DATA]
    tab = request.query.get("tab", "deposits")
    today = data.today_date()
    try:
        start = parse_day(request.query.get("from"), today)
        end = parse_day(request.query.get("to"), start)
    except ValueError:
        return web.json_response({"error": "Даты — ГГГГ-ММ-ДД"}, status=400)
    if end < start:
        start, end = end, start
    if (end - start).days > MAX_DAYS:
        return web.json_response({"error": f"Период не длиннее {MAX_DAYS} дней"}, status=400)
    try:
        body = await (data.withdrawals(start, end) if tab == "withdrawals" else data.deposits(start, end))
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("board: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторю позже"}, status=503)
    try:
        body["counter"] = await data.counter()  # the orders of the current MSK day (D-WEB-4)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("counter: %s", type(exc).__name__)
        body["counter"] = None
    body["updated"] = datetime.now(MSK).strftime("%H:%M:%S")
    body["from"], body["to"], body["today"] = start.isoformat(), end.isoformat(), today.isoformat()
    return web.json_response(body)


async def accounts(request: web.Request) -> web.Response:
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    try:
        return web.json_response(await request.app[ACCOUNTS].view())
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("accounts: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторю позже"}, status=503)
    except (AW_templates.TemplateError, ValueError) as exc:
        return web.json_response({"error": f"Файл настроек испорчен: {exc}"}, status=500)


async def change_account(request: web.Request) -> web.Response:
    """A change of a template. JSON only: a form of another site cannot send it (and the cookie is SameSite=Strict)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    if request.content_type != "application/json":
        return web.json_response({"error": "JSON"}, status=415)
    try:
        body = json.loads(await request.text())
    except (ValueError, UnicodeDecodeError):
        return web.json_response({"error": "JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "JSON"}, status=400)
    try:
        await request.app[ACCOUNTS].change(body)
    except ChangeError as exc:
        return web.json_response({"error": str(exc)[:300]}, status=400)
    except OSError as exc:
        log.warning("away: %s", type(exc).__name__)
        return web.json_response({"error": "Не записалось, повторите"}, status=503)
    return await accounts(request)


async def sync(request: web.Request) -> web.Response:
    """The mark of the head bar: «Синхронизировано» / «Не синхронизировано» (roles wait for a restart)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    return web.json_response(await asyncio.to_thread(request.app[ACCOUNTS].sync))


async def restart(request: web.Request) -> web.Response:
    """Restart Autocash like /rac: a request file the module web_site takes (D-WEB-3). JSON only, like a change."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    if request.content_type != "application/json":
        return web.json_response({"error": "JSON"}, status=415)
    try:
        await asyncio.to_thread(request.app[ACCOUNTS].restart, f"сайт касс ({who(request)})")
    except OSError as exc:
        log.warning("restart: %s", type(exc).__name__)
        return web.json_response({"error": "Не записалось, повторите"}, status=503)
    return web.json_response(await asyncio.to_thread(request.app[ACCOUNTS].sync))


async def support(request: web.Request) -> web.Response:
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    try:
        return web.json_response(await request.app[SUPPORT].report())
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("support: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторю позже"}, status=503)


async def switches(request: web.Request) -> web.Response:
    """The tab «Переключатели»: every switch of the registry (D-WEB-4)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    try:
        rows = await request.app[DATA].switches()
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("switches: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторю позже"}, status=503)
    return web.json_response({"rows": rows, "updated": datetime.now(MSK).strftime("%H:%M:%S")})


async def switch(request: web.Request) -> web.Response:
    """A toggle: {"name": ..., "on": true|false} as JSON (a cross-site form cannot send it; the cookie is Strict).
    The registry refuses a switch the site may not change (/web: it would cut the site itself)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    if request.content_type != "application/json":
        return web.json_response({"error": "JSON"}, status=415)
    try:
        body = await request.json()
        name, on = str(body["name"])[:64], body["on"]
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": "name и on"}, status=400)
    if not isinstance(on, bool):
        return web.json_response({"error": "on — true или false"}, status=400)
    try:
        done = await request.app[DATA].set_switch(name, on, request.app[GUARD].login)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("switch: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторю позже"}, status=503)
    if not done:
        return web.json_response({"error": "Этот переключатель с сайта не меняется"}, status=409)
    log.info("switch %s -> %s from the site", name, "on" if on else "off")
    return web.json_response({"ok": True})


def make_app(guard: Guard, data: Any, accounts_data: Any = None, support_data: Any = None) -> web.Application:
    app = web.Application(middlewares=[headers], client_max_size=MAX_BODY)
    app[GUARD] = guard
    app[DATA] = data
    app[ACCOUNTS] = accounts_data
    app[SUPPORT] = support_data
    app.router.add_get("/", index)
    app.router.add_get("/autocash/web", index)  # the pages have real addresses: /autocash/web/rucash/deposits, …
    app.router.add_get("/autocash/web/{tail:.*}", index)
    app.router.add_get("/style.css", style)
    app.router.add_get("/fraktur.woff2", font)
    app.router.add_get("/app.js", script_of("app.js"))
    app.router.add_get("/odometer.js", script_of("odometer.js"))
    app.router.add_get("/accounts.js", script_of("accounts.js"))
    app.router.add_post("/login", login)
    app.router.add_post("/logout", logout)
    app.router.add_get("/api/board", board)
    app.router.add_get("/api/accounts", accounts)
    app.router.add_post("/api/account", change_account)
    app.router.add_get("/api/sync", sync)
    app.router.add_post("/api/restart", restart)
    app.router.add_get("/api/support", support)
    app.router.add_get("/api/switches", switches)
    app.router.add_post("/api/switch", switch)
    return app


def dsn() -> str:
    value = os.environ.get("AUTOCASH_PG_DSN")
    if value:
        return value
    path = ROOT.parent / "secrets" / "AutoCash Secrets" / "pg.env"
    for line in path.read_text("utf-8-sig").splitlines():
        if line.startswith("AUTOCASH_PG_DSN="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("AUTOCASH_PG_DSN is not set and not in pg.env")  # the value is never printed


async def read_only(con: asyncpg.Connection) -> None:
    await con.execute("SET default_transaction_read_only = on")


async def until_removed(flag: Path, every_s: float = 1.0) -> None:
    """Returns when the file `flag` is gone (/web off removes it)."""
    while await asyncio.to_thread(flag.exists):
        await asyncio.sleep(every_s)


async def main(port: int, flag: Path | None = None) -> None:
    pool = await asyncpg.create_pool(dsn(), min_size=1, max_size=3, init=read_only, command_timeout=60)
    data_dir = flag.parent if flag is not None else ROOT / "data"  # the folder --data of Autocash
    accounts_data = AccountsData(pool, data_dir, ROOT)
    guard = load_guard(sessions_file=data_dir / SESSIONS_FILE)  # the logins survive a restart (15 days)
    runner = web.AppRunner(make_app(guard, BoardData(pool), accounts_data, SupportData(pool, accounts_data)),
                           access_log=log)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"kassa_site: http://127.0.0.1:{port}  (Ctrl+C - stop)", flush=True)
    if flag is None:
        await asyncio.Event().wait()
    else:
        await until_removed(flag)
        print("kassa_site: stopped (/web off)", flush=True)
    await runner.cleanup()
    await pool.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # server.py [port] [flag file: the site runs while it exists - that is how /web off stops it]
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8080, Path(sys.argv[2]) if len(sys.argv) > 2 else None))
