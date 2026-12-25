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
          "cashcard": ("ck_",), "autosup_1_0": ("as1_",), "autosup_1_5": ("as15_",),
          "focus": ("fc_",), "silent_seeker": ("ss_",),
          "quickcast2": ("qk2_",), "quickkast": ("qk_",)}
# consumer module -> its folder (its own submodules are part of it): every folder of autocash/modules and the bot, found
# by itself - a new module is watched from its first file (2026-12-15: check_reader, drop were outside a fixed list).
MODULES = {p.name: f"modules/{p.name}" for p in sorted((ROOT / "modules").iterdir())
           if p.is_dir() and not p.name.startswith(("_", "."))} | {"bot": "bot"}
# Not converted yet: module -> objects. Empty since TZ-14 step 5.4 (AS 1.0, the bot and TS, 2026-12-15).
EXCEPTIONS: dict[str, set[str]] = {}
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
    """On the contracts: Cashcard, Index, ORS (release 1); RM, SS, CBC, orders, players, QK (release 2); AS 1.0, the
    bot and TS (release 3, with TZ-13). Criterion 3 of TZ-14: the list is empty."""
    assert EXCEPTIONS == {}


# ---- TZ-15 (D-ARCH-4): another module is imported only through its contract file -------------------------------
CONTRACT = re.compile(r"^(?:[A-Z]+|orders|players)_contract$")
IMPORT_EXCEPTIONS: dict[str, set[str]] = {}  # module -> "autocash.modules.<other>.<file>" not converted yet


def _owner_of(dotted: str) -> str | None:
    parts = dotted.split(".")
    if dotted.startswith("autocash.modules.") and len(parts) >= 3:
        return parts[2]
    if dotted.startswith("autocash.bot"):
        return "bot"
    return None


def test_modules_import_only_the_contracts_of_other_modules() -> None:
    bad = []
    for me, folder in MODULES.items():
        allowed = IMPORT_EXCEPTIONS.get(me, set())
        for path in (ROOT / folder).rglob("*.py"):
            if any(part.endswith("_tests") or part == "tests" or part == "conftest.py" for part in path.parts):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                targets: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    # from autocash.modules.X import F | from autocash.modules.X.SUB import SUB_contract (CBC, D-BOT-10)
                    if _owner_of(node.module) not in (None, me) and node.module.count(".") >= 2:
                        targets = [f"{node.module}.{a.name}" for a in node.names]  # from autocash.modules.X import F
                    else:
                        targets = [node.module]
                elif isinstance(node, ast.Import):
                    targets = [a.name for a in node.names]
                for target in targets:
                    owner = _owner_of(target)
                    if owner in (None, me) or target == "autocash.modules.api" or target in allowed:
                        continue
                    if owner == "api" or any(CONTRACT.match(part) for part in target.split(".")[3:]):
                        continue
                    bad.append(f"{path.relative_to(ROOT)}:{node.lineno}: {target}")
    assert bad == [], "imports of other modules not through their contract:\n" + "\n".join(sorted(set(bad)))


def test_import_exceptions_are_empty() -> None:
    """Criterion 2 of TZ-15: no exceptions left."""
    assert IMPORT_EXCEPTIONS == {}
