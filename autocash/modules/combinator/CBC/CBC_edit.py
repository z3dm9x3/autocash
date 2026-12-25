"""CBC: a mailing of Content edited in the bot (D-CBC-20) - its picture, text and links; the number, the name, the
address, the schedule and the pause stay.

The bot only asks (`cbc.runs.edit_req`, `ask`); the worker of CBC does it at its next tick (CBC_module._edit_request): a
send that waits in the Outbox is taken back and made anew, a send on its way ends first. Used through CBC_contract.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from autocash.modules.combinator.CBC.CBC_links import ELinks
from autocash.modules.combinator.CBC.CBC_text import Entities

SWITCH = "cbcedit"  # the switch of the registry: the buttons of «Лист рассылок»
LIVE = "how = 'content' AND kind = 'post' AND state IN ('queued', 'paused') AND cancel_req IS NULL"
COLUMNS = ("plain", "entities", "src_entities", "elinks", "link", "button_url", "pic_id", "pic_src",
           "button_text", "button_color")
JSON_COLUMNS = ("entities", "src_entities", "elinks")
KEPT = ("button_text", "button_color")  # set on the site only: an edit that says nothing (None) keeps them (D-CBC-25)
APPENDED = "\n\nУчаствовать"  # what `compose` added to a text for a bot before D-CBC-20


@dataclass(frozen=True, slots=True)
class Source:
    """A mailing as it was typed: what the steps of the edit begin with."""
    run_id: int
    name: str | None
    target: str  # the code of the address
    plain: str
    entities: Entities
    link: str | None
    elinks: ELinks
    pic_id: int | None
    pic_src: str | None


def loads(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def is_on(svc: Any) -> bool:
    return svc is not None and bool(svc.switches.is_on(SWITCH))


async def source(pool: Any, run_id: int) -> Source | None:
    """None - no such mailing of Content, or it is over. An edit not done yet counts as done."""
    row = await pool.fetchrow(f"SELECT * FROM cbc.runs WHERE id = $1 AND {LIVE}", run_id)
    if row is None:
        return None
    now = {**{c: loads(row[c]) if c in JSON_COLUMNS else row[c] for c in COLUMNS}, **(loads(row["edit_req"]) or {})}
    plain = now["plain"] or ""
    entities = now["src_entities"] if now["src_entities"] is not None else now["entities"]
    if now["src_entities"] is None and now["link"] and not now["button_url"] and plain.endswith(APPENDED):
        plain = plain.removesuffix(APPENDED)
        size = len(plain.encode("utf-16-le")) // 2
        entities = [e for e in entities or [] if int(e["offset"]) + int(e["length"]) <= size]
    return Source(int(row["id"]), row["name"], row["ctarget"] or "", plain, list(entities or []), now["link"],
                  list(now["elinks"] or []), now["pic_id"], now["pic_src"])


async def ask(conn: Any, run_id: int, author: int, values: dict[str, Any]) -> bool:
    """False - the mailing is over meanwhile."""
    if any(values[c] is None for c in KEPT):
        row = await conn.fetchrow(f"SELECT {', '.join(KEPT)}, edit_req FROM cbc.runs WHERE id = $1", run_id)
        now = {} if row is None else {**{c: row[c] for c in KEPT}, **(loads(row["edit_req"]) or {})}
        values = {**values, **{c: now.get(c) for c in KEPT if values[c] is None}}
    body = json.dumps({**{c: values[c] for c in COLUMNS}, "author": author}, ensure_ascii=False)
    return await conn.fetchval(f"UPDATE cbc.runs SET edit_req = $2::jsonb WHERE id = $1 AND {LIVE} RETURNING id",
                               run_id, body) is not None
