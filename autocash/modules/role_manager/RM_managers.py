"""RM: the managers (D-RM-32) - the code (danil) by any spelling (Данил, ДАНИЛ, danil), no case.

The case is folded in Python: PostgreSQL with the locale C does not lower Cyrillic.
"""

from __future__ import annotations

from typing import Any


def fold(name: str) -> str:
    return " ".join(name.split()).casefold()


async def manager_codes(pool: Any) -> dict[str, str]:
    """Every spelling of rm_v_managers (code, name, aliases), folded -> the code."""
    codes: dict[str, str] = {}
    for r in await pool.fetch("SELECT code, name, aliases FROM rm_v_managers"):
        for spelling in (r["code"], r["name"], *(r["aliases"] or ())):
            codes.setdefault(fold(spelling), str(r["code"]))
    return codes


def manager_code(codes: dict[str, str], name: str | None) -> str | None:
    """The code of `name`; unknown - the name itself, folded (a group set before the list); empty - None."""
    if not name or not name.strip():
        return None
    return codes.get(fold(name), fold(name))
