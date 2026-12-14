"""TZ-14, D-ARCH-1: a module reads the data of another module only through its contract views (`<owner>_v_*`) and
writes it only through the functions of the owner. The guard parses the SQL strings of every module.

EXCEPTIONS lists what is not converted yet; it only shrinks. A new direct reference fails the test with the file.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "autocash"
# owner module -> the prefixes of its tables
OWNERS = {"orders": ("orders_",), "players": ("players",), "role_manager": ("rm_",), "ticket_system": ("ts_",),
          "cashcard": ("ck_",), "autosup_1_0": ("as1_",), "focus": ("fc_",), "silent_seeker": ("ss_",),
          "quickcast2": ("qk2_",), "quickkast": ("qk_",)}
# consumer module -> its folder (its own submodules are part of it)
MODULES = {"cashcard": "modules/cashcard", "index": "modules/index", "orders": "modules/orders",
           "role_manager": "modules/role_manager", "silent_seeker": "modules/silent_seeker",
           "autosup_1_0": "modules/autosup_1_0", "ticket_system": "modules/ticket_system",
           "players": "modules/players", "focus": "modules/focus", "quickkast": "modules/quickkast",
           "quickcast2": "modules/quickcast2", "combinator": "modules/combinator", "bot": "bot",
           "saved_sync": "modules/saved_sync"}
# Not converted yet (TZ-14 step 5 order: AS1 / TS with TZ-13, then RM, SS; the rest after): module -> objects.
EXCEPTIONS: dict[str, set[str]] = {
    "autosup_1_0": {"orders_deposit_messages", "orders_deposits", "orders_kassas", "orders_paid", "orders_withdrawals",
                    "players", "players_links", "players_nodes", "rm_users", "ts_appeals", "ts_journal", "ts_search"},
    "bot": {"as1_appeals", "as1_case_types", "as1_categories", "as1_debug", "as1_drive", "as1_messages", "as1_stages",
            "orders_deposits", "orders_withdrawals", "players", "players_links", "players_nodes", "rm_users",
            "rm_groups", "bot_views"},
    "orders": {"players", "players_links", "rm_groups", "rm_history", "rm_users"},
    "players": {"rm_player_mel", "rm_users", "rm_players"},
    "quickcast2": {"rm_groups"},
    "quickkast": {"rm_groups"},
    "role_manager": {"orders_deposit_messages", "orders_withdrawals", "players_nodes", "orders_kassas",
                     "orders_requisites"},
    "silent_seeker": {"orders_deposit_messages", "orders_deposits", "orders_kassa_cashiers", "orders_kassa_senders",
                      "orders_kassas", "orders_requisites", "orders_withdrawals", "orders_history_chats", "rm_groups",
                      "rm_users"},
    "ticket_system": {"orders_deposit_messages", "orders_deposits", "orders_kassas", "orders_match",
                      "orders_withdrawals", "players_links", "players_nodes", "rm_users", "as_account_settings"},
    "combinator": {"rm_users"},
}
REF = re.compile(r"\b(FROM|JOIN|UPDATE|INTO|DELETE FROM)\s+([a-z_][a-z0-9_]*)\b")


def _owner(name: str, me: str) -> str | None:
    for owner, prefixes in OWNERS.items():
        if owner == me or (owner == "quickkast" and name.startswith("qk2_")):
            continue
        if any(name == p.rstrip("_") or name.startswith(p) for p in prefixes):
            return owner
    return None


def _strings(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(
                r"\b(SELECT|INSERT|UPDATE|DELETE)\b|^\s*(FROM|JOIN)\b", node.value):
            out.append((node.lineno, node.value))
    return out


def test_modules_use_only_the_contracts_of_other_modules() -> None:
    bad = []
    for me, folder in MODULES.items():
        allowed = EXCEPTIONS.get(me, set())
        for path in (ROOT / folder).rglob("*.py"):
            if any(part.endswith("_tests") or part == "tests" for part in path.parts):
                continue
            for line, text in _strings(path):
                for m in REF.finditer(text):
                    name = m.group(2)
                    owner = _owner(name, me)
                    if owner is None or "_v_" in name or name in allowed:
                        continue
                    bad.append(f"{path.relative_to(ROOT)}:{line}: {m.group(1)} {name} ({owner})")
    assert bad == [], "direct references to tables of other modules:\n" + "\n".join(sorted(set(bad)))


def test_converted_modules_have_no_exceptions() -> None:
    """Cashcard, Index and ORS (orders -> ck) are on the contracts already (TZ-14 step 5.1-5.3)."""
    assert "cashcard" not in EXCEPTIONS and "index" not in EXCEPTIONS
    assert not any(n.startswith("ck_") for n in EXCEPTIONS.get("orders", set()))
