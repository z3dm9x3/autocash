"""AS 1.5: live scenarios over the test drive (D-AS-34) - the test player writes, Autosup 1.5 on the tested account
answers; each step waits for the rules (`as15.<STAGE>`) of the answers it expects.

    python -m autocash.modules.autosup_1_5.AS_scenarios [имя …]     # all, or the named ones

The messages of the test player go through the test drive of Autosup 1.0 (`drive` of its contract): only the dialog of
the two accounts of its `drive_accounts` is used, 1.0 must be running. The tester must have
the debug mode on in that dialog (/asd15, /asd15 fast on). Results go to stdout and to the file of the live log.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import asyncpg

from autocash.modules.autosup_1_0 import AS_contract as AS10

PLAYER, TESTED = 8052249908, 8201927395  # Alex Support (the test player) -> Dmitry (the account under test)
PAUSE_S = 15.0  # between the steps: the tested account is a working one, its sends stay far below FloodWait
DEFAULT_ENV = Path(__file__).resolve().parents[4] / "secrets" / "AutoCash Secrets" / "pg.env"
LOG = Path(__file__).resolve().parents[3] / "knowledge" / "acceptance" / "as15_live_log.md"


def dsn(env: Path) -> str:
    if os.environ.get("AUTOCASH_PG_DSN"):
        return os.environ["AUTOCASH_PG_DSN"]
    for line in env.read_text("utf-8-sig").splitlines():
        if line.startswith("AUTOCASH_PG_DSN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("AUTOCASH_PG_DSN не найден")


@dataclass
class Step:
    text: str
    expect: list[str] = field(default_factory=list)  # rules of the answers, in any order; [] - none expected
    wait_s: float = 60.0


SCENARIOS: dict[str, list[Step]] = {
    "how2dop_thanks": [Step("/asd15 restart", ["as15.debug"], 90),
                       Step("Здравствуйте, как можно пополнить счет?", ["as15.HOW2DOP-INSTR", "as15.MORE"]),
                       Step("нет, спасибо", ["as15.BYE"])],
    "how2dop_trouble": [Step("/asd15 restart", ["as15.debug"], 90),
                        Step("Можно через вас пополнить депозит", ["as15.HOW2DOP-INSTR", "as15.MORE"]),
                        Step("не получается", ["as15.HELP"])],
    "how2dop_yes": [Step("/asd15 restart", ["as15.debug"], 90),
                    Step("хочу сделать депозит, как?", ["as15.HOW2DOP-INSTR", "as15.MORE"]),
                    Step("да", ["as15.HELP"])],
    "new_question": [Step("/asd15 restart", ["as15.debug"], 90),
                     Step("Расскажите как мне пополнять", ["as15.HOW2DOP-INSTR", "as15.MORE"]),
                     Step("а где мой вывод?", ["as15.WW-ASK-CODE"])],
    "how2ww": [Step("/asd15 restart", ["as15.debug"], 90),
               Step("Хочу вывести деньги, как?", ["as15.HOW2WW-INSTR", "as15.MORE"]),
               Step("спасибо", ["as15.BYE"])],
    "ww_unknown_code": [Step("/asd15 restart", ["as15.debug"], 90),
                        Step("где мой вывод", ["as15.WW-ASK-CODE"]),
                        Step("Zq9x", [])],
    "no_topic": [Step("/asd15 restart", ["as15.debug"], 90),
                 Step("Здравствуйте", ["as15.ASK-TOPIC"]),
                 Step("как пополнить?", ["as15.HOW2DOP-INSTR", "as15.MORE"])],
    "how2dop_variants": [Step("/asd15 restart", ["as15.debug"], 90),
                         Step("Сейчас можно пополнить етот телеграм рабочий да", ["as15.HOW2DOP-INSTR", "as15.MORE"]),
                         Step("ок спасибо", ["as15.BYE"])],
    "mixed": [Step("/asd15 restart", ["as15.debug"], 90),
              Step("хочу пополнить и вывести, бонус не пришёл", [])],
    "deposit_problem": [Step("/asd15 restart", ["as15.debug"], 90),
                        Step("Как долго пополнение? депозит не пришёл", ["as15.DOP-ASK-RECEIPT"])],
}


async def answers(conn: asyncpg.Connection, since: datetime) -> list[str]:
    return [str(r["rule"]) for r in await conn.fetch(
        "SELECT rule FROM outbound_tasks WHERE chat_id = $1 AND created_at >= $2 AND rule LIKE 'as15.%' "
        "AND rule <> 'as1.drive' ORDER BY id", PLAYER, since)]


async def run(conn: asyncpg.Connection, name: str, steps: list[Step]) -> tuple[bool, str]:
    notes = []
    for step in steps:
        since = await conn.fetchval("SELECT now()")
        await AS10.drive(conn, PLAYER, TESTED, step.text)
        deadline = time.monotonic() + step.wait_s
        got: list[str] = []
        while time.monotonic() < deadline:
            got = await answers(conn, since)
            if step.expect and all(e in got for e in step.expect):
                break
            await asyncio.sleep(2)
        bad = [e for e in step.expect if e not in got]
        if not step.expect:
            extra = [g for g in got if g != "as15.debug"]
            if extra:
                return False, f"«{step.text}»: не ждали ответа, пришло {extra}"
        elif bad:
            return False, f"«{step.text}»: нет {bad}, пришло {got}"
        notes.append(f"«{step.text}» → {', '.join(g for g in got if g != 'as15.debug') or '—'}")
        await asyncio.sleep(PAUSE_S)
    return True, "; ".join(notes)


async def main() -> None:
    names = sys.argv[1:] or list(SCENARIOS)
    conn = await asyncpg.connect(dsn(DEFAULT_ENV))
    lines = [f"\n### {datetime.now(UTC).astimezone():%Y-%m-%d %H:%M} — сценарии {', '.join(names)}\n"]
    passed = 0
    try:
        for name in names:
            ok, note = await run(conn, name, SCENARIOS[name])
            passed += ok
            line = f"- {'✅' if ok else '❌'} {name}: {note}"
            print(line, flush=True)
            lines.append(line)
    finally:
        await conn.close()
    lines.append(f"\nИтог: {passed} из {len(names)}\n")
    print(lines[-1])
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
