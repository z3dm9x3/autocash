"""EW: the counts of /endwork by the Moscow day and the half-hour, for the charts of the site (tab Support, D-WEB-13).

The definitions are those of `EW_module.count_day`, and the sums of a day are its numbers (EW_test_stats.py):
  * a pair (account, private chat of a player) counts once a day;
  * `answered` - the account wrote in the day; `night` - of them, the first message of the player in the day came out
    of the working hours of the account; `unresolved` - the player wrote in the day, the account did not;
  * the half-hour of a pair (0-47) - of the first message of the player in the day; he did not write - of the first
    answer of the account;
  * a topic - an appeal of Ticket System (not debug, not merged) by the half-hour it was opened.
Only numbers leave this file: no chat, no player. One query for the whole of [start, end), the day is a group.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from autocash.core.pool.hours import Schedule
from autocash.modules.autosup_1_0.EW.EW_module import MSK, OPERATOR_MODULES

PAIRS_SQL = """
WITH others AS (
    SELECT tg_id FROM rm_v_users WHERE is_bot OR role NOT IN ('user', 'user_vip', 'guest')
    UNION SELECT account_id FROM accounts
), answered AS (
    SELECT account_id, chat_id, (at AT TIME ZONE 'Europe/Moscow')::date AS day, min(at) AS at FROM (
        SELECT account_id, chat_id, msg_date AS at FROM messages
        WHERE chat_id > 0 AND sender_id = account_id AND origin = 'human' AND event = 'new'
          AND msg_date >= $1 AND msg_date < $2
        UNION ALL
        SELECT coalesce(account_id, dialog_account_id), chat_id, finished_at FROM outbound_tasks
        WHERE chat_id > 0 AND module = ANY($3::text[]) AND action IN ('send', 'forward') AND status = 'delivered'
          AND finished_at >= $1 AND finished_at < $2) x
    WHERE account_id IS NOT NULL AND chat_id NOT IN (SELECT tg_id FROM others)
    GROUP BY 1, 2, 3
), wrote AS (
    SELECT account_id, chat_id, (msg_date AT TIME ZONE 'Europe/Moscow')::date AS day, min(msg_date) AS at
    FROM messages
    WHERE chat_id > 0 AND sender_id = chat_id AND event = 'new' AND msg_date >= $1 AND msg_date < $2
      AND chat_id NOT IN (SELECT tg_id FROM others)
    GROUP BY 1, 2, 3
)
SELECT account_id, a.at AS answer_at, w.at AS first_at
FROM answered a FULL JOIN wrote w USING (account_id, chat_id, day)
"""

TOPICS_SQL = """
SELECT at::date AS day, (extract(hour FROM at) * 2 + floor(extract(minute FROM at) / 30))::int AS half,
       category, how, count(*) AS n, count(*) FILTER (WHERE found) AS found
FROM (SELECT opened_at AT TIME ZONE 'Europe/Moscow' AS at, category, coalesce(case_type, '') LIKE 'HOW2%' AS how,
             subject_id IS NOT NULL AS found
      FROM ts_v_appeals WHERE opened_at >= $1 AND opened_at < $2 AND NOT debug AND status <> 'merged') t
GROUP BY 1, 2, 3, 4
"""


@dataclass
class DayCells:
    """A Moscow day: (half-hour, account) -> [answered, night, unresolved]; (half-hour, category, «how to») ->
    [appeals, of them with the order found]."""
    cells: dict[tuple[int, int], list[int]] = field(default_factory=dict)
    topics: dict[tuple[int, str, bool], list[int]] = field(default_factory=dict)

    @property
    def answered(self) -> int:
        return sum(c[0] for c in self.cells.values())


async def count_cells(pool: Any, start: datetime, end: datetime,
                      schedule: Callable[[int], Schedule]) -> dict[date, DayCells]:
    """The days of [start, end) that have anything; `schedule(account)` - its working hours, as in `count_day`."""
    pairs = await pool.fetch(PAIRS_SQL, start, end, list(OPERATOR_MODULES))
    out = await asyncio.to_thread(_cells, pairs, schedule)  # tens of thousands of rows for a long period
    if await pool.fetchval("SELECT to_regclass('ts_v_appeals') IS NULL"):
        return out  # no store of appeals: no topics
    for r in await pool.fetch(TOPICS_SQL, start, end):
        out.setdefault(r["day"], DayCells()).topics[(r["half"], r["category"], r["how"])] = [r["n"], r["found"]]
    return out


def _cells(pairs: list[Any], schedule: Callable[[int], Schedule]) -> dict[date, DayCells]:
    out: dict[date, DayCells] = {}
    schedules: dict[int, Schedule] = {}
    for r in pairs:
        account, first = int(r["account_id"]), r["first_at"]
        local = (first or r["answer_at"]).astimezone(MSK)
        cell = out.setdefault(local.date(), DayCells()).cells.setdefault(
            (local.hour * 2 + local.minute // 30, account), [0, 0, 0])
        if r["answer_at"] is None:
            cell[2] += 1
            continue
        cell[0] += 1
        if first is not None:
            if account not in schedules:
                schedules[account] = schedule(account)
            cell[1] += not schedules[account].is_open(first)
    return out
