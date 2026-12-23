"""«Лист рассылок» with buttons (D-BOT-17, D-CBC-20). On - /cbc edit on, off - the list is a text, as before.

A button per mailing of Content → the steps of a new mailing with «✅ Без изменений» on top of each: the picture (a
picture with a caption is the text too) → the text → the links → the preview → «Утверждаем». The number, the name, the
address, the schedule and the pause stay. The steps are those of `data/manager`; the draft has flow = 'edit' and the
number of the mailing (`edit_run`) and begins with what the mailing has, so «✅» only goes on. CBC makes the change at
its next tick (CBC_contract.change); until «Утверждаем» the mailing goes as it was.
"""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

from autocash.bot import BOT_content as content
from autocash.bot.BOT_router import BotMessage
from autocash.bot.data import manager as M
from autocash.modules.combinator.CBC import CBC_contract as C

EDIT = "edit"
KEEP = "kp"
BUTTON_MAX = 60


def is_edit(draft: dict[str, Any] | None) -> bool:
    return draft is not None and draft["flow"] == EDIT


def keep_rows(msg: BotMessage, draft: dict[str, Any] | None) -> list[list[dict[str, str]]]:
    """«✅ Без изменений» - the first row of a step of an edit."""
    return [[M._b(msg.cfg.content.texts.keep, KEEP)]] if is_edit(draft) else []


def _title(msg: BotMessage, run: C.ContentRun) -> str:
    at = f"{run.run_at.astimezone(ZoneInfo(msg.cfg.content.timezone)):%d.%m %H:%M}"
    name = run.name or f"{run.target} · {run.schedule if run.regular else at}"
    return f"№{run.run_id} · {name}"


async def show_list(msg: BotMessage, page: int = 0) -> None:
    """The list as a text (the mailings of /cbc are only there) and a button per mailing of Content."""
    cfg = msg.cfg.content
    await content.watch(msg.pool, msg.chat)
    runs = [r for r in await C.content_runs(msg.pool) if r.editable]
    pages = max(1, -(-len(runs) // cfg.list_page))
    page = min(max(page, 0), pages - 1)
    rows = [[M._b(_title(msg, r)[:BUTTON_MAX - 2] + (" ⏸" if r.paused else ""), f"ed:{r.run_id}")]
            for r in runs[page * cfg.list_page:(page + 1) * cfg.list_page]]
    turn = ([M._b("‹", f"l:{page - 1}")] if page > 0 else []) + ([M._b("›", f"l:{page + 1}")] if page < pages - 1
                                                                  else [])
    text = await content.board_text(msg.pool, msg.cfg, C.is_v4(msg.services))
    if runs:
        text += "\n" + cfg.texts.edit_hint
    await msg.send(text, markup={"inline": [*rows, *([turn] if turn else []), [M._b(cfg.texts.back, "c")]]},
                   edit=msg.msg_id, rule="bot.content.list")


async def begin(msg: BotMessage, run_id: int) -> None:
    """A mailing is chosen: a draft with all it has, at the picture."""
    t = msg.cfg.content.texts
    src = await C.edit.source(msg.pool, run_id)
    if src is None:
        await msg.send(t.edit_over.format(n=run_id), rule="bot.content.edit.over")
        return
    if await C.target(msg.pool, src.target) is None:
        await msg.send(t.edit_no_target.format(n=run_id), rule="bot.content.edit.no_target")
        return
    await M._drop(msg)
    await msg.pool.execute(
        "INSERT INTO bot_content_drafts (tg_id, step, target, chat_id, flow, name, edit_run, plain, entities, link, "
        "link_set, elinks, cbc_pic, pic_src, src_account) VALUES ($1, 'pic', $2, $3, $4, $5, $6, $7, $8::jsonb, $9, "
        "true, $10::jsonb, $11, $12, $13)", msg.user.tg_id, src.target, msg.group, EDIT, src.name, run_id, src.plain,
        M._json(src.entities), src.link, M._json(src.elinks), src.pic_id, src.pic_src, msg.reader)
    await M.ask_pic(msg, msg.msg_id)


async def keep(msg: BotMessage, draft: dict[str, Any]) -> None:
    """«✅ Без изменений»: the next step."""
    if not is_edit(draft):
        return
    if draft["step"] == "pic":
        await M._set(msg, step="text")
        await M.ask_text(msg, msg.msg_id)
    elif draft["step"] == "text":
        await M._set(msg, step="link")
        await M.ask_link(msg, msg.msg_id)
    elif draft["step"] == "link":
        await msg.send(msg.cfg.content.texts.keep, edit=msg.msg_id, rule="bot.content.chosen")
        await M.after_link(msg, draft, None)


async def when_text(msg: BotMessage, draft: dict[str, Any]) -> str:
    """The mailing and its schedule: they stay."""
    for run in await C.content_runs(msg.pool):
        if run.run_id == draft["edit_run"]:
            at = f"{run.run_at.astimezone(ZoneInfo(msg.cfg.content.timezone)):%d.%m %H:%M}"
            head = msg.cfg.content.texts.edit_head.format(n=run.run_id) + (f" «{run.name}»" if run.name else "")
            return f"{head}\n{run.schedule} · " + ("⏸" if run.paused else f"⏭ {at}")
    return msg.cfg.content.texts.edit_over.format(n=draft["edit_run"])


async def approve(msg: BotMessage, draft: dict[str, Any], composed: C.Composed, source: int,
                  pic: tuple[int, int, str] | None) -> None:
    t, name, run_id = msg.cfg.content.texts, draft["name"], int(draft["edit_run"])
    done = await C.change(msg.pool, run_id, author=msg.user.tg_id, bot_id=source, composed=composed, pic=pic,
                          pic_id=draft["cbc_pic"], pic_src=draft["pic_src"],
                          pic_title=t.new_pic_name.format(name=name) if name is not None else None)
    await M._drop(msg)
    if not done:
        await msg.send(t.edit_over.format(n=run_id), rule="bot.content.edit.over")
        return
    await content.watch(msg.pool, msg.chat)
    await msg.send(t.edited.format(n=run_id) + (f" «{name}»" if name is not None else ""),
                   rule="bot.content.edited")
