"""kassa_site: the tab Content - a mailing of CBC made on the site (D-WEB-6).

Nothing of CBC is repeated here: the text is composed, the run is made and taken off by `CBC_contract` (as in the
bot). The site only turns the choice of the page into schedules (`plan`):

    once + days of the week     a run per day, on the nearest such day with a time still to come
    once + dates                a run per date
    regular + days of the week  one run, a rule «cycle» of 7 days
    regular + dates             a run per number of the month, a rule «month» from the date chosen (a short month: its
                                last day, as CBC does)

A second press sends the same mailing now (`send_now`): a run of the current minute; a mailing made once is taken off in
the same transaction (the players get it one time), a regular one goes on.

The bank (D-WEB-12): a picture of the page is added to it (`add_pic`), «Актуал матч» is chosen as a series.

A text is added the same way (`add_text`, D-WEB-14), as /cbc addtext keeps it.

An address (D-WEB-14) is only written down here (`add_target`, `target_invite`, `target_retry`): the search, the entry
of an account and the rights are the work of CBC (D-CBC-28), the page asks for the state (`target_state`).

The list of the mailings (`mailings`, D-WEB-9) gives each one as a choice of the page: it is copied or edited there. An
edit (`edit`): the picture, the text and the links alone - the same mailing (`C.change`); its name, address or time - a
new one in the place of the old one, both in one transaction.

All the runs of one press are made in one transaction. Sending is off until it is turned on on the page (the file
`site_content.on` in the data folder): a mailing goes to real players.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg

from autocash.modules.combinator.CBC import CBC_archive
from autocash.modules.combinator.CBC import CBC_contract as C

TZ = "Europe/Moscow"
MSK = ZoneInfo(TZ)
FLAG = "site_content.on"
AUTHOR = 8201927395  # by the common password: the mailings are of the account of the customer (Dmitry)
WHO: ContextVar[int] = ContextVar("the person signed in", default=AUTHOR)  # set by the server for a request (D-WEB-11)
MAX_LABEL = 40  # the name of the button of a channel
MAX_UPLOAD = 12 * 1024 * 1024  # a picture from the page: it makes a JPG of 2560 px at most
OLD = "Заработает после перезапуска Autocash"
LISTED = 200  # the newest mailings in the list
BANK = 100  # the newest pictures and texts of CBC to choose from
MAX_TEXT, MAX_CAPTION = 4096, 1024
MAX_NAME = 60  # the name of a picture or a text of the bank
ADDING_OFF = "Добавление адресов выключено: его включает вкладка «Переключатели»"
MAX_TIMES, MAX_DATES = 48, 31
CHECK_WAIT_S = 12.0  # the page waits this long for the check of a mailing just made
CLOSE_S = 60  # a planned send this near is on its way already: it is not replaced by one of now
SAFE_INT = 2**53  # a bigger number (the id of a custom emoji) goes to the browser as a string
_CLOCK = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_CARD = re.compile(r"^(?:https?://)?t\.me/c/(\d{1,15})/(?:\d{1,9}/)?(\d{1,9})(?:\?\S*)?$", re.IGNORECASE)
_URL = re.compile(r"^(?:https?|tg)://[^\s<>\"]+$", re.IGNORECASE)


# A link written as it is (the page marks no such ones, Telegram does): the bank keeps `nullink` in its place
_BARE = re.compile(r"(?:https?://|tg://|www\.|(?<![\w./@-])(?:t|telegram)\.me/)[^\s<>\"]*[^\s<>\".,;:!?)\]»]",
                   re.IGNORECASE)


class ContentError(ValueError):
    """The choice is wrong: the text is the answer."""


def url_of(raw: Any) -> str:
    text = str(raw or "").strip()
    if text and "://" not in text:
        text = f"https://{text}"
    if len(text) > 2000 or not _URL.match(text) or (text.lower().startswith("http") and "." not in text):
        raise ContentError(f"Это не ссылка: {str(raw or '')[:60]}")
    return text


def entities_of(raw: Any, text: str) -> C.Entities:
    """The formatting from the page: of Telegram's kinds, inside the text; the links are links (`nullink` - the place
    of the link of the mailing, as CBC keeps it)."""
    if not isinstance(raw, list) or len(raw) > 200:
        raise ContentError("Оформление текста не прочитано")
    size, out = len(text.encode("utf-16-le")) // 2, []
    for item in raw:
        if not isinstance(item, dict) or not str(item.get("_", "")).startswith("MessageEntity"):
            raise ContentError("Оформление текста не прочитано")
        e = dict(item)
        if type(e.get("offset")) is not int or type(e.get("length")) is not int \
                or e["offset"] < 0 or e["length"] < 1 or e["offset"] + e["length"] > size:
            raise ContentError("Оформление не совпадает с текстом")
        if e["_"] == C.TEXT_URL and e.get("url") != C.NULLINK:
            e["url"] = url_of(e.get("url"))
        if isinstance(e.get("document_id"), str) and e["document_id"].isdigit():
            e["document_id"] = int(e["document_id"])
        out.append(e)
    return out


def bare_links(text: str, entities: C.Entities) -> C.Entities:
    """The entities with those of the links written as they are."""
    taken = [(e["offset"], e["offset"] + e["length"]) for e in entities if e["_"] in (C.TEXT_URL, C.URL)]
    found = []
    for m in _BARE.finditer(text):
        start = len(text[:m.start()].encode("utf-16-le")) // 2
        size = len(m.group(0).encode("utf-16-le")) // 2
        if all(start + size <= a or start >= b for a, b in taken):
            found.append({"_": C.URL, "offset": start, "length": size})
    return [*entities, *found]


def address_of(a: C.Address) -> dict[str, Any]:
    """An address for the page. `button`: a post there has one (a channel only)."""
    group = a.what == "группа"
    return {"code": a.code, "title": a.title, "kind": a.kind, "address": a.address, "group": group,
            "what": a.what or ("бот" if a.kind == "bot" else "канал"), "button": a.kind == "channel" and not group,
            "ready": a.status == "ok", "status": a.status, "error": a.error, "need": a.need, "site": a.site}


def for_page(entities: C.Entities) -> C.Entities:
    return [{k: str(v) if type(v) is int and abs(v) >= SAFE_INT else v for k, v in e.items()} for e in entities]


def button_of(body: dict[str, Any]) -> tuple[str, str]:
    """The name and the colour of the button of a channel; not said - as it always was."""
    text = " ".join(str(body.get("label") or C.BUTTON).split())
    color = body.get("color") or C.COLORS[0]
    if len(text) > MAX_LABEL:
        raise ContentError(f"Название кнопки длиннее {MAX_LABEL} символов")
    if color not in C.COLORS:
        raise ContentError("Нет такого цвета кнопки")
    return text, color


def series_of(body: dict[str, Any]) -> str | None:
    """«Актуал матч» chosen in the bank: the picture is taken at every send, by its day."""
    series = body.get("series")
    if series and series not in C.design.SERIES:
        raise ContentError("Нет такой серии «Актуал матч»")
    return series or None


def _list(body: dict[str, Any], key: str, most: int) -> list[Any]:
    value = body.get(key) or []
    if not isinstance(value, list) or len(value) > most:
        raise ContentError("Дни и время не прочитаны")
    return value


def plan(body: dict[str, Any], now: datetime) -> list[C.Schedule]:
    """The schedules of the runs, in the order of their dates."""
    times = sorted({str(t) for t in _list(body, "times", MAX_TIMES)})
    days = sorted(set(_list(body, "days", 7)))
    if not times:
        raise ContentError("Выберите время")
    if not all(_CLOCK.match(t) for t in times) or not all(type(d) is int and 0 <= d <= 6 for d in days):
        raise ContentError("Дни и время не прочитаны")
    try:
        dates = sorted({date.fromisoformat(str(d)) for d in _list(body, "dates", MAX_DATES)})
    except ValueError as exc:
        raise ContentError("Нет такой даты") from exc
    if bool(days) == bool(dates):
        raise ContentError("Выберите день или дату")
    mode, clocks = body.get("mode"), tuple(times)
    if mode not in ("once", "regular"):
        raise ContentError("Однократно или регулярно")
    local = now.astimezone(MSK)
    today = local.date()
    if dates and dates[0] < today:
        raise ContentError(f"Дата {dates[0]:%d.%m.%Y} уже прошла")
    if mode == "once":
        if days:
            left = any(datetime.combine(today, time.fromisoformat(t), MSK) > local for t in times)
            first = today if left else today + timedelta(days=1)
            dates = sorted(first + timedelta(days=(d - first.weekday()) % 7) for d in days)
        return [C.Schedule("once", clocks, on=d) for d in dates]
    if days:
        spec = {"k": "cycle", "days": 7, "on": days, "week": True}
        return [C.Schedule("rule", clocks, rule=C.rule.build(spec, clocks, now, TZ))]
    numbers: dict[int, date] = {}
    for d in dates:
        numbers.setdefault(d.day, d)
    if sum(n > 28 for n in numbers) > 1:
        raise ContentError("29, 30 и 31 вместе нельзя: в коротком месяце они придутся на один день")
    return [C.Schedule("rule", clocks, rule={"k": "month", "m": 1, "start": d.isoformat()})
            for _, d in sorted(numbers.items())]


def form_of(schedule: C.Schedule) -> dict[str, Any] | None:
    """The schedule as the choice of the page; None - the page has no such one (made in the bot: «every 20 days»)."""
    out: dict[str, Any] = {"mode": "regular", "days": [], "dates": [], "times": sorted(schedule.clock)}
    rule = schedule.rule or {}
    if schedule.kind == "once" and schedule.on is not None:
        return {**out, "mode": "once", "dates": [schedule.on.isoformat()]}
    if schedule.kind == "daily":
        return {**out, "days": list(range(7))}
    if schedule.kind == "weekly" and schedule.day is not None:
        return {**out, "days": [schedule.day]}
    if schedule.kind == "rule" and schedule.clock:
        if rule.get("k") == "cycle" and rule.get("days") == 7 and rule.get("week") and rule.get("on"):
            return {**out, "days": sorted(rule["on"])}
        if rule.get("k") == "month" and rule.get("m") == 1 and rule.get("start"):
            return {**out, "dates": [rule["start"]]}
    return None


def words_of(schedule: C.Schedule) -> str:
    form = form_of(schedule)
    if form is not None and len(form["days"]) == 7:
        return f"каждый день, в {', '.join(form['times'])}"
    return schedule.describe()


def names_of(raw: Any, schedules: list[C.Schedule]) -> list[str | None]:
    """The name of each run; several runs of one press get their dates: «Акция (25.12)», «Акция (15-е)»."""
    if not str(raw or "").strip():
        return [None] * len(schedules)
    name, why = C.mailings.name_of(str(raw))
    if name is None:
        raise ContentError(why)
    if len(schedules) == 1:
        return [name]
    marks = [f"{s.on:%d.%m}" if s.on else f"{date.fromisoformat((s.rule or {})['start']).day}-е" for s in schedules]
    twice = Counter(marks)
    out: list[str | None] = []
    for s, mark in zip(schedules, marks, strict=True):
        full = f"{name} ({mark if twice[mark] == 1 or s.on is None else f'{s.on:%d.%m.%Y}'})"
        if len(full) > C.mailings.NAME_MAX:
            raise ContentError(f"Название с датой длиннее {C.mailings.NAME_MAX} символов: сократите его")
        out.append(full)
    return out


class _One:
    """One connection in the place of a pool: `create` of CBC opens its transaction inside ours."""

    def __init__(self, con: Any) -> None:
        self.con = con

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        yield self.con


class _Safe(_One):
    """The same for one query: a number taken meanwhile spoils its savepoint, not the whole transaction."""

    async def fetchval(self, *args: Any) -> Any:
        async with self.con.transaction():
            return await self.con.fetchval(*args)


class ContentData:
    def __init__(self, pool: Any, data_dir: Path) -> None:
        self.pool = pool
        self.flag = data_dir / FLAG
        self.lock = asyncio.Lock()
        self.made: dict[str, dict[str, Any]] = {}  # the token of a press -> its answer: a repeat makes nothing new
        self.added: dict[str, dict[str, Any]] = {}  # the same for the texts put into the bank
        self.asked: dict[str, dict[str, Any]] = {}  # the token -> the choice, for a send of now

    def sending(self) -> bool:
        return self.flag.exists()

    def set_sending(self, on: bool) -> None:
        if on:
            self.flag.write_text("on", "utf-8")
        else:
            self.flag.unlink(missing_ok=True)

    async def view(self) -> dict[str, Any]:
        targets, pics = await C.addresses(self.pool), await C.pics(self.pool, BANK)
        since = datetime.now(MSK).date()
        matches = await C.matches(self.pool, since)
        files = await asyncio.to_thread(self._files, [*pics, *(p for days in matches.values() for _, p in days)])
        adding = await self._adding()
        return {"targets": [address_of(t) for t in targets],
                "adding": {"on": bool(adding), "why": OLD if adding is None else "" if adding else ADDING_OFF},
                "pics": [{"id": p.id, "title": p.title or f"🖼️ Пикча №{p.id}", "url": files.get(p.id)} for p in pics],
                "matches": [{"series": s, "title": C.design.title(s),
                             "days": [{"date": d.isoformat(), "url": files.get(p.id)} for d, p in days]}
                            for s, days in matches.items()],
                "sending": self.sending(), "now": datetime.now(MSK).strftime("%Y-%m-%dT%H:%M:%S")}

    @staticmethod
    def _files(pics: list[C.Item]) -> dict[int, str]:
        """The pictures that are in CBC Bank already (Autocash copies them there): their addresses."""
        names = {p.id: C.bank.pic_name(p.id, p.made) for p in pics if p.made is not None}
        return {i: f"/api/content/pic/{name}" for i, name in names.items() if C.bank.find_pic(name).exists()}

    async def add_pic(self, data: bytes, title: Any) -> dict[str, Any]:
        """A picture of the page goes to the bank: the file waits for CBC, which makes its card in cbcdb."""
        name = " ".join(str(title or "").split())[:MAX_NAME] or "Пикча с сайта"
        try:
            made = await asyncio.to_thread(C.bank.jpeg, data)
        except (OSError, ValueError) as exc:
            raise ContentError("Картинка не прочитана или слишком вытянутая") from exc
        for attempt in range(5):
            try:
                async with self.pool.acquire() as con, con.transaction():
                    await con.execute("SET TRANSACTION READ WRITE")
                    pic_id, moment = await C.add_upload(con, author=WHO.get(), title=name)
                    file = C.bank.pic_name(pic_id, moment)
                    await asyncio.to_thread(C.bank.save_upload, file, made)
                return {"id": pic_id, "title": name, "url": f"/api/content/pic/{file}"}
            except asyncpg.UniqueViolationError:  # the number was taken meanwhile
                if attempt == 4:
                    raise
            except asyncpg.UndefinedColumnError as exc:
                raise ContentError(OLD) from exc
        raise AssertionError("unreachable")

    async def add_text(self, body: dict[str, Any]) -> dict[str, Any]:
        """A text of the page goes to the bank, its links become `nullink`; CBC makes its card in cbcdb. A repeat of
        the same press (`token`) adds nothing more."""
        token = str(body.get("token") or "")
        if not re.fullmatch(r"[\w-]{8,64}", token):
            raise ContentError("Обновите страницу")
        plain = str(body.get("text") or "").replace("\r\n", "\n")
        if not plain.strip():
            raise ContentError("Введите текст")
        if len(plain.encode("utf-16-le")) // 2 > MAX_TEXT:
            raise ContentError(f"Текст длиннее {MAX_TEXT} символов")
        entities = bare_links(plain, entities_of(body.get("entities") or [], plain))
        title = " ".join(str(body.get("title") or "").split())[:MAX_NAME] or None
        async with self.lock:
            if token in self.added:
                return self.added[token]
            async with self.pool.acquire() as con, con.transaction():
                await con.execute("SET TRANSACTION READ WRITE")
                text_id = await C.add_text(_Safe(con), author=WHO.get(), plain=plain, entities=entities, chat=0, msg=0,
                                           title=title)
                kept = None if text_id is None else await C.text(con, text_id)
            if text_id is None or kept is None:
                raise ContentError("Введите текст")
            answer = {"id": text_id, "title": title or "", "plain": kept[0], "entities": for_page(kept[1])}
            self.added[token] = answer
            while len(self.added) > 200:
                self.added.pop(next(iter(self.added)))
            return answer

    # ---- the addresses (D-WEB-14)
    async def _adding(self) -> bool | None:
        """Is the adding of addresses turned on; None - Autocash is not restarted after the update."""
        on = await self.pool.fetchval("SELECT is_on FROM switches WHERE name = $1", C.ADDRESS_SWITCH)
        return None if on is None else bool(on)

    async def _write_target(self, work: Any) -> Any:
        """A change of an address in a transaction of its own; refused while the switch is off."""
        adding = await self._adding()
        if not adding:
            raise ContentError(OLD if adding is None else ADDING_OFF)
        for attempt in range(5):
            try:
                async with self.pool.acquire() as con, con.transaction():
                    await con.execute("SET TRANSACTION READ WRITE")
                    return await work(con)
            except C.AddressError as exc:
                raise ContentError(str(exc)) from exc
            except (asyncpg.UniqueViolationError, asyncpg.InFailedSQLTransactionError):
                if attempt == 4:  # the code was taken by the bot meanwhile
                    raise
        raise AssertionError("unreachable")

    async def add_target(self, body: dict[str, Any]) -> dict[str, Any]:
        text = str(body.get("address") or "")[:300]
        code = await self._write_target(lambda con: C.add_address(con, author=WHO.get(), text=text))
        return await self.target_state(code)

    async def target_invite(self, code: str, body: dict[str, Any]) -> dict[str, Any]:
        text = str(body.get("link") or "")[:300]
        await self._write_target(lambda con: C.address_invite(con, code, text))
        return await self.target_state(code)

    async def target_retry(self, code: str) -> dict[str, Any]:
        await self._write_target(lambda con: C.address_retry(con, code))
        return await self.target_state(code)

    async def target_state(self, code: str) -> dict[str, Any]:
        found = await C.address(self.pool, code)
        if found is None:
            raise ContentError("Этого адреса уже нет")
        return address_of(found)

    async def pic_state(self, name: str) -> dict[str, Any]:
        """Of a picture just added: «wait» - its card is on its way, «ready», «failed» - Telegram did not take it."""
        pic_id = int(name.split("-")[0])
        row = await self.pool.fetchrow("SELECT created_at, card_msg FROM cbc.pics WHERE id = $1", pic_id)
        if row is None or C.bank.pic_name(pic_id, row["created_at"]) != name:
            return {"state": "failed"}
        return {"state": "wait" if row["card_msg"] is None else "ready"}

    async def texts(self) -> dict[str, Any]:
        """The bank of the texts: whole, the newest first."""
        return {"texts": [{"id": t.id, "title": t.title or "", "plain": t.plain, "entities": for_page(t.entities)}
                          for t in await C.full_texts(self.pool, BANK)]}

    async def emoji(self) -> dict[str, Any]:
        """The custom emoji of CBC Bank: {document_id: {alt, mono}} and the sets, only with what has a picture."""
        index = await asyncio.to_thread(C.bank.emoji_index)
        whole = {s["id"]: s for s in [*index["asked"], *index["sets"]]}.values()  # a set may be in both: one time
        sets = [{"title": s["title"], "emoji": [i for i in s["emoji"] if i in index["emoji"]]} for s in whole]
        return {"emoji": {i: {"alt": e["alt"], "mono": e["mono"]} for i, e in index["emoji"].items()},
                "sets": [s for s in sets if s["emoji"]]}

    async def emoji_state(self, since: Any) -> dict[str, Any]:
        """The emoji sent to «Добавить источник»: are they still read, what is done since the moment the page knows."""
        try:
            moment = datetime.fromisoformat(str(since)) if since else None
            if moment is not None and moment.tzinfo is None:
                raise ValueError(since)
        except ValueError as exc:
            raise ContentError("Обновите страницу") from exc
        try:
            found = await C.emoji_asked(self.pool, moment)
        except asyncpg.UndefinedTableError:  # Autocash was not restarted after the update
            return {"waiting": 0, "done": None, "got": 0, "total": 0}
        return {"waiting": found.waiting, "done": found.done_at.isoformat() if found.done_at else None,
                "got": found.got, "total": found.total}

    async def mailings(self) -> dict[str, Any]:
        """The list: every mailing with all it is made of, as the page keeps its choice."""
        found = await C.mailings_of(self.pool, LISTED)
        files = await asyncio.to_thread(self._files, [C.Item(m.pic_id, "", None, m.pic_made) for m in found
                                                      if m.pic_id is not None and m.pic_made is not None])
        kept = await asyncio.to_thread(lambda: {m.run_id for m in found if CBC_archive.pic_file(m.run_id).exists()})
        out = []
        for m in found:
            plain, entities = m.text()
            pic = None
            if m.pic_id is not None and m.pic_made is not None:
                pic = {"id": m.pic_id, "title": m.pic_title or f"🖼️ Пикча №{m.pic_id}", "url": files.get(m.pic_id)}
            out.append({"id": m.run_id, "name": m.name or "", "target": m.target, "title": m.title,
                        "words": words_of(m.schedule),
                        "at": m.run_at.astimezone(MSK).strftime("%d.%m.%Y %H:%M") if m.run_at else "",
                        "state": m.state, "live": m.live, "paused": m.live and m.paused, "text": plain,
                        "entities": for_page(entities), "link": m.button_url or "", "label": m.button_text or C.BUTTON,
                        "color": m.button_color or C.COLORS[0], "pic": pic, "series": m.pic_src,
                        "lost": m.pic_id is not None and pic is None,
                        "kept": f"/api/content/archive/{m.run_id}.jpg" if m.run_id in kept else None,
                        "form": form_of(m.schedule)})
        return {"mailings": out}

    async def text(self, text_id: int) -> dict[str, Any] | None:
        found = await C.text(self.pool, text_id)
        return None if found is None else {"plain": found[0], "entities": for_page(found[1])}

    async def text_by_link(self, link: Any) -> dict[str, Any]:
        """A text of CBC by the link to its card (or the note under it) in the group cbcdb: t.me/c/<group>/<message>."""
        found = _CARD.match(str(link or "").strip())
        text_id = None if found is None else await self.pool.fetchval(
            "SELECT id FROM cbc.texts WHERE card_chat = $1 AND (card_msg = $2 OR info_msg = $2)",
            int(f"-100{found.group(1)}"), int(found.group(2)))
        text = None if text_id is None else await self.text(int(text_id))
        if text is None:
            raise ContentError("Такого текста в cbc database нет")
        return text

    async def send(self, body: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
        token = str(body.get("token") or "")
        if not re.fullmatch(r"[\w-]{8,64}", token):
            raise ContentError("Обновите страницу")
        async with self.lock:
            if token in self.made:
                return self.made[token]
            if not self.sending():
                raise ContentError("Отправка с сайта выключена")
            answer = await self._create(body, now or datetime.now(UTC))
            self.made[token], self.asked[token] = answer, dict(body)
            while len(self.made) > 200:
                old = next(iter(self.made))
                self.made.pop(old)
                self.asked.pop(old, None)
            return answer

    async def send_now(self, token: Any, now: datetime | None = None) -> dict[str, Any]:
        """The second press: the mailing of `token` goes now; a repeat of it sends nothing more."""
        async with self.lock:
            answer = self.made.get(str(token or ""))
            if answer is None:
                raise ContentError("Сайт перезапускался: соберите рассылку заново")
            if "now" in answer:
                return answer
            if not self.sending():
                raise ContentError("Отправка с сайта выключена")
            body, at = self.asked[str(token)], now or datetime.now(UTC)
            local = at.astimezone(MSK)
            series = series_of(body)
            if series is not None and (await C.design.of_day(self.pool, series, local.date()) or {}).get(
                    "card_msg") is None:
                raise ContentError(f"Пикчи «{C.design.title(series)}» на {local:%d.%m} ещё нет")
            schedule = C.Schedule("once", (local.strftime("%H:%M"),), on=local.date())
            instead = [int(r["id"]) for r in answer["runs"]] if body.get("mode") == "once" else []
            answer["now"] = (await self._create(body, at, [schedule], instead))["runs"][0]
            return answer

    async def checked(self, runs: list[dict[str, Any]], since: datetime) -> dict[str, Any]:
        """What the check of CBC (the rights in the channel, FloodWait; D-CBC-27) says of the runs just made: ok true -
        may go, false - may not and why, null - no answer in CHECK_WAIT_S."""
        ids = [int(r["id"]) for r in runs]
        until = asyncio.get_running_loop().time() + CHECK_WAIT_S
        while True:
            try:
                rows = await self.pool.fetch("SELECT id, checked_at >= $2 AS done, check_error FROM cbc.runs "
                                             "WHERE id = ANY($1::bigint[])", ids, since)
            except asyncpg.UndefinedColumnError:  # Autocash is not restarted yet
                return {"ok": None, "error": None}
            bad = next((r["check_error"] for r in rows if r["done"] and r["check_error"]), None)
            if bad is not None:
                return {"ok": False, "error": bad}
            if rows and all(r["done"] for r in rows):
                return {"ok": True, "error": None}
            if asyncio.get_running_loop().time() >= until:
                return {"ok": None, "error": None}
            await asyncio.sleep(0.3)

    async def _instead(self, con: Any, ids: list[int], now: datetime) -> None:
        """Takes the planned runs off: a send of now goes in their place."""
        rows = await con.fetch("SELECT run_at, closed OR cancel_req IS NOT NULL OR state IN ('done', 'failed', "
                               "'cancelled') AS over FROM cbc.runs WHERE id = ANY($1::bigint[])", ids)
        if all(r["over"] for r in rows):
            raise ContentError("Рассылка уже ушла или отменена — соберите новую")
        if any(not r["over"] and (r["run_at"] - now).total_seconds() < CLOSE_S for r in rows):
            raise ContentError("Рассылка уже уходит по плану")
        for run_id in ids:
            await C.cancel(con, run_id, WHO.get())

    async def edit(self, body: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
        """A mailing of the list, edited on the page. `keep` names what was not touched («when», «pic»): it stays as it
        is even when the page cannot show it (a regularity of the bot, «Актуал матч»)."""
        token, at = str(body.get("token") or ""), now or datetime.now(UTC)
        run_id, keep = body.get("id"), body.get("keep") or []
        if not re.fullmatch(r"[\w-]{8,64}", token) or type(run_id) is not int or not isinstance(keep, list):
            raise ContentError("Обновите страницу")
        async with self.lock:
            if token in self.made:
                return self.made[token]
            if not self.sending():
                raise ContentError("Отправка с сайта выключена")
            found = await C.mailings_of(self.pool, 1, run_id)
            if not found or not found[0].live:
                raise ContentError("Рассылка уже завершена или отменена")
            old = found[0]
            if not old.paused and old.run_at is not None and (old.run_at - at).total_seconds() < CLOSE_S:
                raise ContentError("Рассылка уже уходит: подождите минуту")
            series = old.pic_src if "pic" in keep else series_of(body)
            name = " ".join(str(body.get("name") or "").split())
            if "when" in keep and name == (old.name or "") and body.get("target") == old.target:
                _tgt, composed, pic = await self._checked(body, series)
                async with self.pool.acquire() as con, con.transaction():
                    await con.execute("SET TRANSACTION READ WRITE")
                    if not await C.change(_One(con), run_id, author=WHO.get(), bot_id=0, composed=composed, pic=None,
                                          pic_id=pic, pic_src=series):
                        raise ContentError("Рассылка уже завершена или отменена")
                when = old.run_at.astimezone(MSK).strftime("%d.%m.%Y %H:%M") if old.run_at else ""
                answer = {"runs": [{"id": run_id, "at": when}], "same": True}
            else:
                if old.paused:
                    raise ContentError("Рассылка на паузе: сейчас можно менять только пикчу, текст и ссылки")
                # from the next minute: a send of this one that has just gone is not repeated by the new mailing
                answer = await self._create(body, at + timedelta(minutes=1),
                                            [old.schedule] if "when" in keep else None, [run_id], series, moved=True)
            self.made[token] = answer
            return answer

    async def _checked(self, body: dict[str, Any], series: str | None) -> tuple[C.Target, C.Composed, int | None]:
        """The address, the text with its links and the picture of the choice."""
        plain = str(body.get("text") or "").replace("\r\n", "\n")
        entities = entities_of(body.get("entities") or [], plain)
        pic = None if series else body.get("pic")
        if pic is not None and type(pic) is not int:
            raise ContentError("🖼️ Пикча не прочитана")
        if not plain.strip() and pic is None and not series:
            raise ContentError("Добавьте текст или 🖼️ пикчу")
        tgt = await C.target(self.pool, str(body.get("target") or ""))
        if tgt is None or not tgt.ready:
            raise ContentError("Выберите, куда отправить")
        if pic is not None and await C.pic_card(self.pool, pic) is None:
            raise ContentError("Этой 🖼️ пикчи в CBC уже нет")
        composed = C.compose(tgt, plain, entities, url_of(body["link"]) if body.get("link") else None)
        if composed.button_url is not None:
            composed = replace(composed, button_text=button_of(body)[0], button_color=button_of(body)[1])
        if not C.link_has_place(composed):
            raise ContentError("Ссылке нет места: в тексте для бота и группы нужно слово «Участвовать»")
        most = MAX_CAPTION if pic is not None or series else MAX_TEXT
        if len(composed.shown()[0].encode("utf-16-le")) // 2 > most:
            raise ContentError(f"Текст длиннее {most} символов")
        return tgt, composed, pic

    async def _create(self, body: dict[str, Any], now: datetime, schedules: list[C.Schedule] | None = None,
                      instead: list[int] | None = None, series: str | None = None,
                      moved: bool = False) -> dict[str, Any]:
        """`moved`: the mailing `instead` edited - a new one takes its place (else `schedules` is a send of now)."""
        now_too = schedules is not None and not moved
        schedules = schedules or plan(body, now)
        series = series or series_of(body)
        tgt, composed, pic = await self._checked(body, series)
        names = names_of(body.get("name"), schedules)
        runs = []
        async with self.pool.acquire() as con, con.transaction():
            await con.execute("SET TRANSACTION READ WRITE")
            if instead:
                await self._instead(con, instead, now)
            bot = await con.fetchval("SELECT account_id FROM accounts WHERE kind = 'bot' AND state = 'active' "
                                     "ORDER BY account_id LIMIT 1")
            if bot is None:
                raise ContentError("В пуле нет бота")
            for i, name in enumerate(names):  # after `_instead`: the name of a run taken off is free
                if name is not None and await C.mailings.named(con, name):
                    if not now_too:
                        raise ContentError(f"Рассылка «{name}» уже есть, введите другое название")
                    names[i] = None  # one more send of a regular mailing: the name is of the mailing that goes on
            for schedule, name in zip(schedules, names, strict=True):
                try:
                    made = await C.create(_One(con), author=WHO.get(), bot_id=int(bot), tgt=tgt, composed=composed,
                                          schedule=schedule, pic=None, pic_id=pic, now=now, tz=TZ,
                                          name=name, pic_src=series)
                except ValueError as exc:  # CommandError: the time is gone
                    raise ContentError(str(exc)[:200]) from exc
                runs.append({"id": made.run_id, "at": made.run_at.astimezone(MSK).strftime("%d.%m.%Y %H:%M")})
        return {"runs": runs}

    async def cancel(self, ids: Any) -> dict[str, Any]:
        if not isinstance(ids, list) or not 0 < len(ids) <= MAX_DATES or not all(type(i) is int for i in ids):
            raise ContentError("Номера рассылок не прочитаны")
        async with self.pool.acquire() as con, con.transaction():
            await con.execute("SET TRANSACTION READ WRITE")
            return {"states": {str(i): await C.cancel(con, i, WHO.get()) for i in ids}}
