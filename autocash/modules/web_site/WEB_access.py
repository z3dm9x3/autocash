"""WEB: who sees what on the site (D-WEB-11): the sections, the table «роль - раздел» and the rights of a person.

Used by the site (every request) and by the module `web_site` (who may get a code). The table is
`<data>/site_access.json`: {"<row>": ["<section>", ...]}; a row that is not there has its default. A row is a role of
`rm_roles`, or `content` - the mark content of Role Manager. The rows admin and dev are always whole: nobody can lock
himself out.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FILE = "site_access.json"
SWITCH = "webtg"  # /web tg on | off
FLAG = "web_tg.on"  # follows the switch: the site knows its login without the database
SECTIONS: dict[str, str] = {
    "rucash": "RUCASH", "content": "Content", "tickets": "Создать тикет", "templates": "Шаблоны",
    "kassas": "Список касс", "database": "База данных", "afterburner": "Afterburner", "accounts": "Accounts",
    "support": "Support", "switches": "Переключатели", "changelog": "Что нового", "commands": "Команды из поиска"}
ALL = frozenset(SECTIONS)
BOSSES = frozenset({"admin", "dev"})
CONTENT = "content"
DEFAULTS: dict[str, frozenset[str]] = {
    CONTENT: frozenset({"content"}),
    "manager": frozenset({"tickets", "kassas"}),
    "support": ALL - {"switches", "accounts", "content"}}


class AccessError(ValueError):
    """The table is wrong: the text is the answer."""


def load(data_dir: Path) -> dict[str, frozenset[str]]:
    """The rows that were changed. A broken file is an error: nobody but admin and dev gets in by a guess."""
    try:
        raw = json.loads((data_dir / FILE).read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise AccessError("Файл доступов испорчен") from exc
    if not isinstance(raw, dict) or not all(isinstance(v, list) for v in raw.values()):
        raise AccessError("Файл доступов испорчен")
    return {str(k): ALL & {str(x) for x in v} for k, v in raw.items()}


def row_of(table: dict[str, frozenset[str]], row: str) -> frozenset[str]:
    return ALL if row in BOSSES else table.get(row, DEFAULTS.get(row, frozenset()))


def save(data_dir: Path, row: str, section: str, on: bool) -> bool:
    """One cell; False - it was so already."""
    if row in BOSSES:
        raise AccessError("Доступ admin и dev не меняется")
    if section not in ALL:
        raise AccessError("Такого раздела нет")
    table = load(data_dir)
    old = row_of(table, row)
    new = old | {section} if on else old - {section}
    if new == old:
        return False
    table[row] = new
    path = data_dir / FILE
    tmp = path.with_name(FILE + ".tmp")
    tmp.write_text(json.dumps({k: sorted(v) for k, v in sorted(table.items())}, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)
    return True


def sections(table: dict[str, frozenset[str]], role: str | None, content: bool, code: str | None) -> frozenset[str]:
    """What a person sees. A manager with the mark content and no code is only of Content; everyone else with the mark
    has both."""
    if role in BOSSES:
        return ALL
    own = row_of(table, role) if role else frozenset()
    if not content:
        return own
    marked = row_of(table, CONTENT)
    return marked if role == "manager" and not code else own | marked


@dataclass(frozen=True, slots=True)
class Person:
    """Who is signed in. `tg_id` None - by the common password: everything, as before D-WEB-11."""

    tg_id: int | None
    name: str
    role: str
    open: frozenset[str]

    @property
    def boss(self) -> bool:
        return self.role in BOSSES


STAFF_SQL = "SELECT tg_id, username, role, manager_code, coalesce(content, false) AS content FROM rm_v_users "


async def staff(pool: Any, data_dir: Path) -> dict[int, str | None]:
    """Everybody who sees at least one section -> the username the base knows (often none)."""
    table = load(data_dir)
    rows = {r for r in {*table, *DEFAULTS, *BOSSES} if r != CONTENT and row_of(table, r)}
    found = await pool.fetch(STAFF_SQL + "WHERE tg_id IS NOT NULL AND (role = ANY($1::text[]) OR content)", list(rows))
    return {int(r["tg_id"]): r["username"] for r in found
            if sections(table, r["role"], r["content"], r["manager_code"])}
