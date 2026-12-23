"""«⭐ Content» 4.0 (D-BOT-16, D-CBC-18): the steps that 3.0 has not. On - /cbc 4.0, off - /cbc 3.0.

«Создать рассылку» → «Рассылка» | «Один раз».
    Один раз    the dialog of 3.0 with no question «Как часто»: the address … the link → the dates → the times
    Рассылка    the mailings there are and «Добавить рассылку»:
        the name → the address → the text (of CBC or a new one, kept as «<name>: текст») → the picture (of CBC or a new
        one, «<name> пикча») → the link → the regularity (buttons or words, CBC_rule) → the times → the approval of 3.0
The steps shared with 3.0 (the address, the text, the picture, the link, the preview, the approval) are in
`data/manager`; `draft["flow"]` (once | mail, NULL - 3.0) tells them where to go next, so a draft ends in the flow it
was begun in. /cbc_time_help and the other /cbc_… commands never touch the draft.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from autocash.bot import BOT_content as content
from autocash.bot.BOT_router import BotMessage
from autocash.bot.data import manager as M
from autocash.modules.combinator.CBC import CBC_contract as C

ONCE, MAIL = "once", "mail"
NEAREST = 3  # the next sends shown before the approval
QUICK = {"day": "каждый день", "week": "каждую неделю", "weekend": "все выходные", "month": "раз в месяц"}


# ---- the menus -----------------------------------------------------------------------------------------------------
async def kind_menu(msg: BotMessage) -> None:
    t = msg.cfg.content.texts
    await msg.send(t.create, markup={"inline": [[M._b(t.kind_mail, "km")], [M._b(t.kind_once, "ko")],
                                                [M._b(t.back, "c")]]}, edit=msg.msg_id, rule="bot.content.kind")


async def mail_menu(msg: BotMessage) -> None:
    t = msg.cfg.content.texts
    await msg.send(await content.board_text(msg.pool, msg.cfg, v4=True),
                   markup={"inline": [[M._b(t.add_mail, "ka")], [M._b(t.back, "n")]]}, edit=msg.msg_id,
                   rule="bot.content.mailings")


async def begin(msg: BotMessage) -> None:
    """«Добавить рассылку»: a new draft at the name."""
    await M._drop(msg)
    await msg.pool.execute("INSERT INTO bot_content_drafts (tg_id, step, target, chat_id, flow) "
                           "VALUES ($1, 'name', '', $2, $3)", msg.user.tg_id, msg.group, MAIL)
    await _ask(msg, msg.cfg.content.texts.ask_name, "name", msg.msg_id)


# ---- the steps -----------------------------------------------------------------------------------------------------
async def _ask(msg: BotMessage, text: str, step: str, edit: int | None,
               rows: list[list[dict[str, str]]] | None = None) -> None:
    await msg.send(text, markup={"inline": [*(rows or []), M._abort_row(msg)]}, edit=edit, rule=f"bot.content.{step}")


async def ask_every(msg: BotMessage, edit: int | None, error: str | None = None) -> None:
    t = msg.cfg.content.texts
    rows = [[M._b(title, f"e:{code}")] for code, title in t.every.items()]
    await _ask(msg, error or t.ask_every, "every", edit, rows)


async def ask_times(msg: BotMessage, edit: int | None, spec: dict[str, Any]) -> None:
    """The times a day that fit the regularity («3 раза в день» - three), and «Свое время»."""
    cfg = msg.cfg.content
    rows = [[M._b(f"{cfg.texts.day_times[n]} ({', '.join(clocks)})", f"cl:{n}")]
            for n, clocks in cfg.day_presets.items() if C.rule.fits(spec, int(n))]
    await _ask(msg, cfg.texts.ask_times_first if spec["k"] == "hours" else cfg.texts.ask_times, "times", edit,
               [*rows, [M._b(cfg.texts.own_time, "cc")]])


async def typed(msg: BotMessage, draft: dict[str, Any]) -> bool:
    """A message at a step of 4.0; False - the step is not of this file."""
    step = draft["step"]
    if step == "name":
        name, error = C.mailings.name_of(msg.text)
        if name is not None and await C.mailings.named(msg.pool, name):
            name, error = None, msg.cfg.content.texts.name_taken
        if name is None:
            await _ask(msg, error, "name", None)
            return True
        await M._set(msg, name=name, step="target")
        await M.ask_target(msg, None, "tm", abort=True)
        return True
    if step == "target":
        await M.ask_target(msg, None, "tm", abort=True)
        return True
    if step == "every":
        await every(msg, msg.text, None)
        return True
    if step == "times":
        await times(msg, draft, msg.text)
        return True
    return False


async def every(msg: BotMessage, text: str, edit: int | None) -> None:
    """The regularity is given: then the times, or - when it goes by the clock - the approval."""
    try:
        spec = C.rule.parse_every(text)
    except C.rule.RuleError as exc:
        await ask_every(msg, None, str(exc))
        return
    if C.rule.needs_clock(spec):
        await M._set(msg, rule=json.dumps(spec), clocks=[], step="times")
        await ask_times(msg, edit, spec)
        return
    await _ready(msg, spec, ())


async def times(msg: BotMessage, draft: dict[str, Any], text: str) -> None:
    spec = rule_of(draft)
    try:
        clocks = C.rule.parse_clocks(text)
        C.rule.check(spec, clocks)
    except C.rule.RuleError as exc:
        await _ask(msg, str(exc), "times", None)
        return
    await _ready(msg, spec, clocks)


async def _ready(msg: BotMessage, spec: dict[str, Any], clocks: tuple[str, ...]) -> None:
    rule = C.rule.build(spec, clocks, datetime.now(UTC), msg.cfg.content.timezone)
    await M._set(msg, rule=json.dumps(rule), clocks=list(clocks), step="confirm")
    await M.preview(msg)


def rule_of(draft: dict[str, Any]) -> dict[str, Any]:
    value = draft["rule"]
    return dict(json.loads(value) if isinstance(value, str) else value or {})


async def stale(msg: BotMessage, draft: dict[str, Any]) -> bool:
    """The first day of the mailing is over since the preview: its schedule is counted and shown again."""
    spec, clocks = rule_of(draft), tuple(draft["clocks"] or ())
    fresh = C.rule.build(spec, clocks, datetime.now(UTC), msg.cfg.content.timezone)
    if fresh == spec:
        return False
    await M._set(msg, rule=json.dumps(fresh))
    await msg.send(msg.cfg.content.texts.recounted, rule="bot.content.recounted")
    await M.preview(msg)
    return True


def when_lines(msg: BotMessage, draft: dict[str, Any]) -> list[str]:
    """The name, the schedule in words and the nearest sends."""
    t, zone = msg.cfg.content.texts, ZoneInfo(msg.cfg.content.timezone)
    rule, clocks = rule_of(draft), tuple(draft["clocks"] or ())
    at, nearest = datetime.now(UTC), []
    for _ in range(NEAREST):
        found = C.rule.next_moment(rule, clocks, at, msg.cfg.content.timezone)
        if found is None:
            break
        at = found
        nearest.append(f"{at.astimezone(zone):%d.%m.%Y %H:%M}")
    return [t.name_line.format(name=draft["name"]), C.rule.describe(rule, clocks),
            t.nearest_line.format(dates=", ".join(nearest))]


# ---- the buttons ---------------------------------------------------------------------------------------------------
async def press_menu(msg: BotMessage, what: str, parts: list[str]) -> bool:
    """The buttons that need no draft; False - not of this file."""
    if what == "km":
        await M._drop(msg)
        await mail_menu(msg)
    elif what == "ko":
        await M._drop(msg)
        await M.ask_target(msg, msg.msg_id, "to")
    elif what == "ka":
        await begin(msg)
    elif what == "to" and len(parts) == 2:
        await M.pick_target(msg, parts[1], ONCE)
    else:
        return False
    return True


async def press(msg: BotMessage, draft: dict[str, Any], what: str, parts: list[str]) -> bool:
    """The buttons of the steps; False - not of this file."""
    step, value = draft["step"], parts[1] if len(parts) == 2 else ""
    cfg = msg.cfg.content
    if what == "tm":
        if step == "target":
            await M.pick_target(msg, value, MAIL)
    elif what == "e":
        if step == "every" and value in QUICK:
            await every(msg, QUICK[value], msg.msg_id)
    elif what == "cl":
        if step == "times" and value in cfg.day_presets and C.rule.fits(rule_of(draft), int(value)):
            clocks = tuple(sorted(cfg.day_presets[value]))
            await msg.send(", ".join(clocks), edit=msg.msg_id, rule="bot.content.chosen")
            await _ready(msg, rule_of(draft), clocks)
    elif what == "cc":
        if step == "times":
            await _ask(msg, cfg.texts.ask_own_time, "times", msg.msg_id)
    else:
        return False
    return True
