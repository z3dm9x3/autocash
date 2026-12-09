"""CBC: contests - the pure part (D-CBC-17, CBC_readme.md).

A post of the source channel is the start of a contest (a picture and an emoji) or its final (a picture and the
list of winners, a number per line). The post that goes to the target channel is built from a template of the
config: `{e}` - the first emoji of the start (a custom emoji keeps its entity), `{winners}` - the winners, one per
line. A list longer than `max_winners` is cut to that many at random (the order of the list is kept).
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from autocash.modules.combinator.CBC.CBC_text import Entities, units

CUSTOM_EMOJI = "MessageEntityCustomEmoji"
_WINNER = re.compile(r"^\d+$")
_MARK = re.compile(r"(\{e\}|\{winners\})")


def _is_emoji(ch: str) -> bool:
    """The first character of an emoji (pictographs, symbols, flags); a digit or a letter is not."""
    cp = ord(ch)
    return (0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or 0x2300 <= cp <= 0x23FF
            or 0x2B00 <= cp <= 0x2BFF or 0x2194 <= cp <= 0x21AA or 0x25AA <= cp <= 0x25FE
            or 0x2934 <= cp <= 0x2935
            or cp in (0x00A9, 0x00AE, 0x203C, 0x2049, 0x2122, 0x2139, 0x24C2, 0x3030, 0x303D, 0x3297, 0x3299))


def _emoji_end(text: str, i: int) -> int:
    """The end of the emoji that starts at `i`: with its variation selector, skin tone, keycap, the emoji joined
    to it by ZWJ, a flag of two regional letters, tag characters."""
    j = i + 1
    if 0x1F1E6 <= ord(text[i]) <= 0x1F1FF and j < len(text) and 0x1F1E6 <= ord(text[j]) <= 0x1F1FF:
        return j + 1
    while j < len(text):
        cp = ord(text[j])
        if cp in (0xFE0F, 0xFE0E, 0x20E3) or 0x1F3FB <= cp <= 0x1F3FF or 0xE0020 <= cp <= 0xE007F:
            j += 1
        elif cp == 0x200D and j + 1 < len(text) and _is_emoji(text[j + 1]):
            j += 2
        else:
            break
    return j


def first_emoji(text: str, entities: Entities | None) -> tuple[str, dict[str, Any] | None] | None:
    """The first emoji of a post: (its text, its custom emoji entity with offset 0 or None); None - no emoji.
    A custom emoji stands on a plain emoji in the text: at the same place the custom one wins."""
    found: list[tuple[int, int, str, dict[str, Any] | None]] = []  # (offset, priority, text, entity)
    customs = sorted((e for e in entities or [] if e.get("_") == CUSTOM_EMOJI), key=lambda e: int(e["offset"]))
    if customs:
        e = customs[0]
        piece = text[_index(text, int(e["offset"])):_index(text, int(e["offset"]) + int(e["length"]))]
        found.append((int(e["offset"]), 0, piece, {**e, "offset": 0, "length": units(piece)}))
    for i, ch in enumerate(text):
        if _is_emoji(ch):
            found.append((units(text[:i]), 1, text[i:_emoji_end(text, i)], None))
            break
    if not found:
        return None
    _, _, piece, entity = min(found, key=lambda f: (f[0], f[1]))
    return piece, entity


def _index(text: str, offset: int) -> int:
    count = 0
    for i, ch in enumerate(text):
        if count >= offset:
            return i
        count += 2 if ord(ch) > 0xFFFF else 1
    return len(text)


def winners_of(text: str) -> list[str]:
    """The winners of a final post: every line that is a number (the list sent by the customer, 2026-12-08)."""
    return [line.strip() for line in (text or "").splitlines() if _WINNER.match(line.strip())]


def pick(winners: list[str], limit: int, rng: Any = None) -> list[str]:
    """At most `limit` winners: a longer list is cut at random by a cryptographic generator (secrets), the
    order of the list is kept."""
    if len(winners) <= limit:
        return list(winners)
    rng = rng or secrets.SystemRandom()
    keep = sorted(rng.sample(range(len(winners)), limit))
    return [winners[i] for i in keep]


def build(template: str, emoji: str, emoji_entity: dict[str, Any] | None,
          winners: list[str] | None = None) -> tuple[str, Entities]:
    """The text of the target post and its entities: `{e}` - the emoji (a custom one gets its entity at every
    place), `{winners}` - one per line."""
    out, ents = "", []
    for part in _MARK.split(template):
        if part == "{e}":
            if emoji_entity is not None:
                ents.append({**emoji_entity, "offset": units(out), "length": units(emoji)})
            out += emoji
        elif part == "{winners}":
            out += "\n".join(winners or [])
        else:
            out += part
    return out, ents
