"""CBC: /cbc send N (D-CBC-21) - a mailing of Content goes now, once more.

The send is a run of its own (`sched = 'once'`, no name), a copy of the mailing as it is: the schedule, the pause and
the next moment of the mailing stay. The worker of CBC sends it at its next tick as any other mailing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from autocash.modules.combinator.CBC import CBC_design as design
from autocash.modules.combinator.CBC.CBC_text import ONCE

_COPIED = ("chat_id, cmd_msg_id, cmd_account_id, how, plain, entities, src_entities, elinks, link, button_url, pic_id, "
           "pic_src, ctarget, button_text, button_color")


async def now(pool: Any, run_id: int, author: int, trace_id: Any, tz: str) -> str:
    """The answer to /cbc send N. The same command seen again (`trace_id`) sends nothing more."""
    async with pool.acquire() as conn, conn.transaction():
        # the row is locked: two commands at once make one send
        row = await conn.fetchrow("SELECT * FROM cbc.runs WHERE id = $1 AND kind = 'post' AND cancel_req IS NULL "
                                  "AND state IN ('queued', 'paused') FOR UPDATE", run_id)
        if row is None:
            return f"рассылки №{run_id} нет среди действующих, список: /cbc list"
        if row["how"] != "content":
            return f"№{run_id} создана командой /cbc, а не в боте — отправить её сейчас нельзя"
        what = f"рассылка №{run_id}" + (f" «{row['name']}»" if row["name"] else "")
        command = f"/cbc send {run_id}"
        if row["edit_req"] is not None:
            return f"{what}: применяется правка, повторите через несколько секунд"
        busy = await conn.fetchval("SELECT id FROM cbc.runs WHERE command = $1 AND state = 'queued' LIMIT 1", command)
        if busy is not None:
            return f"{what} уже отправляется (отправка №{busy})"
        if row["pic_src"] is not None:
            today = datetime.now(ZoneInfo(tz)).date()
            found = await design.of_day(conn, row["pic_src"], today)
            if found is None:
                return (f"{what} не отправлена: нет пикчи «{design.title(row['pic_src'])}» на {today:%d.%m} "
                        f"(файл {design.file_for(row['pic_src'], today)})")
            if found["card_msg"] is None:
                return f"{what} не отправлена: пикча {found['file_name']} ещё сохраняется, повторите позже"
        at = datetime.now(UTC)
        local = at.astimezone(ZoneInfo(tz))
        made = await conn.fetchval(
            f"INSERT INTO cbc.runs (trace_id, kind, author, confirmed_by, command, state, sched, son, clock, run_at, "
            f"{_COPIED}) SELECT $2::uuid, 'post', $3, $3, $4, 'queued', $5, $6, $7, $8, {_COPIED} "
            "FROM cbc.runs WHERE id = $1 ON CONFLICT (trace_id) DO NOTHING RETURNING id",
            run_id, str(trace_id), author, command, ONCE, local.date(), [f"{local:%H:%M}"], at)
    if made is None:
        return f"{what} уже отправлена этой командой"
    return f"📤 {what} отправляется сейчас (отправка №{made}), расписание не меняется"
