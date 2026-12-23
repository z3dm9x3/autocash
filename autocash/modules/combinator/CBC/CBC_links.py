"""CBC: the links by emoji of Content (D-CBC-20) - the pure part.

A link may be sent as «👀 link.com»: the emoji works as unique brackets. The part of the text between two of these
emoji becomes the link; the emoji stay in the text. No link when the part holds any other emoji, is empty, or the
emoji is not closed. Several pairs of one emoji are several links (1-2, 3-4). A custom emoji is compared by the usual
emoji under it, with no variation selector («ℹ️» = «ℹ»). Mirrored emoji are one pair of brackets: «👉 link.com» makes a
link of 👉text👈 (and of 👉text👉), `MIRRORS`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from autocash.modules.combinator.CBC.CBC_contest import _emoji_end, _is_emoji
from autocash.modules.combinator.CBC.CBC_text import TEXT_URL, URL, Entities, units

ELinks = list[dict[str, str]]  # [{"e": the emoji, "url": the link}]
UNCLOSED, INSIDE, EMPTY, MISSING = "unclosed", "inside", "empty", "missing"
_KEYCAP = re.compile("[0-9#*]\ufe0f?\u20e3")
# Mirrored emoji, a pair after a pair; a skin tone stays a part of the emoji (👉🏽 goes with 👈🏽).
MIRRORS = ("👉👈", "🫱🫲", "🫸🫷", "🤜🤛", "👇👆", "▶◀", "⏩⏪", "⏭⏮", "➡⬅", "↪↩", "↗↖", "↘↙", "🔽🔼", "⏬⏫", "⬇⬆",
           "🔎🔍", "🌜🌛", "🌒🌘", "🌓🌗", "🌔🌖")
_MIRROR = str.maketrans({pair[1]: pair[0] for pair in MIRRORS})
_TO_THE_RIGHT = "\u200d\u27a1"  # 🏃‍➡️ is 🏃 turned to the right
_SIGNS = "©®™"  # signs of a text unless they are asked to be emoji (a variation selector)


@dataclass(frozen=True, slots=True)
class Found:
    start: int  # indexes of Python in the text
    end: int
    key: str  # the emoji with no variation selector


@dataclass(frozen=True, slots=True)
class Part:
    emoji: str
    url: str
    start: int
    end: int


def key_of(emoji: str) -> str:
    return emoji.replace("\ufe0f", "").replace("\ufe0e", "")


def bracket_of(emoji: str) -> str:
    """One for an emoji and its mirror."""
    return key_of(emoji).replace(_TO_THE_RIGHT, "").translate(_MIRROR)


def _pairs(found: list[Found], at: list[int]) -> tuple[list[tuple[int, int]], int]:
    """(the pairs of brackets, how many are left without one). One emoji: 1-2, 3-4. With its mirror in the text too: an
    emoji and the mirror that follows it, so 👉👉text👈👈 is a link as well."""
    mixed = len({found[i].key for i in at}) > 1
    out: list[tuple[int, int]] = []
    i = left = 0
    while i < len(at):
        if i + 1 < len(at) and (not mixed or found[at[i]].key != found[at[i + 1]].key):
            out.append((at[i], at[i + 1]))
            i += 2
        else:
            left += 1
            i += 1
    return out, left


def emojis(text: str) -> list[Found]:
    """Every emoji of a text in its order: with its skin tone, ZWJ parts, a flag, a keycap - one emoji."""
    out: list[Found] = []
    i = 0
    while i < len(text):
        keycap = _KEYCAP.match(text, i)
        if keycap is not None:
            end = keycap.end()
        elif _is_emoji(text[i]) and (text[i] not in _SIGNS or text[i + 1:i + 2] == "\ufe0f"):
            end = _emoji_end(text, i)
        else:
            i += 1
            continue
        out.append(Found(i, end, key_of(text[i:end])))
        i = end
    return out


def leading(line: str) -> tuple[str, str] | None:
    """«👀 link.com» → (the emoji, the rest); None - the line does not begin with an emoji."""
    line = line.strip()
    found = emojis(line)
    if not found or found[0].start != 0:
        return None
    return line[:found[0].end], line[found[0].end:].strip()


def parts(text: str, elinks: ELinks) -> tuple[list[Part], list[tuple[str, str]]]:
    """(the parts of the text that become links, [(the emoji, why there is no link)])."""
    found = emojis(text)
    good: list[Part] = []
    bad: list[tuple[str, str]] = []
    for item in elinks:
        at = [i for i, f in enumerate(found) if bracket_of(f.key) == bracket_of(item["e"])]
        if not at:
            bad.append((item["e"], MISSING))
        pairs, left = _pairs(found, at)
        for a, b in pairs:
            start, end = found[a].end, found[b].start
            inner = text[start:end]
            if b != a + 1:
                bad.append((item["e"], INSIDE))
            elif not inner.strip():
                bad.append((item["e"], EMPTY))
            else:
                start += len(inner) - len(inner.lstrip())
                good.append(Part(item["e"], item["url"], start, start + len(inner.strip())))
        if left:
            bad.append((item["e"], UNCLOSED))
    return sorted(good, key=lambda p: p.start), bad


def apply(text: str, entities: Entities, elinks: ELinks) -> Entities:
    """The entities with the links by emoji; a link that was on such a part goes."""
    ents: list[dict[str, Any]] = [dict(e) for e in entities]
    for p in parts(text, elinks)[0]:
        start, length = units(text[:p.start]), units(text[p.start:p.end])
        ents = [e for e in ents if not (e.get("_") in (TEXT_URL, URL) and int(e["offset"]) < start + length
                                        and int(e["offset"]) + int(e["length"]) > start)]
        ents.append({"_": TEXT_URL, "offset": start, "length": length, "url": p.url})
    return sorted(ents, key=lambda e: (int(e["offset"]), -int(e["length"])))
