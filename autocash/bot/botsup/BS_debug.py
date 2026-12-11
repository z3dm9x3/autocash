"""Botsup: the debug mode /bsd (D-BOT-6) - the mode /asd of Autosup 1.0 in the bot, on the same group asdebug.

A tester (the role support and higher in Role Manager) writes /bsd to the bot. His appeals of botsup are then marked
`debug`: the deposits and the withdrawals are the cards of the groups asdebug (whoever they name), the regulations and
the waits are short (30 min of a deposit → 120 s, 48 h of a withdrawal → 180 s, the silence of a reply → 3 s, a timer
→ 10 s, a timeout → 30 s), the messages are marked 🧪 and have the lowest priority of the Outbox (10), the cards of the
income and of the log go to asdebug, nothing is written to players or to the flags of orders.

    /bsd [on]       on (fast)            /bsd off       off, the debug appeals deleted
    /bsd restart    the current debug appeal deleted
    /bsd info       the card of the appeal (stage, timers, fields, journal)
    /bsd as <MelID|off>   the MelID «Ваш ID — …?» asks about (no players needed)
"""

from __future__ import annotations

from typing import Any

from autocash.bot import BOT_users as users
from autocash.bot.BOT_router import Send
from autocash.bot.BOT_users import BotUser
from autocash.modules.autosup_1_0 import AS_api, AS_debug

MARK = AS_debug.MARK
HELP = (f"{MARK} Ботсап debug:\n/bsd — включить (заявки и выводы — карточки группы asdebug, регламенты 30 мин → 120 с, "
        "48 ч → 180 с)\n/bsd off — выключить, удалить отладочные обращения\n/bsd restart — удалить текущее обращение\n"
        "/bsd info — карточка обращения\n/bsd as <MelID|off> — MelID игрока для «Ваш ID — …?»")


async def command(user: BotUser, bot_id: int, args: list[str], send: Send) -> None:
    if users.LEVEL.get(user.role, 0) < users.LEVEL["support"]:
        return  # not a command for players: silence (AGENTS.md, rule 9)
    mod = AS_api.bound()
    if mod is None:
        await send(f"{MARK} AS 1.0 не загружен")
        return
    word = args[0].lower() if args else "on"
    tg = user.tg_id
    debug = mod.debug
    key = f"bsd:{word}"
    async with mod.session(tg, bot_id):
        st = debug.state(tg, bot_id)
        if word == "on":
            if st is None:
                await debug.pool.execute("INSERT INTO as1_debug (tg_id, account_id, fast) VALUES ($1, $2, true) "
                                         "ON CONFLICT (tg_id, account_id) DO UPDATE SET fast = true", tg, bot_id)
                debug.states[(tg, bot_id)] = AS_debug.State(fast=True)
                live = await AS_api.active_bot(debug.pool, tg, bot_id)
                if live is not None and not live["debug"]:
                    await mod.engine.close(int(live["id"]), "debug")
            await send(f"{MARK} Отладка ботсапа включена.\n\n{HELP}", priority=10)
        elif st is None:
            await send(f"{MARK} Отладка выключена. Включить: /bsd", priority=10)
        elif word == "off":
            ids = [int(r["id"]) for r in await debug.pool.fetch(
                "SELECT id FROM as1_appeals WHERE tg_id = $1 AND account_id = $2 AND debug", tg, bot_id)]
            await debug._delete(ids)
            await debug.pool.execute("DELETE FROM as1_debug WHERE tg_id = $1 AND account_id = $2", tg, bot_id)
            debug.states.pop((tg, bot_id), None)
            await send(f"{MARK} Отладка выключена, удалено обращений: {len(ids)}", markup={"remove": True},
                       priority=10)
        elif word == "restart":
            gone = await debug.restart(tg, bot_id)
            await send(f"{MARK} " + (f"обращение #{gone} удалено" if gone else "обращения нет"),
                       markup={"remove": True}, priority=10)
        elif word == "info":
            await debug.info(tg, bot_id, key)
        elif word == "as":
            await _as(debug, st, tg, bot_id, args[1:], send)
        else:
            await send(HELP, priority=10)


async def _as(debug: Any, st: Any, tg: int, bot_id: int, rest: list[str], send: Send) -> None:
    if not rest or rest[0].lower() == "off":
        st.as_tg = st.as_mel = None
    else:
        st.as_tg, st.as_mel = None, rest[0]  # the MelID only: the orders stay the cards of asdebug
    await debug.pool.execute("UPDATE as1_debug SET as_tg = $3, as_mel = $4 WHERE tg_id = $1 AND account_id = $2",
                             tg, bot_id, st.as_tg, st.as_mel)
    await send(f"{MARK} as: " + (f"MelID {st.as_mel}" if st.as_mel else "выкл"), priority=10)
