"""Who writes to the bot (D-BOT-3): the user and his role are those of Role Manager (`rm_v_users`, the common database
of Autocash); the bot keeps no list of users. A person Role Manager does not know is `user`.

Roles of the bot are the roles of RM brought to the folders of `data/`: user_vip → user, casher_polygon → casher.
`bot_views` keeps only the view of the bot of admin / dev (/bot role <role>); rights always come from the RM role.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ROLES: tuple[str, ...] = ("user", "casher", "support", "manager", "admin", "dev")
LEVEL: dict[str, int] = {"user": 0, "casher": 1, "support": 2, "manager": 3, "admin": 4, "dev": 4}
FROM_RM: dict[str, str] = {"user_vip": "user", "casher_polygon": "casher"}
DEFAULT_ROLE = "user"


def bot_role(rm_role: str | None) -> str:
    role = FROM_RM.get(rm_role or "", rm_role or DEFAULT_ROLE)
    return role if role in LEVEL else DEFAULT_ROLE


@dataclass(frozen=True, slots=True)
class BotUser:
    tg_id: int
    username: str | None
    role: str  # the role of Role Manager, brought to the roles of the bot: rights
    view_role: str | None  # /bot role <role>: the bot is shown as for this role; None - as for `role`
    rm_role: str | None = None  # the role in Role Manager as it is (casher_polygon, user_vip); None - unknown to RM
    content: bool = False  # the mark content of Role Manager: makes the mailings of «⭐ Content» (D-BOT-10)

    @property
    def active_role(self) -> str:
        return self.view_role or self.role

    @property
    def level(self) -> int:
        return LEVEL.get(self.role, 0)


def can_content(user: BotUser) -> bool:
    """«⭐ Content» (D-BOT-10): the mark content, or admin / dev (by the RM role)."""
    return user.content or above_manager(user)


def above_manager(user: BotUser) -> bool:
    """/bot role is for roles above manager: admin and dev, by the RM role."""
    return user.level > LEVEL["manager"]


async def load(pool: Any, tg_id: int) -> BotUser:
    row = await pool.fetchrow(
        "SELECT u.role, nullif(u.username, '') AS username, coalesce(u.content, false) AS content, v.view_role "
        "FROM (SELECT $1::bigint AS tg_id) x "
        "LEFT JOIN rm_v_users u ON u.tg_id = x.tg_id LEFT JOIN bot_views v ON v.tg_id = x.tg_id", tg_id)
    return BotUser(tg_id, row["username"], bot_role(row["role"]), row["view_role"], row["role"], row["content"])


async def set_view(pool: Any, tg_id: int, role: str | None) -> None:
    if role is None:
        await pool.execute("DELETE FROM bot_views WHERE tg_id = $1", tg_id)
        return
    await pool.execute("INSERT INTO bot_views (tg_id, view_role) VALUES ($1, $2) ON CONFLICT (tg_id) DO UPDATE "
                       "SET view_role = EXCLUDED.view_role, updated_at = now()", tg_id, role)


# ---- the player behind a TGID (Role Manager, players) -----------------------------------------------------------
_PLAYER_TGS = ("SELECT $1::bigint AS tg UNION SELECT n2.value::bigint FROM players_v_nodes n1 "
               "JOIN players_v_nodes n2 ON n2.player_id = n1.player_id AND n2.kind = 'tg' "
               "WHERE n1.kind = 'tg' AND n1.value = $1::text")


async def is_scamer(pool: Any, tg_id: int) -> bool:
    """The mark scamer (D-RM-21): on this TGID or on any TGID of his player."""
    return bool(await pool.fetchval(
        f"SELECT EXISTS (SELECT 1 FROM rm_v_users WHERE scamer AND tg_id IN ({_PLAYER_TGS}))", tg_id))


async def mel_ids(pool: Any, tg_id: int) -> list[str]:
    """The MelIDs of his player (players)."""
    rows = await pool.fetch(
        "SELECT DISTINCT n2.value FROM players_v_nodes n1 JOIN players_v_nodes n2 ON n2.player_id = n1.player_id "
        "AND n2.kind = 'mel' WHERE n1.kind = 'tg' AND n1.value = $1::text ORDER BY n2.value LIMIT 5", str(tg_id))
    return [str(r["value"]) for r in rows]
