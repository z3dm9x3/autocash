"""FC: pure parts - tags, counted time, marks, the median, the texts of the notice and the board (FC_readme.md).

Texts go to Telegram as plain text with entities (Telethon entity dicts, offsets and lengths in UTF-16 units, as
Telegram counts them): a group name is a link whatever characters it has, no markdown to escape (D-FC-4).
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

Entities = list[dict[str, Any]]
TEXT_URL = "MessageEntityTextUrl"
MENTION = "MessageEntityMention"  # @username in the text
MENTION_NAME = "MessageEntityMentionName"  # a person without @username, chosen from the list: user_id

# Marks of a request (D-FC-5). The minutes are counted time (see counted_s), not the clock.
BOLT, GREEN, YELLOW, ORANGE, RED, SKULL = "bolt", "green", "yellow", "orange", "red", "skull"
BLUE = "blue"  # answered outside the counted window: "<1 мин", not in the median
ROBOT = "robot"  # closed by /fc close: not in the median
MISSED = "missed"  # not answered by the end of its shift (D-FC-10): no minutes, not in the median
DELETED = "deleted"  # the tagged message was deleted (D-FC-10): no minutes, not in the median
EMOJI = {BOLT: "⚡", GREEN: "🟢", YELLOW: "🟡", ORANGE: "🟠", RED: "🔴", SKULL: "💀", BLUE: "🔵", ROBOT: "🤖",
         MISSED: "💀", DELETED: "✅"}
OPEN_EMOJI = "⏳"
NOT_IN_MEDIAN = frozenset({BLUE, ROBOT, MISSED, DELETED})
NO_MINUTES = frozenset({ROBOT, MISSED, DELETED})  # the board line shows the mark alone
# Upper bounds of the marks, seconds of counted time: < 1 min, < 2, 2-5, 5-10, 10-15, more.
BOUNDS = ((60, BOLT), (120, GREEN), (300, YELLOW), (600, ORANGE), (900, RED))

_USERNAME = re.compile(r"(?<![\w@])@([A-Za-z][A-Za-z0-9_]{3,31})\b")


# ---- tags (D-FC-1) ------------------------------------------------------------------------------------------
def units(text: str) -> int:
    """Length of a text in UTF-16 units."""
    return len(text.encode("utf-16-le")) // 2


def _slice(text: str, offset: int, length: int) -> str:
    raw = text.encode("utf-16-le")
    return raw[offset * 2:(offset + length) * 2].decode("utf-16-le", errors="ignore")


def tagged(text: str, entities: Any, pool: set[int], usernames: dict[int, str],
           removed: frozenset[str] = frozenset()) -> list[int]:
    """The accounts of the pool tagged in a message: @username (entity or plain text) or a mention by name.

    removed: usernames taken off the watch list by /fc del (D-FC-7) - an account with one is not tagged, by name too.
    """
    by_name = {name.lower(): acc for acc, name in usernames.items() if name.lower() not in removed}
    off = {acc for acc, name in usernames.items() if name.lower() in removed}
    found: list[int] = []

    def add(acc: int | None) -> None:
        if acc is not None and acc not in found:
            found.append(acc)

    for e in entities or ():
        kind = e.get("_")
        if kind == MENTION_NAME and e.get("user_id") is not None:
            user = int(e["user_id"])
            add(user if user in pool and user not in off else None)
        elif kind == MENTION:
            add(by_name.get(_slice(text, int(e["offset"]), int(e["length"])).lstrip("@").lower()))
    for m in _USERNAME.finditer(text or ""):
        add(by_name.get(m.group(1).lower()))
    return found


def tagged_names(text: str, entities: Any, names: frozenset[str]) -> list[str]:
    """The usernames of the watch list (lower case) tagged in a message: an entity or the plain text (D-FC-7)."""
    found: list[str] = []
    wanted = [_slice(text, int(e["offset"]), int(e["length"])).lstrip("@").lower()
              for e in entities or () if e.get("_") == MENTION]
    wanted += [m.group(1).lower() for m in _USERNAME.finditer(text or "")]
    for name in wanted:
        if name in names and name not in found:
            found.append(name)
    return found


def message_link(chat_id: int, msg_id: int) -> str | None:
    """t.me/c link of a supergroup message (members only); a basic group has no links to messages."""
    if chat_id > -1_000_000_000_000:
        return None
    return f"https://t.me/c/{-chat_id - 1_000_000_000_000}/{msg_id}"


# ---- time -----------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Window:
    """A daily span of local time [start, end); end 24:00 is midnight."""

    start: time
    end: time | None  # None: 24:00

    @classmethod
    def parse(cls, value: str) -> Window:
        a, _, b = value.partition("-")
        start = _clock(a)
        end = None if b.strip() == "24:00" else _clock(b)
        if end is not None and end <= start:
            raise ValueError(f"{value!r}: the end must be later than the start on the same day")
        return cls(start, end)

    def bounds(self, day: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
        start = datetime.combine(day, self.start, zone)
        end = datetime.combine(day + timedelta(days=1), time(0), zone) if self.end is None else \
            datetime.combine(day, self.end, zone)
        return start, end

    def contains(self, moment: datetime, zone: ZoneInfo) -> bool:
        local = moment.astimezone(zone)
        start, end = self.bounds(local.date(), zone)
        return start <= local < end


def _clock(value: str) -> time:
    h, _, m = value.strip().partition(":")
    return time(int(h), int(m or 0))


def counted_s(since: datetime, until: datetime, window: Window, zone: ZoneInfo) -> int:
    """Seconds of [since, until] that fall into the daily counted window (11:05-23:55 MSK by default, D-FC-5):
    a tag at 03:12 answered at 11:06 counts 1 minute."""
    if until <= since:
        return 0
    total = 0.0
    day = since.astimezone(zone).date()
    last = until.astimezone(zone).date()
    while day <= last:
        start, end = window.bounds(day, zone)
        lo, hi = max(start, since), min(end, until)
        if hi > lo:
            total += (hi - lo).total_seconds()
        day += timedelta(days=1)
    return int(total)


def shift_of(moment: datetime, shift: Window, zone: ZoneInfo) -> date:
    """The shift a request belongs to: a tag after the end of a shift goes to the next one (it is shown on the
    board of that shift from its start)."""
    local = moment.astimezone(zone)
    _, end = shift.bounds(local.date(), zone)
    return local.date() + timedelta(days=1) if local >= end else local.date()


def last_over(now: datetime, counted: Window, zone: ZoneInfo) -> date:
    """The latest shift that is over at `now` (D-FC-10): its counted window has ended - an answer up to 23:55 still
    counts, so a request of the shift is open until then."""
    local = now.astimezone(zone)
    _, end = counted.bounds(local.date(), zone)
    return local.date() if local >= end else local.date() - timedelta(days=1)


def slot_now(now: datetime, shift: Window, every_h: float, zone: ZoneInfo) -> tuple[date, int] | None:
    """The board slot of this moment: (shift, number) - 0 at the start of the shift, then every `every_h` hours;
    None outside the shift."""
    local = now.astimezone(zone)
    start, end = shift.bounds(local.date(), zone)
    if not start <= local < end:
        return None
    return local.date(), int((local - start).total_seconds() // (every_h * 3600))


# ---- marks ----------------------------------------------------------------------------------------------------
def mark_of(seconds: int, answered: datetime, window: Window, zone: ZoneInfo) -> str:
    """The mark of an answer: counted minutes; an answer outside the counted window is blue (D-FC-5)."""
    if not window.contains(answered, zone):
        return BLUE
    return mark_by_seconds(seconds)


def median_s(rows: list[tuple[str | None, int | None]]) -> int | None:
    """The median of counted time of answered requests; blue, robot, missed and deleted ones do not count (D-FC-5,
    D-FC-10)."""
    values = [s for mark, s in rows if mark is not None and mark not in NOT_IN_MEDIAN and s is not None]
    return int(statistics.median(values)) if values else None


def mark_by_seconds(seconds: int) -> str:
    """⚡ < 1 min, 🟢 < 2, 🟡 2-5, 🟠 5-10, 🔴 10-15, 💀 more than 15 minutes."""
    for bound, mark in BOUNDS:
        if seconds < bound:
            return mark
    return RED if seconds <= 900 else SKULL


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def short_wait(seconds: int, mark: str) -> str:
    if mark == BLUE or seconds < 60:
        return "<1 мин"
    return f"{seconds // 60} мин"


# ---- texts ----------------------------------------------------------------------------------------------------
def notice(template: str, role: str | None, group: str, link: str | None) -> tuple[str, Entities]:
    """«Нужна помощь кассиру в Blade DOP!»: the group name is the link to the tag; no role - no word."""
    head, sep, tail = template.partition("{group}")
    head = head.replace("{role}", role or "")
    head = re.sub(r" {2,}", " ", head)
    text = head + (group if sep else "") + tail.replace("{role}", role or "")
    entities: Entities = []
    if sep and link:
        entities.append({"_": TEXT_URL, "offset": units(head), "length": units(group), "url": link})
    return text, entities


@dataclass(frozen=True, slots=True)
class Line:
    title: str
    at: datetime
    link: str | None
    mark: str | None  # None: open
    seconds: int | None


def board(day: date, lines: list[Line], zone: ZoneInfo) -> tuple[str, Entities]:
    """The board of a shift (D-FC-6): every request of it, each line a link to its tag, the median and the number of
    missed requests (D-FC-10, always shown)."""
    parts = [f"Список обращений за {day:%d.%m.%Y}:"]
    entities: Entities = []
    if not lines:
        parts.append("обращений нет")
    for n, line in enumerate(lines, 1):
        if line.mark is None:
            tail = OPEN_EMOJI
        elif line.mark in NO_MINUTES:
            tail = EMOJI[line.mark]
        else:
            tail = f"{short_wait(line.seconds or 0, line.mark)} {EMOJI[line.mark]}"
        row = f"{n}. {line.title} {line.at.astimezone(zone):%H:%M} — {tail}"
        if line.link:
            entities.append({"_": TEXT_URL, "offset": units("\n".join(parts)) + 1, "length": units(row),
                             "url": line.link})
        parts.append(row)
    med = median_s([(line.mark, line.seconds) for line in lines])
    parts.append("")
    if med is None:
        parts.append("Среднее время реакции — нет ответов")
    elif med < 60:
        parts.append(f"Среднее время реакции — меньше минуты ({EMOJI[mark_by_seconds(med)]})")
    else:
        minutes = med // 60
        parts.append(f"Среднее время реакции — {minutes} {plural(minutes, 'минута', 'минуты', 'минут')} "
                     f"({EMOJI[mark_by_seconds(med)]})")
    parts.append(f"Пропущено: {sum(1 for line in lines if line.mark == MISSED)}")
    return "\n".join(parts), entities
