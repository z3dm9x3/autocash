"""kassa_site: the site of the kassas - the card of /stat of every kassa, live, behind a login (README.md).

  * aiohttp, listens on 127.0.0.1 only; published by `tailscale funnel --bg 8080` (customer, 2026-12-15);
  * PostgreSQL of Autocash read only (`default_transaction_read_only`), through the contract of orders (D-ARCH-4);
  * the login: auth.py (5 wrong attempts from one address -> a ban of 3 minutes) or, while /web tg is on, a code from
    Telegram (logins.py, D-WEB-11); who may see what - `door` here and WEB_access.py;
  * the tab Accounts (accounts.py): the accounts of the pool and their parameters (files under the data folder,
    not the database; D-AW-3, D-POOL-SW-1, D-RM-33, customer 2026-12-21); the request of a restart of Autocash
    (`rac.request`, taken by the module web_site like /rac, D-WEB-3);
  * the button of the settings that restarts the site itself: admin and dev only (D-WEB-15);
  * the tab Support (support.py): the numbers of /endwork for a period, the card and the charts (D-WEB-13);
  * Support -> Failcheck (failcheck.py): the failchecks of Cashcard, changed by its contract (D-WEB-16);
  * the tab «Переключатели»: the switches of the registry of the core (D-WEB-4, D-CORE-1);
  * the tabs of Dmitry (l0.py, D-WEB-5): his program in a frame, its data in a file of the data folder;
  * the tab Content (content.py, D-WEB-6): a mailing made by the contract of CBC. The switches, the mailings and
    the outcome of a failcheck are the only things the site writes to the database.

Run: the command /web on of Autocash (module web_site); by hand, from the project root:
    python -m autocash.web.kassa_site.server [port]      (default 8080)
The DSN: $AUTOCASH_PG_DSN, else the line AUTOCASH_PG_DSN= of secrets/AutoCash Secrets/pg.env next to the project.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
from aiohttp import web

from autocash.modules.autosup_1_0.AW import AW_templates
from autocash.modules.combinator.CBC import CBC_archive, CBC_contract
from autocash.modules.web_site import WEB_access as access
from autocash.web.kassa_site.accounts import AccountsData, ChangeError
from autocash.web.kassa_site.auth import ROOT, SESSION_SECONDS, SESSIONS_FILE, Guard, load_guard
from autocash.web.kassa_site.commands import CommandData, CommandError
from autocash.web.kassa_site.content import MAX_UPLOAD, WHO, ContentData, ContentError
from autocash.web.kassa_site.data import MSK, BoardData
from autocash.web.kassa_site.failcheck import FailcheckData, FailcheckError
from autocash.web.kassa_site.l0 import MAX_SAVE, L0Data, SaveError
from autocash.web.kassa_site.logins import LoginData, LoginError
from autocash.web.kassa_site.support import SupportData

log = logging.getLogger("kassa_site")
STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "ks_session"
TRY = "ks_try"  # the browser that asked for a code
FAIL_DELAY_S = 0.5  # a wrong password is answered this much slower
MAX_BODY = 32768  # an away template is up to 4000 characters (UTF-8, JSON)
MAX_DAYS = 400  # the longest period of one request
GUARD: web.AppKey[Guard] = web.AppKey("guard", Guard)
DATA: web.AppKey[Any] = web.AppKey("data", object)
ACCOUNTS: web.AppKey[Any] = web.AppKey("accounts", object)
COMMANDS: web.AppKey[Any] = web.AppKey("commands", object)
LOGINS: web.AppKey[Any] = web.AppKey("logins", object)
SUPPORT: web.AppKey[Any] = web.AppKey("support", object)
FAILCHECK: web.AppKey[Any] = web.AppKey("failcheck", object)
L0: web.AppKey[Any] = web.AppKey("l0", object)
CONTENT: web.AppKey[Any] = web.AppKey("content", object)
AGAIN: web.AppKey[Any] = web.AppKey("again", object)  # asyncio.Event: the site ends, web_site starts it again
RUN = secrets.token_hex(8)  # this process of the site: another value - it was restarted
ANSWER_S = 0.5  # the answer goes out before the site ends

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                               "connect-src 'self'; frame-src 'self'; img-src 'self' blob: data:; "
                               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

# The frame of the tabs of Dmitry: styles in the markup, the short links of Afterburner (clck.ru), shown only by the
# site itself. Scripts - files of the site only, as everywhere.
L0_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
          "img-src 'self' blob: data:; connect-src 'self' https://clck.ru; form-action 'self'; base-uri 'none'; "
          "frame-ancestors 'self'")
L0_FILES = {"l0.css": "text/css", "l0-site.css": "text/css", "l0.js": "text/javascript",
            "l0-site.js": "text/javascript", "xlsx.full.min.js": "text/javascript"}
FONTS = {f"m-{s}-{w}.woff2" for s in ("latin", "cyrillic") for w in (400, 600, 700)}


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
    return request.get("who") is not None


def person(request: web.Request) -> access.Person:
    found = request["who"]
    assert isinstance(found, access.Person)
    return found


# What a path needs (D-WEB-11): the sections, one of them is enough; () - any login; None - admin or dev. The first
# match counts; a path that is in neither list is closed for everybody but admin and dev.
L0_SECTIONS = ("tickets", "templates", "kassas", "database", "afterburner")
PUBLIC = ("/style.css", "/fraktur.woff2", "/fonts/", "/night.webp", "/night-clear.webp", "/login", "/login.js",
          "/api/login/",
          "/logout", "/autocash/web")
NEEDS: tuple[tuple[str, tuple[str, ...] | None], ...] = (
    ("/api/board", ("rucash",)), ("/api/content", ("content",)), ("/content.js", ("content",)),
    ("/editor.js", ("content",)), ("/l0/", L0_SECTIONS), ("/api/l0", L0_SECTIONS),
    ("/api/accounts", ("accounts",)), ("/api/account", ("accounts",)), ("/accounts.js", ("accounts",)),
    ("/api/support", ("support",)), ("/support.js", ("support",)),
    ("/api/failcheck", ("support",)), ("/failcheck.js", ("support",)),
    ("/api/switches", ("switches",)), ("/api/switch", ("switches",)),
    ("/api/changelog", ("changelog",)), ("/changelog.js", ("changelog",)),
    ("/api/command", ("commands",)), ("/command.js", ("commands",)),
    ("/app.js", ()), ("/odometer.js", ()), ("/api/sync", ()))


def may(who: access.Person, path: str) -> bool:
    needs = next((n for prefix, n in NEEDS if path.startswith(prefix)), None)
    return who.boss if needs is None else not needs or bool(who.open & set(needs))


@web.middleware
async def door(request: web.Request, handler: Any) -> web.StreamResponse:
    """Who is it and may he: by the password (auth.py) or, while `/web tg` is on, by Telegram (logins.py)."""
    logins, token = request.app[LOGINS], request.cookies.get(COOKIE)
    path = request.path
    public = path == "/" or any(path.startswith(p) for p in PUBLIC)
    try:
        if logins is not None and logins.on():
            request.app[GUARD].forget()  # the sessions by the password do not come back (D-WEB-11)
            who_is = await logins.person(token)
        else:
            guard = request.app[GUARD]
            who_is = access.Person(None, guard.login, "dev", access.ALL) if guard.valid(token) else None
    except (asyncpg.PostgresError, OSError, access.AccessError) as exc:
        log.warning("login: %s", type(exc).__name__)
        if public and path != "/" and not path.startswith("/autocash/web"):
            who_is = None
        elif public:
            return web.Response(status=503, text="База недоступна, обновите страницу позже")
        else:
            return web.json_response({"error": "База недоступна, повторите позже"}, status=503)
    request["who"] = who_is
    if who_is is not None and who_is.tg_id is not None:
        WHO.set(who_is.tg_id)
    if not public:
        if who_is is None:
            return (web.json_response({"error": "login"}, status=401) if path.startswith("/api/")
                    else web.Response(status=401))
        if not may(who_is, path):
            return web.json_response({"error": "Нет доступа к разделу"}, status=403)
    response: web.StreamResponse = await handler(request)
    return response


def board_page(who_is: access.Person) -> str:
    """The page without the menu and the scripts of the closed sections."""
    text = page("board.html")
    for section in access.ALL - who_is.open:
        text = re.sub(rf'[ \t]*<button[^>]*data-page="{section}"[^>]*>[^<]*</button>\n', "", text)
    text = re.sub(r'<script src="([^"]+)"></script>\n', lambda m: m[0] if may(who_is, m[1]) else "", text)
    if "commands" not in who_is.open:
        text = re.sub(r'[ \t]*<input[^>]*id="search"[^>]*>\n', '  <span class="search"></span>\n', text)
    if "content" not in who_is.open:  # the settings are those of Content
        text = re.sub(r'[ \t]*<button[^>]*id="settings"[^>]*>[^<]*</button>\n', "", text)
    if not who_is.boss:
        text = re.sub(r'<div id="site-restart-box">.*?</div>\n', "", text, flags=re.DOTALL)
    names = " ".join(s for s in access.SECTIONS if s in who_is.open)
    return text.replace('<body class="shell">',
                        f'<body class="shell" data-open="{names}" data-boss="{int(who_is.boss)}">', 1)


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
        return web.Response(text=board_page(person(request)), content_type="text/html")
    if by_telegram(request):
        return web.Response(text=page("login_tg.html"), content_type="text/html")
    return login_page(200)


def by_telegram(request: web.Request) -> bool:
    logins = request.app[LOGINS]
    return logins is not None and bool(logins.on())


def login_call(work: Any) -> Any:
    """A step of the login by Telegram: JSON only, the cookie `ks_try` ties the code to the browser that asked."""
    async def handler(request: web.Request) -> web.StreamResponse:
        if not by_telegram(request):
            return web.json_response({"error": "Обновите страницу"}, status=409)
        body: Any = {}
        if request.method == "POST":
            if request.content_type != "application/json":
                return web.json_response({"error": "JSON"}, status=415)
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return web.json_response({"error": "JSON"}, status=400)
        browser = request.cookies.get(TRY) or ""
        fresh = not re.fullmatch(r"[\w-]{40,64}", browser)
        if fresh:
            browser = secrets.token_urlsafe(32)
        try:
            answer = await work(request.app[LOGINS], body, browser, who(request))
        except LoginError as exc:
            await asyncio.sleep(FAIL_DELAY_S)
            return web.json_response({"error": str(exc)}, status=exc.status)
        except (asyncpg.PostgresError, OSError) as exc:
            log.warning("login: %s", type(exc).__name__)
            return web.json_response({"error": "База недоступна, повторите позже"}, status=503)
        token = answer.pop("token", None)
        response = web.json_response({"state": "in"} if token else answer)
        if token:
            cookie(response, request, token, SESSION_SECONDS)
        if fresh:
            secure = request.headers.get("X-Forwarded-Proto", "").lower() == "https"
            response.set_cookie(TRY, browser, max_age=3600, path="/api/login", httponly=True, samesite="Strict",
                                secure=secure)
        return response

    return handler


async def login_start(logins: Any, body: Any, browser: str, ip: str) -> Any:
    return await logins.start(body.get("login"), browser, ip)


async def login_state(logins: Any, body: Any, browser: str, ip: str) -> Any:
    return await logins.state(browser)


async def login_code(logins: Any, body: Any, browser: str, ip: str) -> Any:
    return {"token": await logins.code(body.get("code"), browser, ip)}


async def access_table(request: web.Request) -> web.Response:
    """Accounts -> «Доступы»: only admin and dev (`door`)."""
    logins = request.app[LOGINS]
    try:
        if request.method == "GET":
            return web.json_response(await logins.table())
        if request.content_type != "application/json":
            return web.json_response({"error": "JSON"}, status=415)
        body = await request.json()
        if not isinstance(body, dict):
            raise access.AccessError("JSON")
        return web.json_response(await logins.allow(body, person(request), who(request)))
    except access.AccessError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except ValueError:
        return web.json_response({"error": "JSON"}, status=400)
    except asyncpg.UndefinedTableError:
        return web.json_response({"error": "Заработает после перезапуска Autocash"}, status=503)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("access: %s", type(exc).__name__)
        return web.json_response({"error": "Не записалось, повторите"}, status=503)


async def style(request: web.Request) -> web.Response:
    return web.Response(text=page("style.css"), content_type="text/css")


async def font(request: web.Request) -> web.Response:
    """The blackletter of the big number (KaTeX_Fraktur Bold, MIT: static/fraktur-LICENSE.txt); public like the CSS."""
    return web.Response(body=(STATIC / "fraktur-bold.woff2").read_bytes(), content_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=86400"})


async def montserrat(request: web.Request) -> web.Response:
    """The font of the design (Montserrat, OFL: static/fonts/montserrat-OFL.txt); public like the CSS."""
    name = request.match_info["name"]
    if name not in FONTS:
        raise web.HTTPNotFound()
    return web.Response(body=(STATIC / "fonts" / name).read_bytes(), content_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=604800"})


async def night(request: web.Request) -> web.Response:
    """The sky behind the empty field of the picture (Content): the stars of Van Gogh's «The Starry Night» (public
    domain), blurred, as a mask the theme gives its colour to; `night-clear` - the painting as it is (the button 🖼️)."""
    return web.Response(body=(STATIC / request.path[1:]).read_bytes(), content_type="image/webp",
                        headers={"Cache-Control": "public, max-age=604800"})


def packed(text: str, content_type: str, headers: dict[str, str] | None = None) -> web.Response:
    response = web.Response(text=text, content_type=content_type, headers=headers)
    response.enable_compression()
    return response


async def l0_page(request: web.Request) -> web.Response:
    if not signed_in(request):
        return web.Response(status=401)
    return packed(await asyncio.to_thread(request.app[L0].page), "text/html", {"Content-Security-Policy": L0_CSP})


async def l0_file(request: web.Request) -> web.Response:
    """The files of the tabs of Dmitry; `data.js` - his base, cards and templates. All behind the login."""
    if not signed_in(request):
        return web.Response(status=401)
    name = request.match_info["name"]
    if name == "data.js":
        try:
            return packed(await asyncio.to_thread(request.app[L0].script, person(request).open), "text/javascript")
        except (OSError, ValueError) as exc:
            log.warning("l0: the saved data are not read: %s", type(exc).__name__)
            return web.Response(status=500)
    if name not in L0_FILES:
        raise web.HTTPNotFound()
    text = await asyncio.to_thread(page, f"l0/{name}")
    keep = {"Cache-Control": "private, max-age=604800"} if name.startswith("xlsx") else None
    return packed(text, L0_FILES[name], keep)


async def l0_save(request: web.Request) -> web.Response:
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    if request.content_type != "application/json":
        return web.json_response({"error": "JSON"}, status=415)
    raw = bytearray()
    async for chunk in request.content.iter_chunked(65536):  # its own limit: the base is bigger than MAX_BODY
        raw += chunk
        if len(raw) > MAX_SAVE:
            return web.json_response({"error": "Больше 16 МБ: уберите крупные файлы из карточек"}, status=413)
    try:
        await asyncio.to_thread(lambda: request.app[L0].save(json.loads(raw), person(request).open))
    except SaveError as exc:
        return web.json_response({"error": str(exc)[:300]}, status=400)
    except ValueError:
        return web.json_response({"error": "JSON"}, status=400)
    except OSError as exc:
        log.warning("l0: %s", type(exc).__name__)
        return web.json_response({"error": "Не записалось, повторите"}, status=503)
    return web.json_response({"ok": True})


def content_call(work: Any, post: bool = True) -> Any:
    """A request of the tab Content: the login, JSON only for a change, the errors as text."""
    async def handler(request: web.Request) -> web.Response:
        if not signed_in(request):
            return web.json_response({"error": "login"}, status=401)
        body: Any = None
        if post:
            if request.content_type != "application/json":
                return web.json_response({"error": "JSON"}, status=415)
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return web.json_response({"error": "JSON"}, status=400)
        try:
            return web.json_response(await work(request, request.app[CONTENT], body))
        except ContentError as exc:
            return web.json_response({"error": str(exc)[:300]}, status=400)
        except (asyncpg.PostgresError, OSError) as exc:
            log.warning("content: %s", type(exc).__name__)
            return web.json_response({"error": "База недоступна, повторите позже"}, status=503)

    return handler


async def content_view(request: web.Request, data: Any, body: Any) -> Any:
    return await data.view()


async def content_text(request: web.Request, data: Any, body: Any) -> Any:
    found = await data.text(int(request.match_info["id"]))
    if found is None:
        raise ContentError("Этого текста в CBC уже нет")
    return found


async def content_texts(request: web.Request, data: Any, body: Any) -> Any:
    return await data.texts()


async def content_add_text(request: web.Request, data: Any, body: Any) -> Any:
    made = await data.add_text(body)
    log.info("content: text %s added from the site", made["id"])
    return made


async def content_target(request: web.Request, data: Any, body: Any) -> Any:
    made = await data.add_target(body)
    log.info("content: address %s added from the site", made["code"])  # never what was typed: a link is a secret
    return made


async def content_target_state(request: web.Request, data: Any, body: Any) -> Any:
    return await data.target_state(request.match_info["code"])


async def content_target_invite(request: web.Request, data: Any, body: Any) -> Any:
    return await data.target_invite(request.match_info["code"], body)


async def content_target_retry(request: web.Request, data: Any, body: Any) -> Any:
    return await data.target_retry(request.match_info["code"])


async def content_emoji(request: web.Request, data: Any, body: Any) -> Any:
    return await data.emoji()


async def content_emoji_state(request: web.Request, data: Any, body: Any) -> Any:
    return await data.emoji_state(request.query.get("since"))


def archive_pic(name: str) -> Path:
    return CBC_archive.pic_file(int(name))


def bank_file(find: Any, keep: bool = True) -> Any:
    """A file of CBC Bank, behind the login; `keep`: its name never gets another content, so the browser keeps it."""
    async def handler(request: web.Request) -> web.StreamResponse:
        if not signed_in(request):
            return web.Response(status=401)
        path = find(request.match_info["name"])
        if not await asyncio.to_thread(path.is_file):
            raise web.HTTPNotFound()
        kind = "image/webp" if path.suffix == ".webp" else "image/jpeg"
        return web.FileResponse(path, headers={
            "Content-Type": kind, "Cache-Control": "private, max-age=604800" if keep else "private, no-cache"})

    return handler


async def content_add_pic(request: web.Request) -> web.Response:
    """A picture of the page for the bank: the body is the JPG itself, `title` - its name (URL-encoded)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    if request.content_type != "image/jpeg":  # a page of another site cannot send this without asking us
        return web.json_response({"error": "JPG"}, status=415)
    data = bytearray()
    async for chunk in request.content.iter_chunked(65536):  # its own limit: a picture is bigger than MAX_BODY
        data += chunk
        if len(data) > MAX_UPLOAD:
            return web.json_response({"error": "Картинка слишком большая"}, status=413)
    try:
        made = await request.app[CONTENT].add_pic(bytes(data), request.query.get("title"))
    except ContentError as exc:
        return web.json_response({"error": str(exc)[:300]}, status=400)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("content: %s", type(exc).__name__)
        return web.json_response({"error": "Не записалось, повторите"}, status=503)
    log.info("content: picture %s added from the site", made["id"])
    return web.json_response(made)


async def content_pic_state(request: web.Request, data: Any, body: Any) -> Any:
    return await data.pic_state(request.match_info["name"])


async def content_send(request: web.Request, data: Any, body: Any) -> Any:
    since = datetime.now(UTC)
    made = await data.send(body)
    made = {**made, "check": await data.checked(made["runs"], since)}
    log.info("content: mailings %s from the site", [r["id"] for r in made["runs"]])
    return made


async def content_now(request: web.Request, data: Any, body: Any) -> Any:
    since = datetime.now(UTC)
    made = await data.send_now(body.get("token"))
    made = {**made, "check": await data.checked([made["now"]], since)}
    log.info("content: mailing %s goes now from the site", made["now"]["id"])
    return made


async def content_by_link(request: web.Request, data: Any, body: Any) -> Any:
    return await data.text_by_link(body.get("link"))


async def content_mailings(request: web.Request, data: Any, body: Any) -> Any:
    return await data.mailings()


async def content_edit(request: web.Request, data: Any, body: Any) -> Any:
    since = datetime.now(UTC)
    made = await data.edit(body)
    if not made.get("same"):
        made = {**made, "check": await data.checked(made["runs"], since)}
    log.info("content: mailing %s edited from the site: %s", body.get("id"), [r["id"] for r in made["runs"]])
    return made


async def content_cancel(request: web.Request, data: Any, body: Any) -> Any:
    return await data.cancel(body.get("ids"))


async def content_sending(request: web.Request, data: Any, body: Any) -> Any:
    if not isinstance(body.get("on"), bool):
        raise ContentError("on — true или false")
    await asyncio.to_thread(data.set_sending, body["on"])
    log.info("content: sending from the site %s", "on" if body["on"] else "off")
    return {"sending": body["on"]}


async def login_script(request: web.Request) -> web.Response:
    return web.Response(text=page("login.js"), content_type="text/javascript")


def script_of(name: str) -> Any:
    async def handler(request: web.Request) -> web.Response:
        if not signed_in(request):
            return web.Response(status=401)
        return web.Response(text=page(name), content_type="text/javascript")

    return handler


async def login(request: web.Request) -> web.StreamResponse:
    if by_telegram(request):
        return web.HTTPSeeOther("/")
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
    if by_telegram(request):
        try:
            await request.app[LOGINS].logout(request.cookies.get(COOKIE))
        except (asyncpg.PostgresError, OSError) as exc:
            log.warning("logout: %s", type(exc).__name__)
            return web.Response(status=503, text="Не получилось выйти: база недоступна, повторите")
    else:
        request.app[GUARD].logout(request.cookies.get(COOKIE))
    response = web.HTTPSeeOther("/")
    cookie(response, request, "", 0)
    return response


def parse_day(text: str | None, default: date) -> date:
    if not text:
        return default
    return date.fromisoformat(text)


def period_of(request: web.Request, today: date) -> tuple[date, date]:
    """`from` and `to` of a request, in order; no dates - today. ValueError: the text for the page."""
    try:
        start = parse_day(request.query.get("from"), today)
        end = parse_day(request.query.get("to"), start)
    except ValueError:
        raise ValueError("Даты — ГГГГ-ММ-ДД") from None
    if end < start:
        start, end = end, start
    if (end - start).days > MAX_DAYS:
        raise ValueError(f"Период не длиннее {MAX_DAYS} дней")
    return start, end


async def board(request: web.Request) -> web.Response:
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    data = request.app[DATA]
    tab = request.query.get("tab", "deposits")
    today = data.today_date()
    try:
        start, end = period_of(request, today)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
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
    if "role" in body and not person(request).boss:
        return web.json_response({"error": "Роли меняют только admin и dev"}, status=403)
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
        await asyncio.to_thread(request.app[ACCOUNTS].restart, f"сайт касс ({person(request).name}, {who(request)})")
    except OSError as exc:
        log.warning("restart: %s", type(exc).__name__)
        return web.json_response({"error": "Не записалось, повторите"}, status=503)
    return web.json_response(await asyncio.to_thread(request.app[ACCOUNTS].sync))


async def site_restart(request: web.Request) -> web.Response:
    """⚙ -> «Перезапустить сайт» (D-WEB-15): the process ends, the module web_site starts it again. GET - which process
    answers. Not in NEEDS, so `door` lets only admin and dev in."""
    if request.method == "POST":
        if request.content_type != "application/json":
            return web.json_response({"error": "JSON"}, status=415)
        again = request.app[AGAIN]
        if again is None:  # started by hand: nobody would start it again
            return web.json_response({"error": "Сайт запущен вручную, перезапустите его там же"}, status=409)
        log.warning("restart of the site asked (%s, %s)", person(request).name, who(request))
        asyncio.get_running_loop().call_later(ANSWER_S, again.set)
    return web.json_response({"run": RUN})


async def support(request: web.Request) -> web.Response:
    """The numbers of /endwork for a period and the one before it, by the day and the half-hour (D-WEB-13)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    data = request.app[SUPPORT]
    today = data.today_date()
    try:
        start, end = period_of(request, today)
        if end > today:
            raise ValueError("Дата позже сегодняшней")
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    try:
        body = {"from": start.isoformat(), "to": end.isoformat(), "today": today.isoformat(),
                **await data.view(start, end)}
        return packed(json.dumps(body, ensure_ascii=False), "application/json")
    except OverflowError:  # the year 1: there is no period before it
        return web.json_response({"error": "Слишком давняя дата"}, status=400)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("support: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторю позже"}, status=503)


def failcheck_call(work: Any) -> Any:
    """A request of Support -> Failcheck: JSON only for a change, the errors as text (D-WEB-16)."""
    async def handler(request: web.Request) -> web.StreamResponse:
        body: Any = None
        if request.method == "POST":
            if request.content_type != "application/json":
                return web.json_response({"error": "JSON"}, status=415)
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return web.json_response({"error": "JSON"}, status=400)
        try:
            answer = await work(request, request.app[FAILCHECK], body)
        except FailcheckError as exc:
            return web.json_response({"error": str(exc)}, status=exc.status)
        except (asyncpg.UndefinedColumnError, asyncpg.UndefinedTableError):  # the migration of Cashcard is not there
            return web.json_response({"error": "Заработает после перезапуска Autocash"}, status=503)
        except (asyncpg.PostgresError, OSError) as exc:
            log.warning("failcheck: %s", type(exc).__name__)
            return web.json_response({"error": "База недоступна, повторите позже"}, status=503)
        return web.Response(text=answer) if isinstance(answer, str) else web.json_response(answer)

    return handler


async def _failcheck_period(request: web.Request, data: Any) -> tuple[date, date, dict[str, Any]]:
    today = data.today_date()
    first = max(await data.first_day(), today - timedelta(days=MAX_DAYS))
    try:
        start, end = period_of(request, today) if "from" in request.query else (first, today)
        if end > today:
            raise ValueError("Дата позже сегодняшней")
        if start.year < 2000:
            raise ValueError("Слишком давняя дата")
    except ValueError as exc:
        raise FailcheckError(str(exc)) from exc
    return start, end, {"from": start.isoformat(), "to": end.isoformat(), "today": today.isoformat(),
                        "first": first.isoformat(), "at": datetime.now(MSK).strftime("%H:%M")}


async def failcheck_list(request: web.Request, data: Any, body: Any) -> Any:
    start, end, head = await _failcheck_period(request, data)
    return {**head, "can": person(request).role in data.roles, **await data.view(start, end)}


async def failcheck_stats(request: web.Request, data: Any, body: Any) -> Any:
    start, end, head = await _failcheck_period(request, data)
    return {**head, **await data.stats(start, end)}


async def failcheck_card(request: web.Request, data: Any, body: Any) -> Any:
    return {"can": person(request).role in data.roles, **await data.card(int(request.match_info["id"]))}


async def failcheck_act(request: web.Request, data: Any, body: Any) -> Any:
    return await data.act(int(request.match_info["id"]), body, person(request))


async def failcheck_stub(request: web.Request, data: Any, body: Any) -> Any:
    return await data.stub(int(request.match_info["id"]))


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
        done = await request.app[DATA].set_switch(name, on, person(request).name)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("switch: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторю позже"}, status=503)
    if not done:
        return web.json_response({"error": "Этот переключатель с сайта не меняется"}, status=409)
    log.info("switch %s -> %s from the site", name, "on" if on else "off")
    return web.json_response({"ok": True})


async def changelog(request: web.Request) -> web.Response:
    """«Что нового»: static/changelog.json, read every time - a new record needs no restart (D-WEB-8)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    try:
        days = json.loads(await asyncio.to_thread(page, "changelog.json"))
        days = sorted(({"date": str(d["date"]), "items": [{"title": str(i["title"]), "text": str(i["text"])}
                                                          for i in d["items"]]} for d in days),
                      key=lambda d: d["date"], reverse=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("changelog: %r", exc)
        return web.json_response({"error": "Список изменений не читается"}, status=503)
    return web.json_response({"days": days})


async def command_add(request: web.Request) -> web.Response:
    """A command from the search: JSON only, as every change; it is run by Autocash (D-WEB-10)."""
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    if request.content_type != "application/json":
        return web.json_response({"error": "JSON"}, status=415)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise CommandError("JSON")
        return web.json_response(await request.app[COMMANDS].add(body, person(request).name, person(request).tg_id))
    except ValueError as exc:  # CommandError too
        return web.json_response({"error": str(exc)[:300] if isinstance(exc, CommandError) else "JSON"}, status=400)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("command: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторите позже"}, status=503)


async def command_state(request: web.Request) -> web.Response:
    if not signed_in(request):
        return web.json_response({"error": "login"}, status=401)
    try:
        return web.json_response(await request.app[COMMANDS].state(request.match_info["token"]))
    except CommandError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except (asyncpg.PostgresError, OSError) as exc:
        log.warning("command: %s", type(exc).__name__)
        return web.json_response({"error": "База недоступна, повторите позже"}, status=503)


def make_app(guard: Guard, data: Any, accounts_data: Any = None, support_data: Any = None,
             l0_data: Any = None, content_data: Any = None, command_data: Any = None,
             login_data: Any = None, again: asyncio.Event | None = None, failcheck_data: Any = None) -> web.Application:
    app = web.Application(middlewares=[headers, door], client_max_size=MAX_BODY)
    app[GUARD] = guard
    app[DATA] = data
    app[ACCOUNTS] = accounts_data
    app[SUPPORT] = support_data
    app[FAILCHECK] = failcheck_data
    app[L0] = l0_data
    app[CONTENT] = content_data
    app[COMMANDS] = command_data
    app[LOGINS] = login_data
    app[AGAIN] = again
    app.router.add_get("/", index)
    app.router.add_get("/autocash/web", index)  # the pages have real addresses: /autocash/web/rucash/deposits, …
    app.router.add_get("/autocash/web/{tail:.*}", index)
    app.router.add_get("/style.css", style)
    app.router.add_get("/fraktur.woff2", font)
    app.router.add_get("/app.js", script_of("app.js"))
    app.router.add_get("/odometer.js", script_of("odometer.js"))
    app.router.add_get("/accounts.js", script_of("accounts.js"))
    app.router.add_get("/editor.js", script_of("editor.js"))
    app.router.add_get("/content.js", script_of("content.js"))
    app.router.add_get("/command.js", script_of("command.js"))
    app.router.add_post("/api/command", command_add)
    app.router.add_get(r"/api/command/{token:[\w-]{8,64}}", command_state)
    app.router.add_get("/changelog.js", script_of("changelog.js"))
    app.router.add_get("/support.js", script_of("support.js"))
    app.router.add_get("/failcheck.js", script_of("failcheck.js"))
    app.router.add_get("/api/failcheck", failcheck_call(failcheck_list))
    app.router.add_get("/api/failcheck/stats", failcheck_call(failcheck_stats))
    app.router.add_get(r"/api/failcheck/{id:\d{1,12}}", failcheck_call(failcheck_card))
    app.router.add_post(r"/api/failcheck/{id:\d{1,12}}", failcheck_call(failcheck_act))
    app.router.add_get(r"/api/failcheck/{id:\d{1,12}}/stub", failcheck_call(failcheck_stub))
    app.router.add_get("/api/changelog", changelog)
    app.router.add_get("/fonts/{name}", montserrat)
    app.router.add_get("/night.webp", night)
    app.router.add_get("/night-clear.webp", night)
    app.router.add_get("/l0/", l0_page)
    app.router.add_get("/l0/{name}", l0_file)
    app.router.add_post("/api/l0", l0_save)
    app.router.add_get("/api/content", content_call(content_view, post=False))
    app.router.add_get(r"/api/content/text/{id:\d{1,9}}", content_call(content_text, post=False))
    app.router.add_get("/api/content/texts", content_call(content_texts, post=False))
    app.router.add_post("/api/content/texts", content_call(content_add_text))
    app.router.add_post("/api/content/target", content_call(content_target))
    app.router.add_get(r"/api/content/target/{code:\w{1,40}}", content_call(content_target_state, post=False))
    app.router.add_post(r"/api/content/target/{code:\w{1,40}}/invite", content_call(content_target_invite))
    app.router.add_post(r"/api/content/target/{code:\w{1,40}}/retry", content_call(content_target_retry))
    app.router.add_get("/api/content/emoji", content_call(content_emoji, post=False))
    app.router.add_get("/api/content/emoji/state", content_call(content_emoji_state, post=False))
    app.router.add_get(r"/api/content/archive/{name:\d{1,18}}.jpg", bank_file(archive_pic, keep=False))
    app.router.add_get(r"/api/content/pic/{name:\d{1,9}-\d{1,12}\.jpg}", bank_file(CBC_contract.bank.find_pic))
    app.router.add_post("/api/content/pic", content_add_pic)
    app.router.add_get(r"/api/content/pic/{name:\d{1,9}-\d{1,12}\.jpg}/state",
                       content_call(content_pic_state, post=False))
    app.router.add_get(r"/api/content/emoji/{name:\d{1,20}}.webp", bank_file(CBC_contract.bank.emoji_file))
    app.router.add_post("/api/content/send", content_call(content_send))
    app.router.add_get("/api/content/mailings", content_call(content_mailings, post=False))
    app.router.add_post("/api/content/edit", content_call(content_edit))
    app.router.add_post("/api/content/now", content_call(content_now))
    app.router.add_post("/api/content/text", content_call(content_by_link))
    app.router.add_post("/api/content/cancel", content_call(content_cancel))
    app.router.add_post("/api/content/sending", content_call(content_sending))
    app.router.add_post("/login", login)
    app.router.add_get("/login.js", login_script)
    app.router.add_post("/api/login/start", login_call(login_start))
    app.router.add_get("/api/login/state", login_call(login_state))
    app.router.add_post("/api/login/code", login_call(login_code))
    app.router.add_get("/api/access", access_table)
    app.router.add_post("/api/access", access_table)
    app.router.add_post("/logout", logout)
    app.router.add_get("/api/board", board)
    app.router.add_get("/api/accounts", accounts)
    app.router.add_post("/api/account", change_account)
    app.router.add_get("/api/sync", sync)
    app.router.add_post("/api/restart", restart)
    app.router.add_get("/api/site/restart", site_restart)
    app.router.add_post("/api/site/restart", site_restart)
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


async def until_removed(flag: Path, again: asyncio.Event, every_s: float = 1.0) -> bool:
    """Returns when the file `flag` is gone (/web off removes it) - False, or a restart is asked - True."""
    while await asyncio.to_thread(flag.exists):
        try:
            await asyncio.wait_for(again.wait(), every_s)
            return True
        except TimeoutError:
            continue
    return False


async def main(port: int, flag: Path | None = None) -> None:
    pool = await asyncpg.create_pool(dsn(), min_size=1, max_size=3, init=read_only, command_timeout=60)
    data_dir = flag.parent if flag is not None else ROOT / "data"  # the folder --data of Autocash
    accounts_data = AccountsData(pool, data_dir, ROOT)
    guard = load_guard(sessions_file=data_dir / SESSIONS_FILE)  # the logins survive a restart (15 days)
    again = asyncio.Event() if flag is not None else None
    runner = web.AppRunner(make_app(guard, BoardData(pool), accounts_data, SupportData(pool, accounts_data),
                                    L0Data(data_dir), ContentData(pool, data_dir), CommandData(pool),
                                    LoginData(pool, data_dir), again, FailcheckData(pool)), access_log=log)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"kassa_site: http://127.0.0.1:{port}  (Ctrl+C - stop)", flush=True)
    if flag is None or again is None:
        await asyncio.Event().wait()
    else:
        asked = await until_removed(flag, again)
        print(f"kassa_site: stopped ({'a restart from the site' if asked else '/web off'})", flush=True)
    await runner.cleanup()
    await pool.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # server.py [port] [flag file: the site runs while it exists - that is how /web off stops it]
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8080, Path(sys.argv[2]) if len(sys.argv) > 2 else None))
