"""CBC: pure parts - the command, the schedule of a run, links of a template (CBC_readme.md).

Texts are kept in Telegram's raw form: the plain text and its entities (Telethon entity dicts,
`{"_": "MessageEntityTextUrl", "offset": 0, "length": 6, "url": "..."}`). Offsets and lengths count UTF-16
units, as Telegram does: an emoji outside the BMP is two units. Every change of the text moves the entities
after it, so custom emoji and formatting stay where they were (D-CBC-3).

`/cbc <date> <time> <N>` (D-CBC-11): the date is once (15.07, 5.07, 5.07.27), weekly (mon / monday ... sun),
monthly (5.xx, Russian or Latin x, any case) or everyday; the time is hh:mm or a standard time stN
(standartN, standardN), set by `/cbc addtime N hh:mm, hh:mm`: each of its times is a send of that day.
"""

from __future__ import annotations

import calendar
import copy
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from autocash.modules.combinator.CBC import CBC_rule

NULLINK = "nullink"
TEXT_URL = "MessageEntityTextUrl"  # a word that is a link: the address is in `url`
URL = "MessageEntityUrl"  # a link written as is: the address is the text itself
CODE = "MessageEntityCode"  # monospace: a tap copies it whole
WORD = "УЧАСТВОВАТЬ"  # a template without links: this word becomes the link (D-CBC-11)
# Kinds of /cbc (D-CBC-9, D-CBC-11).
HELP = "help"
INFO = "info"  # /cbc info [topic]: the short instructions step by step (D-CBC-15)
HELP_WORDS = (HELP, "command", "com")  # /cbc command | com: the same list (customer, D-CBC-13)
AMP = "&"  # &a part& of a template becomes a link nullink, the & go (D-CBC-13)
ADDTEXT = "addtext"
TEXT_LIST = "text list"
TEXT = "text"  # /cbc text N: the whole template
DELTEXT = "deltext"
ADDTIME = "addtime"  # /cbc addtime N hh:mm, hh:mm: the standard time stN
ADDPIC = "addpic"  # the next picture of the author becomes picture №N (D-CBC-12)
PIC_LIST = "pic list"
DELPIC = "delpic"
TIME_LIST = "time list"
LIST = "list"  # the queue of sending
DEL = "del"  # /cbc del N: a run out of the queue
POST = "post"
WATCH = "watch"  # /cbc w <channel> <text> [pic] [day] <time> trg="word": a post with the word -> a send (D-CBC-14)
EMOJI = "emoji"  # /cbc emoji on | off: the sets of custom emoji of the accounts go to CBC Bank (D-CBC-23)
EDIT = "edit"  # /cbc edit on | off: the buttons of «Лист рассылок» in the bot (D-CBC-20)
SEND = "send"  # /cbc send N: a mailing of Content now, once more (D-CBC-21)
FLOW = "flow"  # /cbc 3.0 | 4.0: the flow of Content in the bot (D-CBC-18)
# What works in the base group cbcdb (D-CBC-12): texts and pictures, no sends, no times.
DB_KINDS = frozenset({HELP, INFO, ADDTEXT, ADDPIC, TEXT_LIST, TEXT, PIC_LIST, DELTEXT, DELPIC})
YES, NO = "да", "нет"
DISPLAY_NULLINK = "http://nullink"  # a link nullink as Telegram takes it in a card or /cbc text N
# Schedules of a post.
ONCE, WEEKLY, MONTHLY, DAILY = "once", "weekly", "monthly", "daily"
RULE = "rule"  # the regularity of a mailing of Content 4.0 (CBC_rule, D-CBC-18)

_HEAD = re.compile(r"^\s*/cbc(?:@\w+)?(?:\s+|$)", re.IGNORECASE)
_NUMBERED = re.compile(r"^(text|deltext|delpic|del|send)\s+#?(\d+)$")
_ADDTIME = re.compile(r"^addtime\s+#?(\d+)\s+(.+)$")
_ONCE = re.compile(r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{2}))?$")
_MONTHLY = re.compile(r"^(\d{1,2})\.[xх]{2}$")  # Latin x or Russian х (the text is lower-cased)
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_STD = re.compile(r"^(?:st|standart|standard)(\d+)$")
_NUMBER = re.compile(r"^#?(\d+)$")
_PIC = re.compile(r"^(?:pic)?#?(\d+)$")  # the picture of a post: 2, #2 or pic2
_TRG = re.compile(r"\btrg\s*=\s*(?:\"([^\"]+)\"|«([^»]+)»|“([^”]+)”|(\S+))", re.IGNORECASE)
_DELAY = re.compile(r"^(?:now|\+?(\d+)(m|h|м|ч))$")  # watcher: after the post, now / 30m / 2h
WEEKDAYS = {name: i for i, names in enumerate((
    ("mon", "monday"), ("tue", "tuesday"), ("wed", "wednesday"), ("thu", "thursday"), ("fri", "friday"),
    ("sat", "saturday"), ("sun", "sunday"))) for name in names}
EVERY_DAY = ("каждый пн", "каждый вт", "каждую ср", "каждый чт", "каждую пт", "каждую сб", "каждое вс")
USAGE = "формат: /cbc <дата> <время> <номер шаблона>; все команды: /cbc help"
TELEGRAM_LIMIT = 4096  # UTF-16 units of one message
FIRST_LINE = 40  # characters of a template in /cbc text list
SEARCH_DAYS = 400  # how far a schedule is searched for its next moment

HELP_TEXT = """CBC команды:
/cbc help · /cbc command · /cbc com
/cbc info
/cbc addtext
/cbc addpic
/cbc text list
/cbc text N
/cbc deltext N
/cbc pic list
/cbc delpic N
/cbc addtime N hh:mm, hh:mm
/cbc time list
/cbc дата время N [picN]
/cbc w канал N [picN] [день] время trg="слово"
/cbc list
/cbc del N
/cbc send N — отправить рассылку сейчас
/cbc 3.0 · /cbc 4.0
/cbc edit on · /cbc edit off
/cbc emoji on · /cbc emoji off
/cbc_start · /cbc_stop · /cbc_del имя или номер
/cbc_time_help

дата: 15.07 · 5.07.27 · mon…sun · 5.хх · everyday
время: hh:mm · stN · w: now · 30m · 2h"""

Entities = list[dict[str, Any]]


class CommandError(ValueError):
    """A mistake in /cbc: the text is the answer."""


@dataclass(frozen=True, slots=True)
class When:
    """The date part of a post: once (`on`; `year` None: the nearest), weekly / monthly (`day`: weekday 0..6 /
    day of the month), daily."""

    kind: str
    day: int | None = None
    on: date | None = None  # once: the date (with the year when given, else the current year)
    year_given: bool = True
    rule: dict[str, Any] | None = None  # RULE: the regularity (CBC_rule)


@dataclass(frozen=True, slots=True)
class Order:
    kind: str  # HELP | ADDTEXT | TEXT_LIST | TEXT | DELTEXT | ADDTIME | TIME_LIST | LIST | DEL | POST
    text_id: int | None = None  # post, text, deltext: the template
    run_id: int | None = None  # del, send: the run
    when: When | None = None  # post
    clock: tuple[str, ...] | None = None  # post: hh:mm; addtime: the times
    std: int | None = None  # post: the standard time stN; addtime: N
    pic_id: int | None = None  # post: the picture; delpic: the picture
    channel: str | None = None  # watch: the channel as written (@name, t.me/name, t.me/c/id, -100id)
    trigger: str | None = None  # watch: the word looked for in a new post
    delay_s: float | None = None  # watch: the send this long after the post (now: 0)
    topic: str | None = None  # info: the instruction asked for (None: the menu)


def clock_of(token: str) -> str:
    m = _CLOCK.match(token)
    if m is None or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise CommandError(f"нет такого времени: {token}")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _when(token: str, now: datetime, tz: str) -> When:
    if token == "everyday":
        return When(DAILY)
    if token in WEEKDAYS:
        return When(WEEKLY, day=WEEKDAYS[token])
    monthly = _MONTHLY.match(token)
    if monthly is not None:
        day = int(monthly.group(1))
        if not 1 <= day <= 31:
            raise CommandError(f"нет такого числа: {day}")
        return When(MONTHLY, day=day)
    once = _ONCE.match(token)
    if once is None:
        raise CommandError(USAGE)
    day, month = int(once.group(1)), int(once.group(2))
    year = 2000 + int(once.group(3)) if once.group(3) else now.astimezone(ZoneInfo(tz)).year
    try:
        return When(ONCE, on=date(year, month, day), year_given=once.group(3) is not None)
    except ValueError as exc:
        raise CommandError(f"нет такой даты: {token}") from exc


def parse(text: str, now: datetime, tz: str) -> Order:
    """A /cbc command (D-CBC-9, D-CBC-11). The moments of a post are found by `first_moment`."""
    head = _HEAD.match(text or "")
    if head is None:
        raise CommandError(USAGE)
    args = " ".join(text[head.end():].split())
    word = args.lower()
    if word == "" or word in HELP_WORDS:
        return Order(HELP)
    if word == INFO or word.startswith(f"{INFO} "):
        topic = word[len(INFO):].strip()
        if " " in topic:
            raise CommandError(USAGE)
        return Order(INFO, topic=topic or None)
    if word in ("3.0", "4.0", "4.0 on", "4.0 off"):  # on / off - as the card of the switch in logs names it
        return Order(FLOW, topic="3.0" if word in ("3.0", "4.0 off") else "4.0")
    if word in ("edit on", "edit off"):
        return Order(EDIT, topic=word.split(" ")[1])
    if word in ("emoji on", "emoji off"):
        return Order(EMOJI, topic=word.split(" ")[1])
    if word in (ADDTEXT, ADDPIC, TEXT_LIST, PIC_LIST, TIME_LIST, LIST):
        return Order(word)
    numbered = _NUMBERED.match(word)
    if numbered is not None:
        kind, number = numbered.group(1), int(numbered.group(2))
        if kind in (DEL, SEND):
            return Order(kind, run_id=number)
        return Order(kind, pic_id=number) if kind == DELPIC else Order(kind, text_id=number)
    addtime = _ADDTIME.match(word)
    if addtime is not None:
        clocks = tuple(sorted({clock_of(t) for t in re.split(r"[,\s]+", addtime.group(2)) if t}))
        if not clocks:
            raise CommandError("формат: /cbc addtime N hh:mm, hh:mm")
        return Order(ADDTIME, std=int(addtime.group(1)), clock=clocks)
    if parts_w := _watch_args(args):
        return _watch(parts_w, args)
    parts = word.split(" ")
    if len(parts) not in (3, 4) or _NUMBER.match(parts[2]) is None or (
            len(parts) == 4 and _PIC.match(parts[3]) is None):
        raise CommandError(USAGE)
    when = _when(parts[0], now, tz)
    number = int(_NUMBER.match(parts[2]).group(1))  # type: ignore[union-attr]
    # The picture is optional: without it CBC asks whether to post without one (D-CBC-12).
    pic = int(_PIC.match(parts[3]).group(1)) if len(parts) == 4 else None  # type: ignore[union-attr]
    std = _STD.match(parts[1])
    if std is not None:
        return Order(POST, text_id=number, when=when, std=int(std.group(1)), pic_id=pic)
    if _CLOCK.match(parts[1]) is None:
        raise CommandError(USAGE)
    return Order(POST, text_id=number, when=when, clock=(clock_of(parts[1]),), pic_id=pic)


def _watch_args(args: str) -> list[str] | None:
    head = args.split(" ", 1)[0].lower()
    return args.split(" ") if head in ("w", "watch") else None


def _watch(parts: list[str], args: str) -> Order:
    """/cbc w <channel> <text> [pic] [day] <time> trg="word" (D-CBC-14): the day is a weekday, a day of the month
    or everyday (no date: a watcher has no once); the time is hh:mm, stN or a delay after the post."""
    trg = _TRG.search(args)
    if trg is None or not next(g for g in trg.groups() if g is not None).strip():
        raise CommandError('нужен фильтр: trg="слово"')
    trigger = next(g for g in trg.groups() if g is not None).strip()
    rest = (args[:trg.start()] + args[trg.end():]).split()[1:]
    usage = 'формат: /cbc w <канал> <текст> [изображение] [день] <время> trg="слово"'
    if len(rest) < 3 or _NUMBER.match(rest[1]) is None:
        raise CommandError(usage)
    channel, text_id, tail = rest[0], int(rest[1].lstrip("#")), [t.lower() for t in rest[2:]]
    channel_ref(channel)  # a mistake in the channel is answered at once
    pic = None
    if len(tail) > 1 and _PIC.match(tail[0]):
        pic = int(_PIC.match(tail[0]).group(1))  # type: ignore[union-attr]
        tail = tail[1:]
    if len(tail) not in (1, 2):
        raise CommandError(usage)
    when = None
    if len(tail) == 2:
        if tail[0] == "everyday" or tail[0] in WEEKDAYS or _MONTHLY.match(tail[0]):
            when = _when(tail[0], datetime.now(ZoneInfo("UTC")), "UTC")
        else:
            raise CommandError("день для w: mon…sun, 5.хх или everyday (без даты)")
    clock = tail[-1]
    common = {"text_id": text_id, "pic_id": pic, "channel": channel, "trigger": trigger, "when": when}
    delay = _DELAY.match(clock)
    if delay is not None:
        if when is not None:
            raise CommandError("задержка (now, 30m, 2h) идёт без дня")
        amount = int(delay.group(1) or 0) * (3600 if (delay.group(2) or "m") in ("h", "ч") else 60)
        return Order(WATCH, delay_s=float(amount), **common)  # type: ignore[arg-type]
    std = _STD.match(clock)
    if std is not None:
        return Order(WATCH, std=int(std.group(1)), **common)  # type: ignore[arg-type]
    if _CLOCK.match(clock) is None:
        raise CommandError(usage)
    return Order(WATCH, clock=(clock_of(clock),), **common)  # type: ignore[arg-type]


_CHANNEL_C = re.compile(r"^(?:https?://)?t\.me/c/(\d+)(?:/\d+)?/?$", re.IGNORECASE)
_CHANNEL_NAME = re.compile(r"^(?:@|(?:https?://)?t\.me/)([A-Za-z]\w{3,})(?:/\d+)?/?$", re.IGNORECASE)


def channel_ref(ref: str) -> tuple[int | None, str | None]:
    """(marked id, public name) of a channel written as @name, t.me/name, t.me/c/<id>, -100<id> or <id>; a name is
    resolved later by an account (D-CBC-14)."""
    ref = (ref or "").strip()
    by_id = _CHANNEL_C.match(ref)
    if by_id is not None:
        return int(f"-100{by_id.group(1)}"), None
    if ref.lstrip("-").isdigit():
        n = int(ref)
        return (n if n < 0 else int(f"-100{n}")), None
    name = _CHANNEL_NAME.match(ref)
    if name is not None:
        return None, name.group(1)
    raise CommandError(f"канал не понял: {ref} (нужно @имя, t.me/имя или id)")

def matches_trigger(trigger: str, text: str) -> bool:
    """The word anywhere in the post, any case, ё = е (D-CBC-14)."""
    def norm(s: str) -> str:
        return s.casefold().replace("ё", "е")
    return norm(trigger) in norm(text or "")


def watch_moment(when: When | None, clocks: tuple[str, ...], delay_s: float | None, posted: datetime,
                 tz: str) -> datetime | None:
    """When a post the watcher took is sent: `delay_s` after it, or the nearest moment of the day and time after
    it (stN: the nearest of its times, one send); a month without the day is passed over."""
    if delay_s is not None:
        return posted + timedelta(seconds=delay_s)
    rule = when or When(DAILY)
    after = posted - timedelta(minutes=1)
    for _ in range(24):
        moment = next_moment(rule, clocks, after, tz)
        if moment is None:
            return None
        if not moment.missing:
            return moment.at
        after = moment.at
    return None


def watch_timing(when: When | None, clocks: tuple[str, ...], std: int | None, delay_s: float | None) -> str:
    if delay_s is not None:
        if delay_s == 0:
            return "сразу"
        return f"через {delay_s / 3600:g} ч" if delay_s % 3600 == 0 else f"через {delay_s / 60:g} мин"
    return "ближайшее: " + describe(when or When(DAILY), clocks, std)


def answer_of(text: str) -> str | None:
    """«да» / «нет» to «публикуем без изображения?», any case, a mark after it is fine; None: something else."""
    word = re.sub(r"[\s.!?,]+$", "", (text or "").strip()).lower()
    return word if word in (YES, NO) else None


# ---- the schedule ------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Moment:
    at: datetime  # UTC
    missing: bool = False  # monthly: this month has no such day - an error at this moment, nothing is sent


def _matches(when: When, d: date) -> tuple[bool, bool]:
    """(the date is a day of the schedule, it stands for a missing day of the month)."""
    if when.kind == DAILY:
        return True, False
    if when.kind == WEEKLY:
        return d.weekday() == when.day, False
    if when.kind == MONTHLY:
        assert when.day is not None
        last = calendar.monthrange(d.year, d.month)[1]
        if d.day == when.day:
            return True, False
        return when.day > last and d.day == last, True
    return d == when.on, False


def next_moment(when: When, clocks: tuple[str, ...], after: datetime, tz: str) -> Moment | None:
    """The first moment of the schedule later than `after` (UTC); None: there is none (a past once)."""
    if when.kind == RULE:
        at_rule = CBC_rule.next_moment(when.rule or {}, clocks, after, tz)
        return Moment(at_rule) if at_rule is not None else None
    zone = ZoneInfo(tz)
    start = after.astimezone(zone).date()
    times = sorted(time(int(c[:2]), int(c[3:])) for c in clocks)
    if not times:
        return None
    for i in range(SEARCH_DAYS):
        d = start + timedelta(days=i)
        if when.kind == ONCE and when.on is not None and d > when.on:
            return None
        hit, missing = _matches(when, d)
        if not hit:
            continue
        for t in times[:1] if missing else times:
            at = datetime.combine(d, t, zone).astimezone(ZoneInfo("UTC"))
            if at > after:
                return Moment(at, missing)
    return None


def first_moment(when: When, clocks: tuple[str, ...], now: datetime, tz: str) -> tuple[When, Moment]:
    """The first moment of a new post; the current minute still counts. A once date without a year that is gone
    by more than a day is taken in the next year (31.12 -> 01.01); gone by less: a mistake."""
    after = now - timedelta(minutes=1)
    if when.kind == ONCE and not when.year_given and when.on is not None:
        last = max(datetime.combine(when.on, time(int(c[:2]), int(c[3:])), ZoneInfo(tz)) for c in clocks)
        if last < now - timedelta(days=1):
            try:
                when = When(ONCE, on=when.on.replace(year=when.on.year + 1), year_given=False)
            except ValueError as exc:  # 29.02 of a year that has none
                raise CommandError(f"нет такой даты: {when.on:%d.%m}") from exc
    moment = next_moment(when, clocks, after, tz)
    if moment is None:
        assert when.on is not None
        raise CommandError(f"время {when.on:%d.%m.%y} {', '.join(clocks)} уже прошло")
    return when, moment


def describe(when: When, clocks: tuple[str, ...] | None, std: int | None) -> str:
    """The schedule in a report: `26.11 15:00`, `каждый пн 15:00`, `каждое 28 число st1 (10:00, 15:00)`."""
    if when.kind == RULE:
        return CBC_rule.describe(when.rule or {}, tuple(clocks or ()))
    times = ", ".join(clocks or ())
    clock = f"st{std} ({times})" if std is not None else times
    if when.kind == ONCE:
        if when.on is None:  # a run made before schedules (D-CBC-11)
            return clock
        return f"{when.on:%d.%m}" + (f".{when.on:%y}" if when.year_given else "") + f" {clock}"
    if when.kind == WEEKLY:
        assert when.day is not None
        return f"{EVERY_DAY[when.day]} {clock}"
    if when.kind == MONTHLY:
        return f"каждое {when.day} число {clock}"
    return f"каждый день {clock}"


# ---- UTF-16 offsets ----------------------------------------------------------------------------------------------
def units(text: str) -> int:
    """The length of a text in UTF-16 units (Telegram offsets)."""
    return len(text.encode("utf-16-le")) // 2


def _index(text: str, offset: int) -> int:
    """The Python index of a UTF-16 offset."""
    count = 0
    for i, ch in enumerate(text):
        if count >= offset:
            return i
        count += 2 if ord(ch) > 0xFFFF else 1
    return len(text)


def span(text: str, entity: dict[str, Any]) -> str:
    start = _index(text, int(entity["offset"]))
    return text[start:_index(text, int(entity["offset"]) + int(entity["length"]))]


def replace_span(text: str, entities: Entities, offset: int, length: int, new: str) -> tuple[str, Entities]:
    """Replace `length` units at `offset` with `new`; the entities after it move, those around it stretch."""
    start, end = _index(text, offset), _index(text, offset + length)
    delta = units(new) - length
    stop = offset + length
    out: Entities = []
    for e in entities:
        e = dict(e)
        e_start, e_end = int(e["offset"]), int(e["offset"]) + int(e["length"])
        if e_end <= offset:
            pass  # before the span
        elif e_start >= stop:
            e["offset"] = e_start + delta  # after it
        elif e_start >= offset and e_end <= stop:
            e["offset"], e["length"] = offset, units(new)  # inside it: covers the new text
        else:
            e["length"] = max(0, int(e["length"]) + delta)  # around it
        out.append(e)
    return text[:start] + new + text[end:], out


# ---- links -------------------------------------------------------------------------------------------------------
def nullify(text: str, entities: Entities) -> tuple[str, Entities, int]:
    """Every link of a new template becomes `nullink`: a linked word keeps its word and gets the address
    nullink, a link written as is becomes the text nullink. Returns the text, the entities, how many."""
    ents = copy.deepcopy(entities)
    count = 0
    for e in ents:
        if e.get("_") == TEXT_URL:
            e["url"] = NULLINK
            count += 1
    # Links written as text change the text: from the last one, so the offsets of the others hold.
    for e in sorted((e for e in ents if e.get("_") == URL), key=lambda e: int(e["offset"]), reverse=True):
        text, ents = replace_span(text, ents, int(e["offset"]), int(e["length"]), NULLINK)
        count += 1
    return text, ents, count


def ampersands(text: str, entities: Entities) -> tuple[str, Entities, int]:
    """`&a part&` (D-CBC-13): the part between two & becomes a word with the address nullink, the & go. Pairs are
    taken from the left; an & without a pair and an empty pair && stay as they are. Formatting around and inside
    stays (the entities move with the text). Returns the text, the entities, how many parts."""
    marks = [i for i, ch in enumerate(text) if ch == AMP]
    pairs = [(marks[i], marks[i + 1]) for i in range(0, len(marks) - 1, 2) if marks[i + 1] > marks[i] + 1]
    ents = copy.deepcopy(entities)
    for start, end in reversed(pairs):  # from the right: the indexes on the left hold
        inner = text[start + 1:end]
        text, ents = replace_span(text, ents, units(text[:end]), 1, "")
        text, ents = replace_span(text, ents, units(text[:start]), 1, "")
        ents.append({"_": TEXT_URL, "offset": units(text[:start]), "length": units(inner), "url": NULLINK})
    ents = [e for e in ents if int(e["length"]) > 0]  # an entity of an & alone is gone with it
    return text, sorted(ents, key=lambda e: (int(e["offset"]), -int(e["length"]))), len(pairs)


def participate(text: str, entities: Entities) -> tuple[Entities, int]:
    """A template without links (D-CBC-11): every УЧАСТВОВАТЬ, in any case, becomes a word with the address
    nullink, as a link of the template would. Returns the entities and how many words."""
    ents = copy.deepcopy(entities)
    count = 0
    for m in re.finditer(WORD, text, re.IGNORECASE):
        ents.append({"_": TEXT_URL, "offset": units(text[:m.start()]), "length": units(m.group(0)), "url": NULLINK})
        count += 1
    return sorted(ents, key=lambda e: (int(e["offset"]), -int(e["length"]))), count


def fill(text: str, entities: Entities, link: str) -> tuple[str, Entities, int]:
    """`nullink` of a template becomes `link`: the address of a linked word, or the text of a link written as
    is. Returns the text, the entities, how many were replaced."""
    ents = copy.deepcopy(entities)
    count = 0
    for e in ents:
        if e.get("_") == TEXT_URL and e.get("url") == NULLINK:
            e["url"] = link
            count += 1
    for e in sorted((e for e in ents if e.get("_") == URL and span(text, e) == NULLINK),
                    key=lambda e: int(e["offset"]), reverse=True):
        text, ents = replace_span(text, ents, int(e["offset"]), int(e["length"]), link)
        count += 1
    return text, ents, count


def post_link(template: str, channel_id: int, post: int, username: str = "") -> str:
    """The link of a channel post: {channel} is the id without -100 (t.me/c links, members only), {username}
    the public name without @ (t.me/<name>/<post>, for everyone), {post} the number."""
    bare = str(abs(channel_id))
    bare = bare[3:] if bare.startswith("100") and len(bare) > 10 else bare
    return template.format(channel=bare, post=post, username=username.lstrip("@"))


# ---- answers: lists and a template with a header (D-CBC-9) -----------------------------------------------------
def prepare_text(plain: str, entities: Entities) -> tuple[str, Entities, int, int] | None:
    """A message as a template of /cbc addtext keeps it: every link `nullink`, &a part& a link (D-CBC-13), a template
    without links gets УЧАСТВОВАТЬ as one (D-CBC-11). Returns the text, the entities, the links, the words; None - no
    text."""
    plain, entities, links = nullify(plain, entities)
    plain, entities, parts = ampersands(plain, entities)
    links += parts
    if not plain.strip():
        return None
    words = 0
    if links == 0:
        entities, words = participate(plain, entities)
    return plain, entities, links, words


def first_line(plain: str) -> str:
    """The start of a template for a list: its first line, at most FIRST_LINE characters; "..." if it goes on."""
    body = plain.strip()
    line = body.split("\n", 1)[0].strip()
    short = line[:FIRST_LINE].rstrip()
    return short + ("..." if short != body else "")


def listing(head: str, items: list[tuple[str, str]], links: list[str | None] | None = None) -> tuple[str, Entities]:
    """`head`, then a line per item: its text (a link when `links` gives one, D-CBC-12) and a command in
    monospace (a tap copies it whole). What does not fit in one message of Telegram is counted at the end:
    "… и ещё N"."""
    text, ents = head, []
    for i, (line, command) in enumerate(items):
        left = len(items) - i
        tail = f"\n… и ещё {left}"
        row = f"\n{line}" + (" " if command else "")
        if units(text) + units(row) + units(command) + units(tail) > TELEGRAM_LIMIT:
            text += tail
            break
        link = links[i] if links else None
        if link:
            ents.append({"_": TEXT_URL, "offset": units(text) + 1, "length": units(line), "url": link})
        text += row
        if command:
            ents.append({"_": CODE, "offset": units(text), "length": units(command)})
            text += command
    return text, ents


def text_list(rows: list[tuple[int, str]], links: list[str | None] | None = None) -> tuple[str, Entities]:
    """/cbc text list: `1. "Доступен СБП..." /cbc text 1`; the start of a line leads to the card of the text."""
    return listing("CBC шаблоны:", [(f'{n}. "{first_line(plain)}"', f"/cbc text {n}") for n, plain in rows],
                   links)


def shown(entities: Entities) -> Entities:
    """The entities of a template as it is shown (a card, /cbc text N): a link nullink gets an address Telegram
    takes (D-CBC-12); what is kept and sent stays nullink."""
    return [{**e, "url": DISPLAY_NULLINK} if e.get("_") == TEXT_URL and e.get("url") == NULLINK else dict(e)
            for e in entities]


def message_link(chat_id: int, msg_id: int) -> str | None:
    """The link of a message of a supergroup or channel (t.me/c: members only); a basic group has none."""
    if chat_id > -1000000000000:
        return None
    return f"https://t.me/c/{str(chat_id)[4:]}/{msg_id}"


def with_header(header: str, plain: str, entities: Entities) -> tuple[str, Entities]:
    """The whole template after a header line: its entities move by the header, custom emoji stay."""
    shift = units(header) + 1
    return f"{header}\n{plain}", [{**e, "offset": int(e["offset"]) + shift} for e in entities]
