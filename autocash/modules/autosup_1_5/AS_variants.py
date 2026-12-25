"""Variants of the player texts (D-AS-43): one player does not get the same text of a stage again while it has unseen
ones. The randomizer is `secrets.SystemRandom` - the one of CBC (CBC_contest.pick): the OS entropy, no seed to guess.

`pick` takes the variants of a pool (a stage code; RO - the hold phrases; BOT-HANDOVER / BOT-OFFHOURS - the bot),
leaves those the player has not seen yet, and picks one at random. When every variant was seen the round starts
again: the seen ones are forgotten, the last shown is not taken first.
"""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from typing import Any

RNG = secrets.SystemRandom()


def choose(variants: Sequence[str], seen: Sequence[str]) -> tuple[str, bool]:
    """(the text, whether the round starts again); `seen` - newest first."""
    fresh = [v for v in variants if v not in set(seen)]
    if fresh:
        return RNG.choice(fresh), False
    last = seen[0] if seen else None
    return RNG.choice([v for v in variants if v != last] or list(variants)), True


async def pick(db: Any, tg_id: int, pool: str, variants: Sequence[str]) -> str:
    """One of `variants` for the player, noted as seen; a single variant goes as is, nothing is noted."""
    unique = list(dict.fromkeys(v for v in variants if v))
    if len(unique) <= 1:
        return unique[0] if unique else ""
    rows = await db.fetch("SELECT text FROM as15_seen WHERE tg_id = $1 AND pool = $2 ORDER BY at DESC",
                          tg_id, pool)
    text, again = choose(unique, [r["text"] for r in rows])
    if again:
        await db.execute("DELETE FROM as15_seen WHERE tg_id = $1 AND pool = $2", tg_id, pool)
    await db.execute("INSERT INTO as15_seen (tg_id, pool, text) VALUES ($1, $2, $3) "
                     "ON CONFLICT (tg_id, pool, text) DO UPDATE SET at = now()", tg_id, pool, text)
    return text
