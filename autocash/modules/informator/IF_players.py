"""IF: the list of players typed in the bot → TGIDs (D-IF-1).

Every number is looked for as a MelID first (players), then as a TGID (players, Role Manager). A MelID gives the TGID
of its player: the one of his active links seen last. A number that is neither is «not found»: no command goes for it,
the report lists it. Reads only the views of the owners (`players_v_*`, `rm_v_users`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_SPLIT = re.compile(r"[,;\n\r]+")
_THOUSANDS = re.compile(r"^\d{1,3}(?:[   ]\d{3})+$")  # «1 537 287»: a MelID written with spaces


@dataclass(frozen=True, slots=True)
class Player:
    ref: str  # as typed (digits)
    tg: int


def tokens(text: str) -> list[str]:
    """The numbers of a typed list: separated by commas, semicolons, new lines or spaces; spaces of thousands stay
    inside a number; a token that is not a number is skipped. The order is kept, repeats go."""
    out: list[str] = []
    for piece in _SPLIT.split(text):
        piece = piece.strip()
        if not piece:
            continue
        parts = [re.sub(r"\s", "", piece)] if _THOUSANDS.match(piece) else piece.split()
        for part in parts:
            part = part.strip("#№.:()")
            if part.isdigit() and part not in out:
                out.append(part)
    return out


async def resolve(pool: Any, items: list[str]) -> tuple[list[Player], list[str]]:
    """(the players with a TGID, in the order typed, one TGID once; the numbers with no TGID)."""
    found: list[Player] = []
    missing: list[str] = []
    seen: set[int] = set()
    for ref in items:
        tg = await _by_mel(pool, ref)
        if tg is None:
            tg = await _by_tg(pool, ref)
        if tg is None:
            missing.append(ref)
        elif tg not in seen:
            seen.add(tg)
            found.append(Player(ref, tg))
    return found, missing


async def _by_mel(pool: Any, ref: str) -> int | None:
    row = await pool.fetchrow(
        "SELECT t.value::bigint AS tg FROM players_v_nodes n "
        "JOIN players_v_nodes t ON t.player_id = n.player_id AND t.kind = 'tg' "
        "LEFT JOIN players_v_links l ON l.tg_id = t.value::bigint AND l.state = 'active' "
        "WHERE n.kind = 'mel' AND n.value = $1 ORDER BY l.last_seen DESC NULLS LAST, t.value::bigint LIMIT 1", ref)
    return int(row["tg"]) if row is not None else None


async def _by_tg(pool: Any, ref: str) -> int | None:
    if len(ref) > 15:
        return None
    tg = int(ref)
    known = await pool.fetchval(
        "SELECT EXISTS (SELECT 1 FROM players_v_nodes WHERE kind = 'tg' AND value = $1) "
        "OR EXISTS (SELECT 1 FROM rm_v_users WHERE tg_id = $2)", ref, tg)
    return tg if known else None


async def vip(pool: Any) -> list[Player]:
    """The players with the role user_vip (Role Manager)."""
    rows = await pool.fetch("SELECT tg_id FROM rm_v_users WHERE role = 'user_vip' ORDER BY tg_id")
    return [Player(str(r["tg_id"]), int(r["tg_id"])) for r in rows]
