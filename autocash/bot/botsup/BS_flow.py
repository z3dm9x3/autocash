"""Botsup (BS, D-BOT-5): the appeals of the bot led by the engine of Autosup 1.0 - the same stages, transitions,
searches and regulations as in a private dialog of the pool; what differs is the channel.

- Start: a button of the menu with `action: flow` opens an appeal of AS 1.0 (`origin = 'bot'`, status `open`, the
  account - the bot) and enters its `stage` (DOP-FIND, WW-FIND, HOW2DOP-INSTR, HOW2WW-INSTR).
- The engine writes to the player through `BotChannel.say`: a stage of `botsup.buttons` gets its buttons (the answer
  yes / no or a choice - the result of the stage at once, `Engine.press`); every message but those of `bare` ends with
  the row «« Назад» / «Позвать оператора». A typed answer is read as in AS 1.0.
- «Назад»: the previous step - the question asked before (the stack `fields.bs_stack` of the stages that ask);
  no such - the appeal is closed (`back`) and the menu it was started from is shown.
- «Позвать оператора» - HANDOVER at once. Every handover (HANDOVER of the engine: the button, «да, остались
  вопросы», no scenario, an error) → `BotChannel.handover`: «Передал ваш вопрос оператору» (+ `off_hours` out of the
  operator hours), the reply keyboard «Закрыть обращение», the card in `botincome`. Then the appeal is the operator's
  as one opened by «Позвать оператора» in the menu.
- Data of the buttons: `bs:<appeal>:<stage>:<result>`; `_back`, `_op` - «Назад», «Позвать оператора». A button of an
  older step (the appeal is in another stage) does nothing.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from autocash.bot import BOT_card, BOT_menu
from autocash.bot.BOT_config import BotButton, BotConfig
from autocash.bot.BOT_router import BotMessage
from autocash.core import logcard
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.pool import hours as AS_accounts
from autocash.modules.autosup_1_0 import AS_api, AS_variants
from autocash.modules.autosup_1_0.AS_engine import fields_of

ORIGIN = "bot"
PRESS = "bs:"
BACK = "_back"
OPERATOR = "_op"
HANDOVER = "HANDOVER"
DEBUG_ROLE = "asdebug"  # the cards of debug appeals go there, not to botincome / botlog (D-BOT-6)
TEST_PRIORITY = 10  # the messages of the tests: the lowest priority of the Outbox (customer 2026-12-08)
_CLOSED_RU = {"done": "решено ботом", "ignored": "игрок не ответил", "new_question": "новый вопрос — новое обращение",
              "back": "игрок нажал «Назад»", "menu": "игрок выбрал другой пункт меню"}


def data(appeal_id: int, stage: str, result: str) -> str:
    return f"{PRESS}{appeal_id}:{stage}:{result}"


def parse(value: str) -> tuple[int, str, str] | None:
    if not value.startswith(PRESS):
        return None
    parts = value[len(PRESS):].split(":")
    if len(parts) != 3 or not parts[0].isdigit():
        return None
    return int(parts[0]), parts[1], parts[2]


def asks(cfg: BotConfig, stage: Any) -> bool:
    """A step «Назад» returns to: a stage with buttons or a question of AS 1.0."""
    return stage.code in cfg.botsup.buttons or stage.action == "ask"


def markup(msg: BotMessage, appeal_id: int, stage: str) -> dict[str, Any] | None:
    bs = msg.cfg.botsup
    if stage in bs.bare:
        return None
    rows: list[list[dict[str, Any]]] = [[{"text": b.text, "data": data(appeal_id, stage, b.result)} for b in row]
                                        for row in bs.buttons.get(stage, [])]
    rows.append(BOT_menu.nav(msg, data(appeal_id, stage, BACK), data(appeal_id, stage, OPERATOR)))
    return {"inline": rows}


def off_hours(cfg: BotConfig, at: datetime | None = None) -> bool:
    """Out of the operator hours (MSK) now."""
    schedule = AS_accounts.parse({"work_hours": cfg.botsup.operator_hours})
    return not schedule.is_open(at or datetime.now(UTC))


async def variant(msg: BotMessage, pool: str, texts: str | list[str]) -> str:
    """One of the variants of a bot text the player has not seen yet (AS_variants, D-AS-43)."""
    return await AS_variants.pick(msg.pool, msg.user.tg_id, pool, [texts] if isinstance(texts, str) else texts)


async def with_hours(msg: BotMessage, text: str) -> str:
    """`text` and, out of the operator hours, «Ответ поступит…» (a variant)."""
    if not off_hours(msg.cfg):
        return text
    return f"{text}\n{await variant(msg, 'BOT-OFFHOURS', msg.texts.off_hours)}"


class BotChannel:
    """The channel of the appeals `origin = 'bot'` for the engine of AS 1.0 (AS_api.CHANNELS)."""

    def __init__(self, message: Callable[[int, int], Awaitable[BotMessage]]) -> None:
        self.message = message  # (bot, player) -> a BotMessage to write to the player from the bot

    async def say(self, row: Any, stage: Any, text: str) -> None:
        appeal_id = int(row["id"])
        msg = await self.message(int(row["account_id"]), int(row["tg_id"]))
        if row["debug"]:
            text = f"🧪 {text}"
        if asks(msg.cfg, stage):
            await msg.pool.execute(
                "UPDATE as1_appeals SET fields = jsonb_set(fields, '{bs_stack}', "
                "coalesce(fields->'bs_stack', '[]'::jsonb) || to_jsonb($2::text)) "
                "WHERE id = $1 AND coalesce(fields->'bs_stack'->>-1, '') <> $2", appeal_id, stage.code)
        stamp = int(datetime.now(UTC).timestamp() * 1000)
        await msg.send(text, markup=markup(msg, appeal_id, stage.code), rule=f"bs.{stage.code}",
                       dedup_key=f"bs:{appeal_id}:{stage.code}:{stamp}", **_prio(row))

    async def handover(self, row: Any) -> None:
        """The appeal went to the operator: the player is told, the card goes to the income (botincome)."""
        appeal_id = int(row["id"])
        msg = await self.message(int(row["account_id"]), int(row["tg_id"]))
        text = await with_hours(msg, await variant(msg, "BOT-HANDOVER", msg.texts.handover))
        await msg.send(text, markup={"keyboard": [[msg.texts.close_button]]},
                       rule="bs.handover", dedup_key=f"bs:{appeal_id}:handover", **_prio(row))
        if row["debug"]:
            await debug_card(msg, appeal_id, "передано оператору (инком)")
        else:
            await BOT_card.send(msg, appeal_id)

    async def closed(self, row: Any, how: str) -> None:
        """The bot closed the appeal itself (no operator): its card into the groups `log_role` (botlog); no such
        group yet - nothing (the bot is not added there yet)."""
        appeal_id = int(row["id"])
        msg = await self.message(int(row["account_id"]), int(row["tg_id"]))
        what = _CLOSED_RU.get(how, how)
        if row["debug"]:
            await debug_card(msg, appeal_id, f"закрыто: {what}")
            return
        card = await BOT_card.build(msg.pool, appeal_id, msg.bot_id, BOT_card.bot_username(msg))
        card.kind = logcard.SUCCESS if how == "done" else logcard.INFO
        card.rows.insert(len(card.rows) - 1, ("итог", [what]))  # the text stays last
        text, entities = card.render()
        for chat_id in groups_of(msg, msg.cfg.botsup.log_role):
            await msg.send(text, rule="bs.log", chat_id=chat_id, entities=entities,
                           dedup_key=f"bs:log:{appeal_id}:{chat_id}")


def _prio(row: Any) -> dict[str, Any]:
    return {"priority": TEST_PRIORITY} if row["debug"] else {}


def groups_of(msg: BotMessage, role: str) -> list[int]:
    svc = msg.services
    rt = svc.runtime()
    return [c for c, (accounts, _) in sorted(svc.chats().items())
            if c < 0 and msg.bot_id in accounts and rt.group_role(c) == role]


async def debug_card(msg: BotMessage, appeal_id: int, what: str) -> None:
    """A card of a debug appeal: into the groups asdebug (by any account of the pool there), never to the
    income or the log of the live work."""
    card = await BOT_card.build(msg.pool, appeal_id, msg.bot_id, BOT_card.bot_username(msg))
    card.rows.insert(len(card.rows) - 1, ("итог", [what]))  # the text stays last
    if isinstance(card.title, str):
        card.title = f"🧪 debug · {card.title}"
    text, entities = card.render()
    svc = msg.services
    rt = svc.runtime()
    for chat_id in [c for c in sorted(svc.chats()) if c < 0 and rt.group_role(c) == DEBUG_ROLE]:
        await svc.outbox(OutboundDraft(chat_id=chat_id, text=text, entities=entities, rule="bs.debug.card",
                                       kind="notify", priority=TEST_PRIORITY,
                                       dedup_key=f"bs:dbg:{appeal_id}:{what}:{chat_id}"),
                         "bot")


# ---- the flow of user ----------------------------------------------------------------------------------------------
async def start(msg: BotMessage, button: BotButton, parent: BotButton | None) -> None:
    """A button `action: flow`: a new appeal led by AS 1.0 from `button.stage` (an open one of botsup is closed)."""
    mod = AS_api.bound()
    if mod is None:
        await msg.send(msg.texts.unavailable, rule="bs.unavailable")
        return
    async with mod.session(msg.user.tg_id, msg.bot_id) as engine:
        current = await AS_api.active_bot(msg.pool, msg.user.tg_id, msg.bot_id)
        if current is not None and current["status"] == "operator":
            await msg.send(msg.texts.appeal_exists, rule="bot.appeal.exists")
            return
        if current is not None:
            await engine.close(int(current["id"]), "menu")
        debug = mod.debug.state(msg.user.tg_id, msg.bot_id) is not None  # /bsd (D-BOT-6)
        appeal_id = await engine.open(msg.user.tg_id, msg.bot_id, button.stage, origin=ORIGIN, debug=debug, fields={
            "bot_reason": button.title, "bot_menu": parent.code if parent is not None else ""})
        await engine.jump(appeal_id, button.stage, button.category, button.case_type, f"бот: {button.title}")


async def press(msg: BotMessage) -> bool:
    """A button of a step of botsup (`bs:…`); False - not such a button."""
    parsed = parse(msg.data or "")
    if parsed is None:
        return False
    appeal_id, stage, result = parsed
    mod = AS_api.bound()
    if mod is None:
        return True
    async with mod.session(msg.user.tg_id, msg.bot_id) as engine:
        row = await engine.appeal(appeal_id)
        if (row is None or int(row["tg_id"]) != msg.user.tg_id or row["origin"] != ORIGIN
                or row["status"] != "open"):
            return True
        if result == OPERATOR:
            await engine.enter(appeal_id, HANDOVER, note="кнопка «Позвать оператора»")
        elif row["stage"] != stage:
            pass  # a button of an older step
        elif result == BACK:
            await back(msg, engine, row)
        else:
            await engine.press(appeal_id, stage, result)
    return True


async def back(msg: BotMessage, engine: Any, row: Any) -> None:
    """«Назад»: the question before this step again; none - the appeal closed and its menu shown."""
    appeal_id = int(row["id"])
    f = fields_of(row)
    stack = [str(s) for s in f.get("bs_stack", [])]
    if stack and stack[-1] == row["stage"]:
        stack.pop()
    if stack:
        await msg.pool.execute("UPDATE as1_appeals SET fields = fields || jsonb_build_object('bs_stack', "
                               "$2::jsonb) WHERE id = $1", appeal_id, json.dumps(stack))
        await engine.jump(appeal_id, stack[-1], row["category"], row["case_type"], "кнопка «Назад»")
        return
    await engine.close(appeal_id, "back")
    await BOT_menu.show(msg, str(f.get("bot_menu", "")))


async def operator(msg: BotMessage, appeal: Any) -> None:
    """«Позвать оператора» of the menu while an appeal of botsup is open: it goes to the operator."""
    mod = AS_api.bound()
    if mod is None:
        return
    async with mod.session(msg.user.tg_id, msg.bot_id) as engine:
        row = await engine.appeal(int(appeal["id"]))
        if row is not None and row["status"] == "open":
            await engine.enter(int(row["id"]), HANDOVER, note="кнопка «Позвать оператора»")


async def drop(msg: BotMessage, appeal: Any) -> None:
    """Another item of the menu chosen: the open appeal of botsup is closed (`menu`)."""
    mod = AS_api.bound()
    if mod is None:
        return
    async with mod.session(msg.user.tg_id, msg.bot_id) as engine:
        row = await engine.appeal(int(appeal["id"]))
        if row is not None and row["status"] == "open":
            await engine.close(int(row["id"]), "menu")


async def take(msg: BotMessage, appeal: Any) -> None:
    """A message of the player in an appeal of botsup: the engine reads it as in AS 1.0."""
    mod = AS_api.bound()
    if mod is None:
        return
    async with mod.session(msg.user.tg_id, msg.bot_id) as engine:
        await engine.take(int(appeal["id"]), msg.msg_id, msg.at, msg.text, msg.media_type, msg.file_name)
