"""The flow of the role manager (D-BOT-10): the menu «Меню менеджера» → «⭐ Content» (the mark content, or admin / dev).

⭐ Content → «Создать рассылку» | «Лист рассылок». A mailing, step by step (the buttons edit the message of the step;
a typed answer gets the next step as a new message):

    Выберете адрес      the addresses of `cbc.content_targets` (RUCASH Bot, RUCASH Promo #4, TESTCASH Promo #5)
    Выберете пикчу      a picture of CBC (button «🖼 №N»), any file attached; «Без картинки»; a photo with a caption is
                        the text too
    Введите текст       a text of CBC (button «📝 №N …»), or the text as sent or forwarded, with its formatting
                        (`bot_inbox`)
    Пришлите ссылку     «Без ссылки», a link of the mailings of CBC (button «🔗 …»), a link,
                        or «-» - none
    Как часто рассылка? Однократно → the dates (Сегодня / Завтра or dd.mm[.yy[yy]], several) → the times;
                        Утром и вечером / В середине дня / Три раза в день - every day at the times of the config;
                        Раз в неделю → the days (Пн…Вс, several) → the times
    Выберете время      hours by buttons (several, ✅) and «Готово», or typed: 12, 15:30, 19:00
    the post as it goes (a message), then the schedule in words with «Утверждаем» / «Отмена» (another one) → a run of
    CBC per date / day (CBC_contract.create) | the draft goes.

Content 3.0 (D-BOT-12): the same dialog in the work group cbc (`group_handle`): /start there is «⭐ Content» with no
check of the role; the typed text is forwarded to cbcdb by the user account of the pool that reads the group (the
forward keeps custom emoji), and is a text of CBC with that card. A channel chosen - the rights of the pool there are
checked (a bot publishes, a user account edits): none - a warning, the dialog goes on.

The list with buttons and the edit of a mailing (D-BOT-17) - `BOT_edit.py`: the same steps, `flow` = 'edit'.

Content 4.0 (D-BOT-16): «Создать рассылку» → «Рассылка» | «Один раз» - `BOT_mailing.py`.

«N отмена» - the mailing N is taken off. The list is pinned (BOT_content.tick). Data of the buttons: `ct:…`.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from autocash.bot import BOT_board as board
from autocash.bot import BOT_content as content
from autocash.bot import BOT_edit as editing
from autocash.bot import BOT_informator as informator
from autocash.bot import BOT_mailing as mailing
from autocash.bot import BOT_users as users
from autocash.bot.BOT_router import BotMessage, is_start
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.informator import IF_contract as IF

PRESS = "ct:"
MINE = "mt:mine"  # «Мои заявки» (D-BOT-11): the open tasks of the manager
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
    if msg.data == MINE:
        text, entities = await board.mine(msg.pool, msg.cfg, msg.user.tg_id, users.above_manager(msg.user))
        await msg.send(text, entities=entities or None, rule="bot.manager.mine")
        return
    if not users.can_content(msg.user):
        if msg.data is None:
            await main_menu(msg)  # only «Мои заявки»
        return
    if msg.data is not None:
        await press(msg, msg.data)
        return
    text = msg.text.strip()
    if C.mailings.split(text) is not None:  # /cbc_time_help, /cbc_start, … (D-CBC-18): the draft stays as it is
        await msg.send(await C.mailings.command(msg.pool, text, msg.user.tg_id), rule="bot.content.command")
        return
    m = content.CANCEL.match(text)
    if m is not None:
        await content.watch(msg.pool, msg.user.tg_id)
        await msg.send(await content.cancel(msg.pool, msg.cfg, int(m.group(1)), msg.user.tg_id),
                       rule="bot.content.cancel")
        return
    draft = await _draft(msg)
    if draft is not None and draft["chat_id"] is None and not is_start(text) and await typed(msg, draft):
        return
    await main_menu(msg)


async def group_handle(msg: BotMessage) -> None:
    """Content 3.0 in the work group cbc: anyone there may make a mailing (customer 2026-12-17); /start - the menu
    «⭐ Content»; other talk of the group that no step waits for is left alone."""
    if msg.data is not None:
        await press(msg, msg.data)
        return
    text = msg.text.strip()
    m = content.CANCEL.match(text)
    if m is not None:
        await msg.send(await content.cancel(msg.pool, msg.cfg, int(m.group(1)), msg.user.tg_id),
                       rule="bot.content.cancel")
        return
    if is_start(text):
        await content_menu(msg, fresh=True)
        return
    draft = await _draft(msg)
    if draft is not None and draft["chat_id"] == msg.group:
        await typed(msg, draft)


# ---- the menus -----------------------------------------------------------------------------------------------------
async def main_menu(msg: BotMessage, edit: int | None = None) -> None:
    t = msg.cfg.content.texts
    rows = [[_b(t.button, "c")]] if users.can_content(msg.user) else []
    rows.append([{"text": msg.cfg.task_texts.mine_button, "data": MINE}])
    if users.above_manager(msg.user):
        rows.append(informator.button())
    await msg.send(t.manager_menu, markup={"inline": rows}, edit=edit, rule="bot.manager.menu")


async def content_menu(msg: BotMessage, fresh: bool = False) -> None:
    t = msg.cfg.content.texts
    rows = [[_b(t.create, "n")], [_b(t.list_button, "l")], [_b(t.add_source, "s")], [_b(t.back, "mm")]]
    await msg.send(t.menu, markup={"inline": rows}, edit=None if fresh else msg.msg_id, rule="bot.content.menu")


async def show_list(msg: BotMessage) -> None:
    await content.watch(msg.pool, msg.chat)
    await msg.send(await content.board_text(msg.pool, msg.cfg, C.is_v4(msg.services)), rule="bot.content.list")


# ---- the draft -----------------------------------------------------------------------------------------------------
async def _draft(msg: BotMessage) -> dict[str, Any] | None:
    row = await msg.pool.fetchrow("SELECT * FROM bot_content_drafts WHERE tg_id = $1", msg.user.tg_id)
    return dict(row) if row is not None else None


async def _set(msg: BotMessage, **values: Any) -> None:
    sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(values))
    await msg.pool.execute(f"UPDATE bot_content_drafts SET {sets}, updated_at = now() WHERE tg_id = $1",
                           msg.user.tg_id, *values.values())


async def _toggle(msg: BotMessage, column: str, value: Any) -> list[Any]:
    """A mark of a button in one statement (two quick presses do not lose one): in - out, out - in."""
    found = await msg.pool.fetchval(
        f"UPDATE bot_content_drafts SET {column} = CASE WHEN $2 = ANY({column}) THEN array_remove({column}, $2) "
        f"ELSE array_append({column}, $2) END, updated_at = now() WHERE tg_id = $1 RETURNING {column}",
        msg.user.tg_id, value)
    return list(found or [])


async def _drop(msg: BotMessage) -> None:
    await msg.pool.execute("DELETE FROM bot_content_drafts WHERE tg_id = $1", msg.user.tg_id)


def _abort_row(msg: BotMessage) -> list[dict[str, str]]:
    return [_b(msg.cfg.content.texts.abort, "x")]


# ---- the steps -----------------------------------------------------------------------------------------------------
async def ask_target(msg: BotMessage, edit: int | None, press: str = "t", abort: bool = False) -> None:
    """`press` - the button of an address: t - 3.0, to / tm - «Один раз» / «Рассылка» of 4.0."""
    t = msg.cfg.content.texts
    rows = [[_b(tgt.title, f"{press}:{tgt.code}")] for tgt in await C.targets(msg.pool)]
    await msg.send(t.ask_target, markup={"inline": [*rows, _abort_row(msg) if abort else [_b(t.back, "c")]]},
                   edit=edit, rule="bot.content.target")


async def pick_target(msg: BotMessage, code: str, flow: str | None) -> None:
    """The address is chosen: a new draft (of «Рассылка» - the draft with the name goes on)."""
    t = msg.cfg.content.texts
    mail = flow == mailing.MAIL
    picked = await C.target(msg.pool, code)
    if picked is None:
        await ask_target(msg, msg.msg_id, {None: "t", mailing.ONCE: "to"}.get(flow, "tm"), abort=mail)
        return
    if not picked.ready:  # added in the bot, not found yet (⚠️)
        await msg.send(t.pending_pick, rule="bot.content.pending")
        return
    if mail:
        await _set(msg, target=code, step="text")
    else:
        await msg.pool.execute(
            "INSERT INTO bot_content_drafts (tg_id, step, target, chat_id, flow) VALUES ($1, 'pic', $2, $3, $4) "
            "ON CONFLICT (tg_id) DO UPDATE "
            "SET step = 'pic', target = EXCLUDED.target, pic_msg = NULL, pic_type = NULL, cbc_pic = NULL, "
            "plain = NULL, entities = NULL, link = NULL, link_set = false, freq = NULL, day = NULL, clock = NULL, "
            "on_date = NULL, moved = false, chat_id = $3, src_account = NULL, text_msg = NULL, fwd_key = NULL, "
            "dates = '{}', days = '{}', clocks = '{}', flow = $4, name = NULL, rule = NULL, cbc_text = NULL, "
            "pic_src = NULL, elinks = NULL, edit_run = NULL, updated_at = now()", msg.user.tg_id, code, msg.group, flow)
    if msg.services is not None:  # Content 3.0: a bot publishes and a user account edits in a channel
        ready = await C.channel_ready(msg.pool, msg.services, code)
        if ready is not None and not ready[0]:
            await msg.send(t.no_admins.format(channel=ready[1]), rule="bot.content.no_admins")
    await (ask_text if mail else ask_pic)(msg, msg.msg_id)


def _rows(buttons: list[dict[str, str]], per_row: int) -> list[list[dict[str, str]]]:
    return [buttons[i:i + per_row] for i in range(0, len(buttons), per_row)]


async def ask_pic(msg: BotMessage, edit: int | None) -> None:
    t = msg.cfg.content.texts
    draft = await _draft(msg)
    head = t.edit_head.format(n=draft["edit_run"]) + "\n" if draft is not None and editing.is_edit(draft) else ""
    items = await C.pics(msg.pool, msg.cfg.content.pick)
    design = [[_b(t.design_item.format(title=C.design.title(s)), f"am:{s}")] for s in C.design_series(msg.services)]
    named = [[_b(t.named_pic_item.format(n=p.id, name=p.title)[:60], f"p:{p.id}")] for p in items if p.title]
    pics = [_b(t.pic_item.format(n=p.id), f"p:{p.id}") for p in items if not p.title]
    await msg.send(head + t.ask_pic, markup={"inline": [
        *editing.keep_rows(msg, draft), *design, *named, *_rows(pics, 5), [_b(t.no_pic, "np")], _abort_row(msg)]},
                   edit=edit, rule="bot.content.pic")


async def ask_text(msg: BotMessage, edit: int | None) -> None:
    t = msg.cfg.content.texts
    texts = [[_b(t.text_item.format(n=x.id, line=x.label)[:60], f"tx:{x.id}")]
             for x in await C.texts(msg.pool, msg.cfg.content.pick)]
    keep = editing.keep_rows(msg, await _draft(msg))
    await msg.send(t.ask_text, markup={"inline": [*keep, *texts, _abort_row(msg)]}, edit=edit, rule="bot.content.text")


async def ask_link(msg: BotMessage, edit: int | None, again: bool = False) -> None:
    t = msg.cfg.content.texts
    links = [[_b(t.link_item.format(link=x.label.removeprefix("https://"))[:60], f"ln:{x.id}")]
             for x in await C.links(msg.pool, msg.cfg.content.pick)]
    draft = await _draft(msg)
    await msg.send(t.bad_link if again else t.ask_link,
                   markup={"inline": [*editing.keep_rows(msg, draft), [_b(t.no_link, "nl")], *links,
                                      _abort_row(msg)]}, edit=edit, rule="bot.content.link")


async def after_link(msg: BotMessage, draft: dict[str, Any], edit: int | None) -> None:
    """The link is given: 3.0 asks how often, «Один раз» - the dates, «Рассылка» - the regularity."""
    if editing.is_edit(draft):
        await _set(msg, step="confirm")
        await preview(msg)
    elif draft["flow"] == mailing.MAIL:
        await _set(msg, step="every")
        await mailing.ask_every(msg, edit)
    elif draft["flow"] == mailing.ONCE:
        await _set(msg, freq="once", step="date", dates=[], clocks=[])
        await ask_date(msg, edit)
    else:
        await _set(msg, step="freq")
        await ask_freq(msg, edit)


async def ask_freq(msg: BotMessage, edit: int | None) -> None:
    t = msg.cfg.content.texts
    rows = [[_b(title, f"f:{code}")] for code, title in t.freq.items()]
    await msg.send(t.ask_freq, markup={"inline": [*rows, _abort_row(msg)]}, edit=edit, rule="bot.content.freq")


async def ask_day(msg: BotMessage, edit: int | None, chosen: list[int] | None = None) -> None:
    t = msg.cfg.content.texts
    marked = set(chosen or [])
    days = [_b(("✅" if i in marked else "") + d, f"d:{i}") for i, d in enumerate(t.days)]
    await msg.send(t.ask_day, markup={"inline": [days[:4], days[4:], [_b(t.done, "dd")], _abort_row(msg)]},
                   edit=edit, rule="bot.content.day")


async def ask_date(msg: BotMessage, edit: int | None, again: bool = False) -> None:
    t = msg.cfg.content.texts
    await msg.send(t.bad_date if again else t.ask_date,
                   markup={"inline": [[_b(t.today, "dt:0"), _b(t.tomorrow, "dt:1")], _abort_row(msg)]}, edit=edit,
                   rule="bot.content.date")


async def ask_time(msg: BotMessage, edit: int | None, again: bool = False, chosen: list[str] | None = None) -> None:
    t = msg.cfg.content.texts
    marked = set(chosen or [])
    hours = [_b(("✅" if f"{h:02d}:00" in marked else "") + f"{h:02d}", f"h:{h}") for h in range(24)]
    rows = [hours[i:i + 6] for i in range(0, 24, 6)]
    await msg.send(t.bad_time if again else t.ask_time, markup={"inline": [*rows, [_b(t.done, "hd")],
                                                                            _abort_row(msg)]},
                   edit=edit, rule="bot.content.time")


async def typed(msg: BotMessage, draft: dict[str, Any]) -> bool:
    """A message of the user at a step: True - taken by the draft."""
    step, text = draft["step"], msg.text.strip()
    mail = draft["flow"] == mailing.MAIL
    if mail and await mailing.typed(msg, draft):
        return True
    if step == "pic":
        if msg.media_type is None:
            await msg.send(msg.cfg.content.texts.pic_again, rule="bot.content.pic")
            return True
        plain, entities = await content.raw_text(msg.pool, msg.chat, msg.msg_id, msg.text)
        await _set(msg, pic_msg=msg.msg_id, pic_type=msg.media_type, cbc_pic=None, pic_src=None,
                   src_account=msg.reader)
        if mail:  # the text is there already
            await _set(msg, step="link")
            await ask_link(msg, None)
        elif plain.strip():  # a picture with a caption: the caption is the text
            await _set(msg, plain=plain, entities=_json(entities), text_msg=msg.msg_id, step="link")
            await _forward(msg)
            await ask_link(msg, None)
        else:
            await _set(msg, step="text")
            await ask_text(msg, None)
        return True
    if step == "text":
        plain, entities = await content.raw_text(msg.pool, msg.chat, msg.msg_id, msg.text)
        if not plain.strip():
            await ask_text(msg, None)
            return True
        await _set(msg, plain=plain, entities=_json(entities), text_msg=msg.msg_id, step="link")
        await _forward(msg)
        if mail and msg.media_type is not None:  # a text with a picture is both
            await _set(msg, pic_msg=msg.msg_id, pic_type=msg.media_type, cbc_pic=None, src_account=msg.reader)
        elif mail:
            await _set(msg, step="pic")
            await ask_pic(msg, None)
            return True
        await ask_link(msg, None)
        return True
    if step == "date":
        found = content.dates_of(text, datetime.now(UTC).astimezone(_zone(msg)).date())
        if found is None:
            await ask_date(msg, None, again=True)
            return True
        await _set(msg, dates=found, clocks=[], step="time")
        await ask_time(msg, None)
        return True
    if step == "link":
        ok, link, elinks = content.links_of(text)
        if not ok:
            await ask_link(msg, None, again=True)
            return True
        await _set(msg, link=link, link_set=True, elinks=_json(elinks))
        await after_link(msg, draft, None)
        return True
    if step == "source":
        await add_source(msg)
        return True
    if step == "time":
        clocks = content.clocks_of(text)
        if clocks is None:
            await ask_time(msg, None, again=True, chosen=list(draft["clocks"] or []))
            return True
        await chosen_times(msg, draft, clocks)
        return True
    return False  # buttons are waited for: the menu


def _zone(msg: BotMessage) -> ZoneInfo:
    return ZoneInfo(msg.cfg.content.timezone)


async def chosen_times(msg: BotMessage, draft: dict[str, Any], clocks: list[str]) -> None:
    """The times are chosen: once - a date of today whose times are all gone moves to tomorrow (the group is told)."""
    moved = False
    dates = list(draft["dates"] or [])
    if draft["freq"] == "once":
        now = datetime.now(UTC).astimezone(_zone(msg))
        today = now.date()
        if today in dates and all(f"{c}" <= f"{now:%H:%M}" for c in clocks):
            dates = sorted({d for d in dates if d != today} | {today + timedelta(days=1)})
            moved = True
    await _set(msg, clocks=clocks, dates=dates, moved=moved, step="confirm")
    await preview(msg)


async def _forward(msg: BotMessage) -> None:
    """Content 3.0: the typed text goes to cbcdb by the user account that reads the group - forwarded, not typed
    again (custom emoji stay); it becomes a text of CBC at «Утверждаем»."""
    if msg.group is None:
        return
    db = C.db_group(msg.services) if msg.services is not None else None
    if msg.reader is None or db is None:
        await msg.send(msg.cfg.content.texts.no_reader, rule="bot.content.no_reader")
        return
    key = f"bot:content:fwd:{msg.group}:{msg.reader}:{msg.msg_id}"
    assert msg.services is not None and msg.services.outbox is not None
    await msg.services.outbox(OutboundDraft(
        chat_id=db, text="", action="forward", fwd_chat_id=msg.group, fwd_msg_id=msg.msg_id, via_account=msg.reader,
        sender="user", rule="bot.content.forward", kind="notify", priority=4, dedup_key=key), "bot")
    await _set(msg, fwd_key=key, text_msg=msg.msg_id, src_account=msg.reader)


async def add_source(msg: BotMessage) -> None:
    """«Добавить источник»: a text, a picture, a link or an address of Content is registered in CB Content (its card
    in cbcdb); an address is looked for 10 seconds, then CBC goes on."""
    t = msg.cfg.content.texts
    user = msg.user.tg_id  # the message is in msg.chat: the group cbc in Content 3.0 (2026-12-19)
    plain, entities = await content.raw_text(msg.pool, msg.chat, msg.msg_id, msg.text)
    kind, value = content.source_of(plain, msg.media_type)
    emoji = content.emoji_of(plain, entities) if kind == "text" else None
    answers: list[str] = []
    try:
        if kind == "pic":
            await C.add_pic(msg.pool, author=user, bot_id=msg.bot_id, chat=msg.chat, msg=msg.msg_id,
                            media_type=msg.media_type or "photo")
            answers.append(t.added_pic)
            if plain.strip() and await C.add_text(msg.pool, author=user, plain=plain, entities=entities, chat=msg.chat,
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
        elif emoji is not None:
            answers.append(t.usual_emoji if not emoji else t.added_emoji if await C.add_emoji(msg.pool, emoji, user)
                           else t.emoji_exists)
        else:
            added_text = await C.add_text(msg.pool, author=user, plain=plain, entities=entities, chat=msg.chat,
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


def schedules_of(msg: BotMessage, draft: dict[str, Any]) -> list[C.Schedule]:
    """A run of CBC per date (once) or per day (weekly), all at the chosen times; the presets - one, every day; a
    mailing of 4.0 - one, by its rule."""
    freq, clocks = draft["freq"], tuple(draft["clocks"] or ())
    if draft["flow"] == mailing.MAIL:
        return [C.Schedule("rule", clocks, rule=mailing.rule_of(draft))]
    if freq == "once":
        return [C.Schedule("once", clocks, on=d) for d in draft["dates"] or []]
    if freq == "week":
        return [C.Schedule("weekly", clocks, day=d) for d in sorted(draft["days"] or [])]
    return [C.Schedule("daily", tuple(msg.cfg.content.presets[freq]))]


def when_of(msg: BotMessage, draft: dict[str, Any]) -> str:
    if draft["flow"] == mailing.MAIL:
        return "\n".join(mailing.when_lines(msg, draft))
    freq = draft["freq"]
    clocks = list(draft["clocks"] or []) if freq in ("once", "week") else list(msg.cfg.content.presets[freq])
    return content.when_text(freq, list(draft["dates"] or []), list(draft["days"] or []), clocks)


def _composed(tgt: C.Target, draft: dict[str, Any]) -> C.Composed:
    return C.compose(tgt, draft["plain"] or "", _entities(draft["entities"]), draft["link"],
                     _entities(draft["elinks"]))


def link_lines(msg: BotMessage, composed: C.Composed) -> list[str]:
    """The button, the links by emoji - made and not, a link that goes nowhere."""
    t = msg.cfg.content.texts
    lines = [t.button_line.format(link=composed.button_url)] if composed.button_url else []
    good, bad = C.links_by_emoji.parts(composed.plain, composed.elinks)
    for p in good:
        part = " ".join(composed.plain[p.start:p.end].split())
        lines.append(t.elink_line.format(e=p.emoji, part=part if len(part) <= 40 else part[:39] + "…", url=p.url))
    lines += [t.elink_bad.format(e=e, why=t.elink_why.get(why, why)) for e, why in bad]
    if not C.link_has_place(composed):
        lines.append(t.link_no_place.format(link=composed.link))
    return lines


async def _first_day(msg: BotMessage, draft: dict[str, Any]) -> date:
    """The day of the nearest send of what is being approved."""
    zone, now = ZoneInfo(msg.cfg.content.timezone), datetime.now(UTC)
    if editing.is_edit(draft):
        for run in await C.content_runs(msg.pool):
            if run.run_id == draft["edit_run"]:
                return run.run_at.astimezone(zone).date()
    elif draft["flow"] == mailing.MAIL:
        at = C.rule.next_moment(mailing.rule_of(draft), tuple(draft["clocks"] or ()), now, msg.cfg.content.timezone)
        return (at or now).astimezone(zone).date()
    elif draft["dates"]:
        return min(draft["dates"])
    return now.astimezone(zone).date()


async def preview(msg: BotMessage) -> None:
    """Two messages (customer 2026-12-17): the post as it goes (the text and the picture), then the schedule in words
    with «Утверждаем» / «Отмена». In the group cbc the post is shown by the user account that reads it (custom emoji);
    in the dialog with the bot - by the bot, with the button «Участвовать»."""
    draft = await _draft(msg)
    if draft is None:
        return
    t = msg.cfg.content.texts
    tgt = await C.target(msg.pool, draft["target"])
    if tgt is None:
        await _drop(msg)
        await msg.send(t.expired, rule="bot.content.expired")
        return
    composed = _composed(tgt, draft)
    text, entities = composed.shown()
    stamp = draft["updated_at"].timestamp()
    design: list[str] = []  # «Актуал матч»: which picture is shown
    media: tuple[int, int] | None = (msg.chat, int(draft["pic_msg"])) if draft["pic_msg"] else None
    if draft["cbc_pic"] is not None:
        media = await C.pic_card(msg.pool, int(draft["cbc_pic"]))  # the card in cbcdb: the bot and the pool are there
    elif draft["pic_src"] is not None:
        series, day = draft["pic_src"], await _first_day(msg, draft)
        design = [t.design_line.format(title=C.design.title(series))]
        found = await C.design_card(msg.pool, series, day)
        if found is not None:
            media, file, actual = found
            design.append(t.design_shown.format(file=file, date=f"{actual:%d.%m}"))
        if found is None or found[2] != day:
            design.append(t.design_none.format(date=f"{day:%d.%m}", file=C.design.file_for(series, day)))
    from_card = draft["cbc_pic"] is not None or draft["pic_src"] is not None
    reader = draft["src_account"] if msg.group is not None else None
    sees = msg.services.chats().get(media[0], ([], None))[0] if msg.services is not None and media else []
    if reader is not None and (not from_card or media is None or reader in sees):
        post = OutboundDraft(chat_id=msg.chat, text=text, entities=entities or None, rule="bot.content.preview",
                             kind="notify", via_account=int(reader), sender="user", priority=4,
                             media_chat_id=media[0] if media else None, media_msg_id=media[1] if media else None,
                             dedup_key=f"bot:content:preview:{msg.chat}:{msg.user.tg_id}:{stamp}")
    else:
        rows = [[{"text": C.BUTTON, "url": composed.button_url}]] if composed.button_url and msg.group is None else []
        post = OutboundDraft(chat_id=msg.chat, text=text, entities=entities or None, rule="bot.content.preview",
                             kind="client_reply" if msg.group is None else "notify", via_account=msg.bot_id,
                             sender="bot", markup={"inline": rows} if rows else None, priority=4,
                             media_chat_id=media[0] if media else None, media_msg_id=media[1] if media else None,
                             dedup_key=f"bot:content:preview:{msg.chat}:{msg.user.tg_id}:{stamp}")
    assert msg.services is not None and msg.services.outbox is not None
    await msg.services.outbox(post, "bot")
    when = await editing.when_text(msg, draft) if editing.is_edit(draft) else when_of(msg, draft)
    lines = [when, t.address_line.format(target=tgt.title), *link_lines(msg, composed)]
    lines += design
    if draft["moved"]:
        lines.append(t.moved.format(time=", ".join(draft["clocks"] or []), date=f"{min(draft['dates']):%d.%m}"))
    await msg.send("\n".join(lines), markup={"inline": [[_b(t.approve, "ok"), _b(t.cancel, "no")]]},
                   rule="bot.content.confirm", priority=5)


async def _forwarded(msg: BotMessage, draft: dict[str, Any]) -> tuple[int, int] | str | None:
    """The forward of the text to cbcdb: (cbcdb, the message) when it is there; None - on its way; a string - failed."""
    task = await msg.pool.fetchrow("SELECT status, reason_code, finished_at, delivered_msg_id, chat_id "
                                   "FROM outbound_tasks WHERE dedup_key = $1", draft["fwd_key"])
    if task is None or task["finished_at"] is None:
        return None
    if task["status"] != "delivered" or task["delivered_msg_id"] is None:
        return str(task["reason_code"] or task["status"])
    return int(task["chat_id"]), int(task["delivered_msg_id"])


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
    author, name = msg.user.tg_id, draft["name"]
    edits = editing.is_edit(draft)
    if name is not None and not edits:
        if await C.mailings.named(msg.pool, name):  # taken since the first step
            await _drop(msg)
            await msg.send(t.name_taken, rule="bot.content.name_taken")
            return
        if await mailing.stale(msg, draft):
            return
    text_title = t.new_text_name.format(name=name) if name is not None else None
    if draft["fwd_key"] is not None:  # Content 3.0: the text is a text of CBC, its card - the forward in cbcdb
        card = await _forwarded(msg, draft)
        if card is None:
            await msg.send(t.fwd_wait, rule="bot.content.fwd_wait")
            return
        if isinstance(card, str):
            await _drop(msg)
            await msg.send(t.fwd_failed.format(error=card), rule="bot.content.fwd_failed")
            return
        await C.add_forwarded_text(msg.pool, author=author, plain=draft["plain"] or "",
                                   entities=_entities(draft["entities"]), chat=msg.chat, msg=int(draft["text_msg"]),
                                   card=card, title=text_title)
    elif name is not None and draft["cbc_text"] is None and (not edits or draft["text_msg"] is not None):
        # the dialog with the bot: a new text is kept with its name
        await C.add_text(msg.pool, author=author, plain=draft["plain"] or "", entities=_entities(draft["entities"]),
                         chat=msg.chat, msg=msg.msg_id, title=text_title)
    composed = _composed(tgt, draft)
    source = int(draft["src_account"]) if msg.group is not None and draft["src_account"] else msg.bot_id
    pic = (msg.chat, int(draft["pic_msg"]), draft["pic_type"] or "photo") if draft["pic_msg"] else None
    if edits:
        await editing.approve(msg, draft, composed, source, pic)
        return
    made: list[int] = []
    errors: list[str] = []
    for n, schedule in enumerate(schedules_of(msg, draft)):
        try:
            created = await C.create(msg.pool, author=author, bot_id=source, tgt=tgt, composed=composed,
                                     schedule=schedule, pic=pic, now=datetime.now(UTC), tz=msg.cfg.content.timezone,
                                     pic_id=draft["cbc_pic"], name=name,
                                     pic_title=t.new_pic_name.format(name=name) if name is not None else None,
                                     pic_src=draft["pic_src"])
        except ValueError as exc:  # CommandError: the time of a once mailing is gone meanwhile
            errors.append(str(exc))
            continue
        made.append(created.run_id)
        if pic is not None and n == 0 and draft["cbc_pic"] is None:  # one picture for every run of the mailing
            await _set(msg, cbc_pic=created.pic_id)
            draft["cbc_pic"], pic = created.pic_id, None
    if not made:
        await msg.send(t.failed.format(error="; ".join(errors) or "нет дат"), rule="bot.content.failed")
        await _set(msg, step="time", clocks=[])
        await ask_time(msg, None)
        return
    await _drop(msg)
    await content.watch(msg.pool, msg.chat)
    await msg.send(t.approved + "\n" + ", ".join(f"№{n}" for n in made) + (f" «{name}»" if name is not None else "")
                   + (("\n" + t.failed.format(error="; ".join(errors))) if errors else ""), rule="bot.content.approved")
    if draft["moved"] and msg.services is not None:
        group = content.work_group(msg.services, msg.cfg)
        if group is not None:
            await msg.send(t.passed_group.format(n=made[0], time=", ".join(draft["clocks"] or []),
                                                 date=f"{min(draft['dates']):%d.%m}"),
                           chat_id=group, rule="bot.content.passed", dedup_key=f"bot:content:passed:{made[0]}")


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
        if C.edit.is_on(msg.services):
            await editing.show_list(msg, int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0)
        else:
            await show_list(msg)
        return
    if what == "ed" and len(parts) == 2 and parts[1].isdigit():
        if C.edit.is_on(msg.services):
            await editing.begin(msg, int(parts[1]))
        return
    if what == "s":
        await msg.pool.execute(
            "INSERT INTO bot_content_drafts (tg_id, step, target, chat_id) VALUES ($1, 'source', '', $2) "
            "ON CONFLICT (tg_id) DO UPDATE SET step = 'source', target = '', chat_id = $2, updated_at = now()",
            msg.user.tg_id, msg.group)
        await msg.send(t.ask_source, markup={"inline": [_abort_row(msg)]}, edit=msg.msg_id, rule="bot.content.source")
        return
    if what == "n":
        await _drop(msg)
        if C.is_v4(msg.services):
            await mailing.kind_menu(msg)
        else:
            await ask_target(msg, msg.msg_id)
        return
    if await mailing.press_menu(msg, what, parts):
        return
    if what == "t" and len(parts) == 2:
        await pick_target(msg, parts[1], None)
        return
    draft = await _draft(msg)
    cancelled = (t.edit_cancelled.format(n=draft["edit_run"]) if draft is not None and editing.is_edit(draft)
                 else t.cancelled)
    if what == "x":
        await _drop(msg)
        await msg.send(cancelled, edit=msg.msg_id, rule="bot.content.cancelled")
        return
    if draft is None:
        await msg.send(t.expired, rule="bot.content.expired")
        return
    if what == "no":
        await _drop(msg)
        await msg.send(cancelled, rule="bot.content.cancelled")
        return
    if what == "ok":
        await approve(msg)
        return
    if what == editing.KEEP:
        await editing.keep(msg, draft)
        return
    if await mailing.press(msg, draft, what, parts):
        return
    step, mail = draft["step"], draft["flow"] == mailing.MAIL
    if what == "np" and step == "pic":
        await _set(msg, step="link" if mail else "text", pic_msg=None, cbc_pic=None, pic_src=None)
        await (ask_link if mail else ask_text)(msg, msg.msg_id)
    elif what == "am" and step == "pic" and len(parts) == 2 and parts[1] in C.design_series(msg.services):
        await _set(msg, step="link" if mail else "text", pic_msg=None, cbc_pic=None, pic_src=parts[1])
        await msg.send(t.design_item.format(title=C.design.title(parts[1])), edit=msg.msg_id,
                       rule="bot.content.chosen")
        await (ask_link if mail else ask_text)(msg, None)
    elif what == "p" and step == "pic" and len(parts) == 2 and parts[1].isdigit():
        n = int(parts[1])
        if await C.pic_card(msg.pool, n) is None:
            await ask_pic(msg, msg.msg_id)
            return
        await _set(msg, step="link" if mail else "text", pic_msg=None, cbc_pic=n, pic_src=None)
        await msg.send(t.chosen_pic.format(n=n), edit=msg.msg_id, rule="bot.content.chosen")
        await (ask_link if mail else ask_text)(msg, None)
    elif what == "tx" and step == "text" and len(parts) == 2 and parts[1].isdigit():
        found = await C.text(msg.pool, int(parts[1]))
        if found is None or not found[0].strip():
            await ask_text(msg, msg.msg_id)
            return
        await _set(msg, plain=found[0], entities=_json(found[1]), cbc_text=int(parts[1]),
                   step="pic" if mail else "link")
        await msg.send(t.chosen_text.format(n=int(parts[1])), edit=msg.msg_id, rule="bot.content.chosen")
        await (ask_pic if mail else ask_link)(msg, None)
    elif what == "ln" and step == "link" and len(parts) == 2 and parts[1].isdigit():
        chosen = await C.link(msg.pool, int(parts[1]))
        if chosen is None:
            await ask_link(msg, msg.msg_id)
            return
        await _set(msg, link=chosen, link_set=True, elinks=None)
        await msg.send(t.link_item.format(link=chosen), edit=msg.msg_id, rule="bot.content.chosen")
        await after_link(msg, draft, None)
    elif what == "nl" and step == "link":
        await _set(msg, link=None, link_set=True, elinks=None)
        await after_link(msg, draft, msg.msg_id)
    elif what == "f" and step == "freq" and len(parts) == 2 and parts[1] in t.freq:
        freq = parts[1]
        if freq == "once":
            await _set(msg, freq=freq, step="date", dates=[], clocks=[])
            await ask_date(msg, msg.msg_id)
        elif freq == "week":
            await _set(msg, freq=freq, step="day", days=[], clocks=[])
            await ask_day(msg, msg.msg_id)
        elif freq in msg.cfg.content.presets:
            await _set(msg, freq=freq, step="confirm")
            await msg.send(t.freq[freq], edit=msg.msg_id, rule="bot.content.chosen")
            await preview(msg)
    elif what == "d" and step == "day" and len(parts) == 2 and parts[1].isdigit() and int(parts[1]) < len(t.days):
        days = sorted(await _toggle(msg, "days", int(parts[1])))  # a press marks the day, a second one unmarks
        await ask_day(msg, msg.msg_id, days)
    elif what == "dd" and step == "day":
        if not draft["days"]:
            await msg.send(t.pick_some, rule="bot.content.pick_some")
            return
        await _set(msg, step="time", clocks=[])
        await ask_time(msg, msg.msg_id)
    elif what == "dt" and step == "date" and len(parts) == 2 and parts[1] in ("0", "1"):
        today = datetime.now(UTC).astimezone(_zone(msg)).date()
        await _set(msg, dates=[today + timedelta(days=int(parts[1]))], step="time", clocks=[])
        await ask_time(msg, msg.msg_id)
    elif what == "h" and step == "time" and len(parts) == 2 and parts[1].isdigit() and int(parts[1]) < 24:
        clocks = sorted(await _toggle(msg, "clocks", f"{int(parts[1]):02d}:00"))
        await ask_time(msg, msg.msg_id, chosen=clocks)
    elif what == "hd" and step == "time":
        if not draft["clocks"]:
            await msg.send(t.pick_some, rule="bot.content.pick_some")
            return
        await msg.send(", ".join(sorted(draft["clocks"])), edit=msg.msg_id, rule="bot.content.chosen")
        await chosen_times(msg, draft, sorted(draft["clocks"]))


def _json(entities: list[dict[str, Any]]) -> str:
    return json.dumps(entities, ensure_ascii=False)


def _entities(value: Any) -> list[dict[str, Any]]:
    data = json.loads(value) if isinstance(value, str) else value
    return list(data or [])
