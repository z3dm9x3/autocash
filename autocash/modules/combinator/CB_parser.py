"""CB: the grammar of /cb (CB_readme.md, "Грамматика"). Pure: text in, a Plan or a ParseError out.

    /cb <token> <token> ...
    token  = key | key:value
    value  = word | "text with spaces" | «text with spaces»

Parameters (`to:`, `from:`) are written once each, anywhere. Steps (`fwd`, `send:`, `reply:`) run in the
order they are written. The combinator knows only HOW to act (forward, send, answer the previous step);
what a text means to the receiver (a command of a bot, a word) is never its business.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

SourceKind = Literal["reply", "next", "link", "db"]
Verb = Literal["fwd", "send", "reply"]

PARAMS = ("to", "from")
STEPS = ("fwd", "send", "reply")
_HEAD = re.compile(r"^\s*/cb(?:@\w+)?(?=\s|$)", re.I)
_KEY = re.compile(r"[A-Za-z]+")
_QUOTES = {'"': '"', "«": "»", "“": "”"}
_LINK_PRIVATE = re.compile(r"^(?:https?://)?t\.me/c/(\d+)/(?:\d+/)?(\d+)/?$", re.I)
_LINK_PUBLIC = re.compile(r"^(?:https?://)?t\.me/([A-Za-z]\w{3,31})/(?:\d+/)?(\d+)/?$", re.I)
_USERNAME = re.compile(r"^(?:@|(?:https?://)?t\.me/)([A-Za-z]\w{3,31})/?$", re.I)
_DB = re.compile(r"^db:(\d+)$", re.I)
_ID = re.compile(r"^-?\d+$")


class ParseError(ValueError):
    """A mistake in the command; the text is shown to the author as is."""


@dataclass(frozen=True, slots=True)
class Source:
    """The message a `fwd` step forwards."""

    kind: SourceKind  # reply: the message the command answers; next: the next forwarded message of the author
    chat_id: int | None = None  # link t.me/c/...: the chat
    username: str | None = None  # link t.me/<name>/...: the public chat, resolved later
    msg_id: int | None = None  # link: the message; db: the number of the message in the database


@dataclass(frozen=True, slots=True)
class Step:
    verb: Verb
    text: str | None = None  # send / reply
    source: Source | None = None  # fwd


@dataclass(frozen=True, slots=True)
class Plan:
    to: int | str  # a marked chat id, or "@username" (resolved later)
    sender: int | None  # `from:`: the account of the pool; None: the combinator chooses
    steps: tuple[Step, ...]

    @property
    def waits_next(self) -> bool:
        return any(s.source is not None and s.source.kind == "next" for s in self.steps)

    @property
    def forwards(self) -> list[Source]:
        return [s.source for s in self.steps if s.source is not None]


def tokens(text: str) -> list[tuple[str, str | None]]:
    """`key` / `key:value` pairs of the command without its head; quotes keep spaces in a value."""
    rest = _HEAD.sub("", text, count=1)
    out: list[tuple[str, str | None]] = []
    i, n = 0, len(rest)
    while i < n:
        if rest[i].isspace():
            i += 1
            continue
        key = _KEY.match(rest, i)
        if key is None:
            end = _word_end(rest, i)
            raise ParseError(f"непонятный аргумент «{rest[i:end]}»: ожидается ключ, например to: или send:")
        i = key.end()
        name = key.group().lower()
        if i >= n or rest[i].isspace():
            out.append((name, None))
            continue
        if rest[i] != ":":
            end = _word_end(rest, i)
            raise ParseError(f"непонятный аргумент «{name}{rest[i:end]}»: после ключа нужно «:»")
        i += 1
        if i < n and rest[i] in _QUOTES:
            close = rest.find(_QUOTES[rest[i]], i + 1)
            if close < 0:
                raise ParseError(f"{name}: не закрыта кавычка {rest[i]}")
            out.append((name, rest[i + 1:close]))
            i = close + 1
            if i < n and not rest[i].isspace():
                raise ParseError(f"{name}: после закрывающей кавычки нужен пробел")
            continue
        end = _word_end(rest, i)
        out.append((name, rest[i:end]))
        i = end
    return out


def _word_end(text: str, i: int) -> int:
    while i < len(text) and not text[i].isspace():
        i += 1
    return i


def parse(text: str) -> Plan:
    to: int | str | None = None
    sender: int | None = None
    seen: set[str] = set()
    steps: list[Step] = []
    for key, value in tokens(text):
        if key in PARAMS:
            if key in seen:
                raise ParseError(f"{key}: указан дважды")
            seen.add(key)
            if not value:
                raise ParseError(f"{key}: нужно значение")
            if key == "to":
                to = target(value)
            else:
                if not _ID.match(value):
                    raise ParseError(f"from: ожидается ID аккаунта пула, получено «{value}»")
                sender = int(value)
        elif key == "fwd":
            steps.append(Step("fwd", source=source(value)))
        elif key in ("send", "reply"):
            if not value or not value.strip():
                raise ParseError(f"{key}: нужен текст")
            if key == "reply" and not steps:
                raise ParseError("reply: отвечать не на что — перед ним нет шага")
            steps.append(Step(key, text=value))  # type: ignore[arg-type]
        else:
            raise ParseError(f"неизвестный ключ «{key}». Параметры: to, from; шаги: fwd, send, reply")
    if to is None:
        raise ParseError("нет получателя: to:@username, to:<ID> или to:t.me/<имя>")
    if not steps:
        raise ParseError("нет шагов: fwd, send:<текст>, reply:<текст>")
    if sum(1 for s in steps if s.source is not None and s.source.kind == "next") > 1:
        raise ParseError("fwd:next можно указать только один раз")
    return Plan(to, sender, tuple(steps))


def target(value: str) -> int | str:
    if _ID.match(value):
        return int(value)
    found = _USERNAME.match(value)
    if found is None:
        raise ParseError(f"to: ожидается @username, ID или t.me/<имя>, получено «{value}»")
    return "@" + found.group(1)


def source(value: str | None) -> Source:
    if value is None:
        return Source("reply")
    if value.lower() == "next":
        return Source("next")
    found = _DB.match(value)
    if found is not None:
        return Source("db", msg_id=int(found.group(1)))
    found = _LINK_PRIVATE.match(value)
    if found is not None:
        return Source("link", chat_id=int(f"-100{found.group(1)}"), msg_id=int(found.group(2)))
    found = _LINK_PUBLIC.match(value)
    if found is not None:
        return Source("link", username="@" + found.group(1), msg_id=int(found.group(2)))
    raise ParseError(f"fwd: ожидается ссылка t.me/..., next или db:<номер>, получено «{value}»")


def describe(plan: Plan) -> str:
    """The steps in a short line for the status message: `fwd → reply «/mailing»`."""
    parts = []
    for step in plan.steps:
        if step.verb == "fwd":
            parts.append("fwd")
        else:
            text = step.text or ""
            parts.append(f"{step.verb} «{text if len(text) <= 40 else text[:39] + '…'}»")
    return " → ".join(parts)
