"""The flow of the role manager (D-BOT-10): the menu «Меню менеджера» → «⭐ Content» (the mark content, or admin / dev).

⭐ Content → «Создать рассылку» | «Лист рассылок». A mailing, step by step (the buttons edit the message of the step;
a typed answer gets the next step as a new message):

    Выберете адрес      the addresses of `cbc.content_targets` (RUCASH Bot, RUCASH Promo #4, TESTCASH Promo #5)
    Выберете пикчу      a picture of CBC (button «🖼 №N»), any file attached; «Без картинки»; a photo with a caption is
                        the text too
    Введите текст       a text of CBC (button «📝 №N …»), or the text as sent or forwarded, with its formatting
                        (`bot_inbox`)
    Пришлите ссылку     «Стандартная ссылка» (of the address), a link of the mailings of CBC (button «🔗 …»), a link,
                        or «-» - none
    Как часто рассылка? Однократно → the time (24 buttons or hh / hh:mm; gone today - tomorrow, the group is told);
                        Утром и вечером / В середине дня / Три раза в день - every day at the times of the config;
                        Раз в неделю → the day (Пн…Пт) → the time
    the post as it goes, «Утверждаем» / «Отмена» → a run of CBC (CBC_contract.create) | the draft goes.

«N отмена» - the mailing N is taken off. The list is pinned (BOT_content.tick). Data of the buttons: `ct:…`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from autocash.bot import BOT_content as content
from autocash.bot import BOT_informator as informator
from autocash.bot import BOT_users as users
from autocash.bot.BOT_router import BotMessage, is_start, stub
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.informator import IF_contract as IF

PRESS = "ct:"
STEPS = ("pic", "text", "link", "freq", "day", "time", "confirm")


def _b(text: str, data: str) -> dict[str, str]:
    return {"text": text, "data": PRESS + data}


async def handle(msg: BotMessage) -> None:
    if users.above_manager(msg.user):  # «ℹ️ Informator ℹ️» of admin / dev (D-IF-1)
        if msg.data is not None and msg.data.startswith(informator.PRESS):
            await informator.press(msg, msg.data)
            return
        if msg.data is None and not is_start(msg.text) and await informator.typed(msg):
            return
        if (msg.data is None and is_start(msg.text)) or (msg.data is not None and msg.data.startswith(PRESS)):
            await IF.store.drop(msg.pool, msg.user.tg_id)  # Content takes over: no draft of IF is left to catch text
    if not users.can_content(msg.user):
        if msg.data is None:
            await msg.send(stub(msg))
        return
    if msg.data is not None:
        await press(msg, msg.data)
        return
    text = msg.text.strip()
    m = content.CANCEL.match(text)
    if m is not None:
        await content.watch(msg.pool, msg.user.tg_id)
        await msg.send(await content.cancel(msg.pool, msg.cfg, int(m.group(1)), msg.user.tg_id),
                       rule="bot.content.cancel")
        return
    draft = await _draft(msg)
    if draft is not None and not is_start(text) and await typed(msg, draft):
        return
    await main_menu(msg)


# ---- the menus -----------------------------------------------------------------------------------------------------
async def main_menu(msg: BotMessage, edit: int | None = None) -> None:
    t = msg.cfg.content.texts
    rows = [[_b(t.button, "c")]]
    if users.above_manager(msg.user):
        rows.append(informator.button())
    await msg.send(t.manager_menu, markup={"inline": rows}, edit=edit, rule="bot.manager.menu")


async def content_menu(msg: BotMessage, fresh: bool = False) -> None:
    t = msg.cfg.content.texts
    rows = [[_b(t.create, "n")], [_b(t.list_button, "l")], [_b(t.add_source, "s")], [_b(t.back, "mm")]]
    await msg.send(t.menu, markup={"inline": rows}, edit=None if fresh else msg.msg_id, rule="bot.content.menu")


async def show_list(msg: BotMessage) -> None:
    await content.watch(msg.pool, msg.user.tg_id)
    await msg.send(await content.board_text(msg.pool, msg.cfg), rule="bot.content.list")


# ---- the draft -----------------------------------------------------------------------------------------------------
async def _draft(msg: BotMessage) -> dict[str, Any] | None:
    row = await msg.pool.fetchrow("SELECT * FROM bot_content_drafts WHERE tg_id = $1", msg.user.tg_id)
    return dict(row) if row is not None else None


async def _set(msg: BotMessage, **values: Any) -> None:
    sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(values))
    await msg.pool.execute(f"UPDATE bot_content_drafts SET {sets}, updated_at = now() WHERE tg_id = $1",
                           msg.user.tg_id, *values.values())


async def _drop(msg: BotMessage) -> None:
    await msg.pool.execute("DELETE FROM bot_content_drafts WHERE tg_id = $1", msg.user.tg_id)


def _abort_row(msg: BotMessage) -> list[dict[str, str]]:
    return [_b(msg.cfg.content.texts.abort, "x")]


# ---- the steps -----------------------------------------------------------------------------------------------------
async def ask_target(msg: BotMessage) -> None:
    t = msg.cfg.content.texts
    rows = [[_b(tgt.title, f"t:{tgt.code}")] for tgt in await C.targets(msg.pool)]
    await msg.send(t.ask_target, markup={"inline": [*rows, [_b(t.back, "c")]]}, edit=msg.msg_id,
                   rule="bot.content.target")


def _rows(buttons: list[dict[str, str]], per_row: int) -> list[list[dict[str, str]]]:
    return [buttons[i:i + per_row] for i in range(0, len(buttons), per_row)]


async def ask_pic(msg: BotMessage, edit: int | None) -> None:
    t = msg.cfg.content.texts
    pics = [_b(t.pic_item.format(n=p.id), f"p:{p.id}") for p in await C.pics(msg.pool, msg.cfg.content.pick)]
    await msg.send(t.ask_pic, markup={"inline": [*_rows(pics, 5), [_b(t.no_pic, "np")], _abort_row(msg)]},
                   edit=edit, rule="bot.content.pic")


async def ask_text(msg: BotMessage, edit: int | None) -> None:
    t = msg.cfg.content.texts
    texts = [[_b(t.text_item.format(n=x.id, line=x.label)[:60], f"tx:{x.id}")]
             for x in await C.texts(msg.pool, msg.cfg.content.pick)]
    await msg.send(t.ask_text, markup={"inline": [*texts, _abort_row(msg)]}, edit=edit, rule="bot.content.text")


async def ask_link(msg: BotMessage, edit: int | None, again: bool = False) -> None:
    t = msg.cfg.content.texts
    links = [[_b(t.link_item.format(link=x.label.removeprefix("https://"))[:60], f"ln:{x.id}")]
             for x in await C.links(msg.pool, msg.cfg.content.pick)]
    draft = await _draft(msg)
    tgt = await C.target(msg.pool, draft["target"]) if draft is not None else None
    default = [[_b(t.default_link, "dl")]] if tgt is not None and tgt.link else []  # a new address has none yet
    await msg.send(t.bad_link if again else t.ask_link,
                   markup={"inline": [*default, *links, _abort_row(msg)]}, edit=edit, rule="bot.content.link")


async def ask_freq(msg: BotMessage, edit: int | None) -> None:
    t = msg.cfg.content.texts
    rows = [[_b(title, f"f:{code}")] for code, title in t.freq.items()]
    await msg.send(t.ask_freq, markup={"inline": [*rows, _abort_row(msg)]}, edit=edit, rule="bot.content.freq")


async def ask_day(msg: BotMessage, edit: int | None) -> None:
    t = msg.cfg.content.texts
    await msg.send(t.ask_day, markup={"inline": [[_b(d, f"d:{i}") for i, d in enumerate(t.days)], _abort_row(msg)]},
                   edit=edit, rule="bot.content.day")


async def ask_time(msg: BotMessage, edit: int | None, again: bool = False) -> None:
    t = msg.cfg.content.texts
    hours = [_b(f"{h:02d}", f"h:{h}") for h in range(24)]
    rows = [hours[i:i + 6] for i in range(0, 24, 6)]
    await msg.send(t.bad_time if again else t.ask_time, markup={"inline": [*rows, _abort_row(msg)]}, edit=edit,
                   rule="bot.content.time")


async def typed(msg: BotMessage, draft: dict[str, Any]) -> bool:
    """A message of the user at a step: True - taken by the draft."""
    step, text = draft["step"], msg.text.strip()
    if step == "pic":
        if msg.media_type is None:
            await msg.send(msg.cfg.content.texts.pic_again, rule="bot.content.pic")
            return True
        plain, entities = await content.raw_text(msg.pool, msg.user.tg_id, msg.msg_id, msg.text)
        await _set(msg, pic_msg=msg.msg_id, pic_type=msg.media_type, cbc_pic=None)
        if plain.strip():  # a picture with a caption: the caption is the text
            await _set(msg, plain=plain, entities=_json(entities), step="link")
            await ask_link(msg, None)
        else:
            await _set(msg, step="text")
            await ask_text(msg, None)
        return True
    if step == "text":
        plain, entities = await content.raw_text(msg.pool, msg.user.tg_id, msg.msg_id, msg.text)
        if not plain.strip():
            await ask_text(msg, None)
            return True
        await _set(msg, plain=plain, entities=_json(entities), step="link")
        await ask_link(msg, None)
        return True
    if step == "link":
        ok, link = content.link_of(text)
        if not ok:
            await ask_link(msg, None, again=True)
            return True
        await _set(msg, link=link, link_set=True, step="freq")
        await ask_freq(msg, None)
        return True
    if step == "source":
        await add_source(msg)
        return True
    if step == "time":
        clock = content.clock_of(text)
        if clock is None:
            await ask_time(msg, None, again=True)
            return True
        await chosen_time(msg, draft, clock)
        return True
    return False  # buttons are waited for: the menu


async def chosen_time(msg: BotMessage, draft: dict[str, Any], clock: str) -> None:
    if draft["freq"] == "once":
        at, moved = content.once_date(clock, datetime.now(UTC), msg.cfg.content.timezone)
        await _set(msg, clock=clock, on_date=at.date(), moved=moved, step="confirm")
    else:
        await _set(msg, clock=clock, step="confirm")
    await preview(msg)


async def add_source(msg: BotMessage) -> None:
    """«Добавить источник»: a text, a picture, a link or an address of Content is registered in CB Content (its card
    in cbcdb); an address is looked for 10 seconds, then CBC goes on."""
    t = msg.cfg.content.texts
    user = msg.user.tg_id
    plain, entities = await content.raw_text(msg.pool, user, msg.msg_id, msg.text)
    kind, value = content.source_of(plain, msg.media_type)
    answers: list[str] = []
    try:
        if kind == "pic":
            await C.add_pic(msg.pool, author=user, bot_id=msg.bot_id, chat=user, msg=msg.msg_id,
                            media_type=msg.media_type or "photo")
            answers.append(t.added_pic)
            if plain.strip() and await C.add_text(msg.pool, author=user, plain=plain, entities=entities, chat=user,
                                                  msg=msg.msg_id) is not None:
                answers.append(t.added_text)  # a picture with a caption is both
        elif kind == "address":
            assert value is not None and msg.services is not None
            added = await C.add_source(msg.pool, msg.services, author=user, raw=value)
            if added.state == "found":
                answers.append({"бот": t.added_bot, "канал": t.added_channel}.get(added.what, t.added_group))
            elif added.state == "exists":
                answers.append(t.source_exists.format(title=added.title))
            else:
                answers.append(t.source_check)
        elif kind == "link":
            assert value is not None
            _, new = await C.add_link(msg.pool, author=user, url=value)
            answers.append(t.added_link if new else t.link_exists)
        else:
            added_text = await C.add_text(msg.pool, author=user, plain=plain, entities=entities, chat=user,
                                          msg=msg.msg_id)
            if added_text is None:
                await msg.send(t.ask_source, markup={"inline": [_abort_row(msg)]}, rule="bot.content.source")
                return
            answers.append(t.added_text)
    except Exception as exc:  # the dialog must not hang: the user is told, the draft goes
        await _drop(msg)
        await msg.send(t.no_source.format(error=type(exc).__name__), rule="bot.content.source.failed")
        raise
    await _drop(msg)
    for answer in answers:
        await msg.send(answer, rule="bot.content.source.added")
    await content_menu(msg, fresh=True)


def schedule_of(msg: BotMessage, draft: dict[str, Any]) -> C.Schedule:
    freq = draft["freq"]
    if freq == "once":
        return C.Schedule("once", (draft["clock"],), on=draft["on_date"])
    if freq == "week":
        return C.Schedule("weekly", (draft["clock"],), day=draft["day"])
    return C.Schedule("daily", tuple(msg.cfg.content.presets[freq]))


async def preview(msg: BotMessage) -> None:
    """The summary, then the post as it goes with «Утверждаем» / «Отмена»."""
    draft = await _draft(msg)
    if draft is None:
        return
    t = msg.cfg.content.texts
    tgt = await C.target(msg.pool, draft["target"])
    if tgt is None:
        await _drop(msg)
        await msg.send(t.expired, rule="bot.content.expired")
        return
    sched = schedule_of(msg, draft)
    summary = t.summary.format(target=tgt.title, when=sched.describe())
    if draft["moved"]:
        summary += "\n" + t.moved.format(time=draft["clock"], date=f"{draft['on_date']:%d.%m}")
    await msg.send(summary, rule="bot.content.summary")
    composed = C.compose(tgt, draft["plain"] or "", _entities(draft["entities"]), draft["link"])
    text, entities = composed.shown()
    rows: list[list[dict[str, str]]] = []
    if composed.button_url:
        rows.append([{"text": C.BUTTON, "url": composed.button_url}])
    rows.append([_b(t.approve, "ok"), _b(t.cancel, "no")])
    media: tuple[int, int] | None = (msg.user.tg_id, int(draft["pic_msg"])) if draft["pic_msg"] else None
    if draft["cbc_pic"] is not None:
        media = await C.pic_card(msg.pool, int(draft["cbc_pic"]))  # the card in cbcdb: the bot is there
    draft_msg = OutboundDraft(
        chat_id=msg.user.tg_id, text=text, entities=entities or None, rule="bot.content.preview",
        kind="client_reply", via_account=msg.bot_id, sender="bot", markup={"inline": rows},
        media_chat_id=media[0] if media else None, media_msg_id=media[1] if media else None,
        dedup_key=f"bot:content:preview:{msg.user.tg_id}:{draft['updated_at'].timestamp()}")
    assert msg.services is not None and msg.services.outbox is not None
    await msg.services.outbox(draft_msg, "bot")


async def approve(msg: BotMessage) -> None:
    t = msg.cfg.content.texts
    draft = await _draft(msg)
    if draft is None or draft["step"] != "confirm":
        await msg.send(t.expired, rule="bot.content.expired")
        return
    tgt = await C.target(msg.pool, draft["target"])
    if tgt is None:
        await _drop(msg)
        await msg.send(t.expired, rule="bot.content.expired")
        return
    composed = C.compose(tgt, draft["plain"] or "", _entities(draft["entities"]), draft["link"])
    pic = (msg.user.tg_id, int(draft["pic_msg"]), draft["pic_type"] or "photo") if draft["pic_msg"] else None
    try:
        created = await C.create(msg.pool, author=msg.user.tg_id, bot_id=msg.bot_id, tgt=tgt, composed=composed,
                                 schedule=schedule_of(msg, draft), pic=pic, now=datetime.now(UTC),
                                 tz=msg.cfg.content.timezone, pic_id=draft["cbc_pic"])
    except ValueError as exc:  # CommandError: the time of a once mailing is gone meanwhile
        await msg.send(t.failed.format(error=exc), rule="bot.content.failed")
        await _set(msg, step="time")
        await ask_time(msg, None)
        return
    await _drop(msg)
    await content.watch(msg.pool, msg.user.tg_id)
    await msg.send(f"{t.approved}\n№{created.run_id}", rule="bot.content.approved")
    if draft["moved"] and msg.services is not None:
        group = content.work_group(msg.services, msg.cfg)
        if group is not None:
            await msg.send(t.passed_group.format(n=created.run_id, time=draft["clock"],
                                                 date=f"{draft['on_date']:%d.%m}"),
                           chat_id=group, rule="bot.content.passed", dedup_key=f"bot:content:passed:{created.run_id}")


# ---- the buttons ---------------------------------------------------------------------------------------------------
async def press(msg: BotMessage, data: str) -> None:
    if not data.startswith(PRESS):
        return
    parts = data[len(PRESS):].split(":")
    t = msg.cfg.content.texts
    what = parts[0]
    if what in ("mm", "c", "l", "s"):
        draft = await _draft(msg)
        if draft is not None and draft["step"] == "source":
            await _drop(msg)  # the menu is left: the next message is not a source
    if what == "mm":
        await main_menu(msg, edit=msg.msg_id)
        return
    if what == "c":
        await content_menu(msg)
        return
    if what == "l":
        await show_list(msg)
        return
    if what == "s":
        await msg.pool.execute(
            "INSERT INTO bot_content_drafts (tg_id, step, target) VALUES ($1, 'source', '') "
            "ON CONFLICT (tg_id) DO UPDATE SET step = 'source', target = '', updated_at = now()", msg.user.tg_id)
        await msg.send(t.ask_source, markup={"inline": [_abort_row(msg)]}, edit=msg.msg_id, rule="bot.content.source")
        return
    if what == "n":
        await _drop(msg)
        await ask_target(msg)
        return
    if what == "t" and len(parts) == 2:
        picked = await C.target(msg.pool, parts[1])
        if picked is None:
            await ask_target(msg)
            return
        if not picked.ready:  # added in the bot, not found yet (⚠️)
            await msg.send(t.pending_pick, rule="bot.content.pending")
            return
        await msg.pool.execute(
            "INSERT INTO bot_content_drafts (tg_id, step, target) VALUES ($1, 'pic', $2) ON CONFLICT (tg_id) DO UPDATE "
            "SET step = 'pic', target = EXCLUDED.target, pic_msg = NULL, pic_type = NULL, cbc_pic = NULL, "
            "plain = NULL, entities = NULL, link = NULL, link_set = false, freq = NULL, day = NULL, clock = NULL, "
            "on_date = NULL, moved = false, updated_at = now()", msg.user.tg_id, parts[1])
        await ask_pic(msg, msg.msg_id)
        return
    if what == "x":
        await _drop(msg)
        await msg.send(t.cancelled, edit=msg.msg_id, rule="bot.content.cancelled")
        return
    draft = await _draft(msg)
    if draft is None:
        await msg.send(t.expired, rule="bot.content.expired")
        return
    if what == "no":
        await _drop(msg)
        await msg.send(t.cancelled, rule="bot.content.cancelled")
        return
    if what == "ok":
        await approve(msg)
        return
    step = draft["step"]
    if what == "np" and step == "pic":
        await _set(msg, step="text", pic_msg=None, cbc_pic=None)
        await ask_text(msg, msg.msg_id)
    elif what == "p" and step == "pic" and len(parts) == 2 and parts[1].isdigit():
        n = int(parts[1])
        if await C.pic_card(msg.pool, n) is None:
            await ask_pic(msg, msg.msg_id)
            return
        await _set(msg, step="text", pic_msg=None, cbc_pic=n)
        await msg.send(t.chosen_pic.format(n=n), edit=msg.msg_id, rule="bot.content.chosen")
        await ask_text(msg, None)
    elif what == "tx" and step == "text" and len(parts) == 2 and parts[1].isdigit():
        found = await C.text(msg.pool, int(parts[1]))
        if found is None or not found[0].strip():
            await ask_text(msg, msg.msg_id)
            return
        await _set(msg, plain=found[0], entities=_json(found[1]), step="link")
        await msg.send(t.chosen_text.format(n=int(parts[1])), edit=msg.msg_id, rule="bot.content.chosen")
        await ask_link(msg, None)
    elif what == "ln" and step == "link" and len(parts) == 2 and parts[1].isdigit():
        chosen = await C.link(msg.pool, int(parts[1]))
        if chosen is None:
            await ask_link(msg, msg.msg_id)
            return
        await _set(msg, link=chosen, link_set=True, step="freq")
        await msg.send(t.link_item.format(link=chosen), edit=msg.msg_id, rule="bot.content.chosen")
        await ask_freq(msg, None)
    elif what == "dl" and step == "link":
        tgt = await C.target(msg.pool, draft["target"])
        await _set(msg, link=tgt.link if tgt is not None else None, link_set=True, step="freq")
        await ask_freq(msg, msg.msg_id)
    elif what == "f" and step == "freq" and len(parts) == 2 and parts[1] in t.freq:
        freq = parts[1]
        if freq == "once":
            await _set(msg, freq=freq, step="time")
            await ask_time(msg, msg.msg_id)
        elif freq == "week":
            await _set(msg, freq=freq, step="day")
            await ask_day(msg, msg.msg_id)
        elif freq in msg.cfg.content.presets:
            await _set(msg, freq=freq, step="confirm")
            await msg.send(t.freq[freq], edit=msg.msg_id, rule="bot.content.chosen")
            await preview(msg)
    elif what == "d" and step == "day" and len(parts) == 2 and parts[1].isdigit() and int(parts[1]) < len(t.days):
        await _set(msg, day=int(parts[1]), step="time")
        await ask_time(msg, msg.msg_id)
    elif what == "h" and step == "time" and len(parts) == 2 and parts[1].isdigit() and int(parts[1]) < 24:
        clock = f"{int(parts[1]):02d}:00"
        await msg.send(clock, edit=msg.msg_id, rule="bot.content.chosen")
        await chosen_time(msg, draft, clock)


def _json(entities: list[dict[str, Any]]) -> str:
    return json.dumps(entities, ensure_ascii=False)


def _entities(value: Any) -> list[dict[str, Any]]:
    data = json.loads(value) if isinstance(value, str) else value
    return list(data or [])
