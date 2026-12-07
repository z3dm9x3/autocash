"""Cards of the group `logs` (customer 2026-12-04, D-LOG-1): one format for every module.

    [AS] ✅ Обращение #1022 — найдено             <- bold: the module in brackets, the emoji of the kind, the gist
    ├ карточка: 1537352                              <- a link to the card; values to copy are monospace
    └ как: по тексту чека

The kind is the emoji only (no word): 🧱 an error, ❗ important (a person has to act), ⚠️ a notice, ✅ a success,
❌ a failure, 🔄 a restart; a routine or system record has none. Values one copies (TGID, MelID, numbers, commands,
codes) are `Code`; a person is `User` - shown as @username when the user directory (Role Manager) knows one, else
the TGID linking to the profile; a message is `Msg` - a link where Telegram can make one (supergroups and channels:
t.me/c/…), plain text elsewhere (private dialogs, old basic groups).

A card renders to the plain text and the Telegram entities (bold, code, links), offsets in UTF-16 units.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

ERROR, IMPORTANT, NOTICE, SUCCESS = "error", "important", "notice", "success"
FAIL, RESTART, INFO = "fail", "restart", "info"
EMOJI = {ERROR: "🧱", IMPORTANT: "❗", NOTICE: "⚠️", SUCCESS: "✅", FAIL: "❌", RESTART: "🔄", INFO: ""}


@dataclass(frozen=True, slots=True)
class Code:
    """A value to copy: monospace."""
    text: Any


@dataclass(frozen=True, slots=True)
class Bold:
    text: Any


@dataclass(frozen=True, slots=True)
class Link:
    text: Any
    url: str


@dataclass(frozen=True, slots=True)
class User:
    """A person by TGID: @username when known (resolved before sending), else the TGID linking to the profile."""
    tg_id: int
    username: str | None = None


@dataclass(frozen=True, slots=True)
class Msg:
    """A message: a link to it where Telegram can make one."""
    text: Any
    chat_id: int
    msg_id: int


Part = str | int | Code | Bold | Link | User | Msg


@dataclass(slots=True)
class Card:
    module: str  # the short name: Ядро, Outbox, Пул, RM, Players, Orders, SS, TS, AS, AW, QK, QK2, CB, CBC, FC, IX, CK
    title: str | list[Part]
    kind: str = INFO
    rows: list[tuple[str, list[Part]]] = field(default_factory=list)

    def row(self, label: str, *parts: Part) -> Card:
        """A field «label: value…»; parts with None or "" are skipped, a row without parts is not added."""
        kept = [p for p in parts if p is not None and p != ""]
        if kept:
            self.rows.append((label, kept))
        return self

    def users(self) -> set[int]:
        found = {p.tg_id for p in _parts(self) if isinstance(p, User) and p.username is None}
        return found

    def with_names(self, names: Mapping[int, str | None]) -> Card:
        """The same card with the usernames of its people filled in."""
        def fill(p: Part) -> Part:
            return User(p.tg_id, names.get(p.tg_id)) if isinstance(p, User) and p.username is None else p
        title = [fill(p) for p in self.title] if isinstance(self.title, list) else self.title
        return Card(self.module, title, self.kind, [(label, [fill(p) for p in parts]) for label, parts in self.rows])

    def render(self) -> tuple[str, list[dict[str, Any]]]:
        out = _Out()
        head: list[Part] = [f"[{self.module}] "]
        if EMOJI.get(self.kind):
            head.append(f"{EMOJI[self.kind]} ")
        head += self.title if isinstance(self.title, list) else [self.title]
        start = out.pos
        for p in head:
            out.part(p)
        out.entity("MessageEntityBold", start, out.pos - start)
        for i, (label, parts) in enumerate(self.rows):
            out.add("\n" + ("└ " if i == len(self.rows) - 1 else "├ ") + (f"{label}: " if label else ""))
            for j, p in enumerate(parts):
                if j:
                    out.add(" · " if not isinstance(p, str) and not isinstance(parts[j - 1], str) else "")
                out.part(p)
        return out.text, out.entities

    def plain(self) -> str:
        return self.render()[0]


def _parts(card: Card) -> Iterable[Part]:
    yield from card.title if isinstance(card.title, list) else []
    for _, parts in card.rows:
        yield from parts


def msg_url(chat_id: int, msg_id: int) -> str | None:
    """t.me/c/<id>/<message> of a supergroup or a channel (-100…); none for private dialogs and basic groups."""
    text = str(chat_id)
    return f"https://t.me/c/{text[4:]}/{msg_id}" if text.startswith("-100") else None


def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


class _Out:
    def __init__(self) -> None:
        self.text = ""
        self.pos = 0
        self.entities: list[dict[str, Any]] = []

    def add(self, s: str) -> None:
        self.text += s
        self.pos += _u16(s)

    def entity(self, kind: str, offset: int, length: int, **extra: Any) -> None:
        if length > 0:
            self.entities.append({"_": kind, "offset": offset, "length": length, **extra})

    def part(self, p: Part) -> None:
        start = self.pos
        if isinstance(p, Code):
            self.add(str(p.text))
            self.entity("MessageEntityCode", start, self.pos - start)
        elif isinstance(p, Bold):
            self.add(str(p.text))
            self.entity("MessageEntityBold", start, self.pos - start)
        elif isinstance(p, Link):
            self.add(str(p.text))
            self.entity("MessageEntityTextUrl", start, self.pos - start, url=p.url)
        elif isinstance(p, User):
            if p.username:
                self.add(f"@{p.username}")  # Telegram links a mention by itself
            else:
                self.add(str(p.tg_id))
                self.entity("MessageEntityTextUrl", start, self.pos - start, url=f"tg://user?id={p.tg_id}")
        elif isinstance(p, Msg):
            self.add(str(p.text))
            url = msg_url(p.chat_id, p.msg_id)
            if url is not None:
                self.entity("MessageEntityTextUrl", start, self.pos - start, url=url)
        else:
            self.add(str(p))


def card(module: str, title: str | list[Part], kind: str = INFO) -> Card:
    return Card(module, title, kind)


# Values to copy inside a free text: numbers of 5+ digits (TGID, MelID, orders, chats) and /commands.
_COPY = re.compile(r"(?<![\w#@])(-?\d{5,}|/[a-z][a-z0-9_]*(?: [a-z0-9_|]+)?)(?![\w])")


def auto(text: str) -> list[Part]:
    """A free text with its numbers and commands as Code: «номер 1537352 найден» -> «номер », Code, « найден»."""
    out: list[Part] = []
    pos = 0
    for m in _COPY.finditer(text):
        if m.start() > pos:
            out.append(text[pos:m.start()])
        out.append(Code(m.group(1)))
        pos = m.end()
    if pos < len(text):
        out.append(text[pos:])
    return out
