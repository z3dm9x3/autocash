"""AS 1.0: the test drive (D-AS-34). Messages put into as1_drive (AS_cli say) are sent through the Outbox by the
running Autosup 1.0, from an account of the pool, only:
- in a private dialog between two accounts of `drive_accounts` (the test player and the account under test);
- into a group with the role asdebug or tech;
- into a group with the role cbc while the switch `drive` is on (/drive on|off, D-AS-53) - see below.
Anything else is refused and written to `error`. Nothing is sent when `drive_accounts` is empty.
A row with `action = click` presses the button with the data `text` under the message `target_msg_id` of the dialog
of the account with a bot (D-BOT-6); `priority` - of the Outbox task (the tests of the bot: 10, the lowest).

The group cbc (D-AS-53): the user accounts of `drive_accounts` write there «as a person» (`as_human`, D-OBX-23), with
`entities`, with a picture of CBC (`pic_id`), and press the buttons of the bot (`bot_task` - the Outbox task of the
bot). Numbers of messages of a basic group differ by account: `Seen` keeps in memory the messages of the bots as every
user account has them. What may not be done there is refused before the Outbox (`text_refusal`, `press_refusal`): only
the addresses DRIVE_TARGETS, only own mailings (made since the last /drive on), only the commands ALLOWED.
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from typing import TYPE_CHECKING, Any

from autocash.core.extractor.extractor import extract, parse_command
from autocash.core.extractor.normalize import clean_markup, text_hash
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.storage.pg import is_connection_error
from autocash.core.telegram.api import RawEvent
from autocash.modules.combinator.CBC import CBC_contract as C

if TYPE_CHECKING:
    from autocash.modules.autosup_1_0.AS_module import Autosup10Module

log = logging.getLogger(__name__)

GROUP_ROLES = ("asdebug", "tech")
CBC_ROLE = "cbc"
COMMAND = SWITCH = "drive"
COMMAND_ROLES = frozenset({"admin", "dev"})  # as /web
HELP = "/drive on — включить\n/drive off — выключить\n/drive — состояние"

DRIVE_TARGETS = ("src1", "promo5")  # the only addresses of mailings the drive may choose and approve
PRESS = "ct:"  # the buttons of Content
TARGET_PRESSES = ("t", "to", "tm")  # an address: 3.0, «Один раз», «Рассылка»
ALLOWED = frozenset({"start", "cbc help", "cbc list", "cbc send", "cbc del", "cbc_stop", "cbc_start", "cbc_del",
                     "cbc_time_help"})
CANCEL = re.compile(r"^\s*[№#]?\s*(\d+)\s+отмена\s*$", re.IGNORECASE)  # as BOT_content.CANCEL (a test compares)
_LATIN = re.compile(r"/[A-Za-z]")

KEEP = 200  # messages of the bots kept per account and chat
NEAR_S = 10.0  # the message of a task is at most this far from its delivery
SAME_S = 2.0  # two messages with the same text closer than this to each other's distance: not to be told apart


class Refused(Exception):
    """The row is not done; the text is the reason for `as1_drive.error`."""


class Seen:
    """The new messages of the bots of the pool in the groups cbc, as each user account has them; memory only."""

    def __init__(self) -> None:
        self._kept: dict[tuple[int, int], deque[tuple[int, float, str]]] = {}

    def add(self, account_id: int, chat_id: int, msg_id: int, at: float, text: str) -> None:
        self._kept.setdefault((account_id, chat_id), deque(maxlen=KEEP)).append((msg_id, at, _hash(text)))

    def find(self, account_id: int, chat_id: int, text: str, at: float) -> int:
        """The number the account has for the message with this text delivered at `at`."""
        kept, wanted = self._kept.get((account_id, chat_id), ()), _hash(text)
        near = sorted((abs(when - at), msg_id) for msg_id, when, hash_ in kept
                      if hash_ == wanted and abs(when - at) <= NEAR_S)
        if not near:
            raise Refused(f"аккаунт {account_id} не видел этого сообщения бота (после перезапуска или /drive on "
                          "начните с /start)")
        if len(near) > 1 and near[1][0] - near[0][0] < SAME_S:
            raise Refused("два одинаковых сообщения бота рядом: какое из них — не ясно, начните с /start")
        return near[0][1]


def _hash(text: str) -> str:
    return text_hash(clean_markup(text)[0])


def note(mod: Autosup10Module, event: RawEvent, received: float) -> None:
    """The express hook: nothing but memory."""
    svc = mod.svc
    if (event.chat_id is None or event.chat_id >= 0 or event.sender_id is None
            or not svc.switches.is_on(SWITCH)):
        return
    accounts = svc.accounts()
    if (accounts.get(event.sender_id) == "bot" and accounts.get(event.account_id) == "user"
            and svc.runtime().group_role(event.chat_id) == CBC_ROLE):
        mod.seen.add(event.account_id, event.chat_id, event.msg_id, received, event.text or "")


async def command(mod: Autosup10Module, text: str, who: int) -> str:
    """The answer to /drive on | off | nothing."""
    args = text.split()[1:]
    word = args[0].lower() if len(args) == 1 else ""
    if word in ("on", "off"):
        changed = await mod.svc.switches.set(SWITCH, word == "on", who)
        state = "включён" if word == "on" else "выключен"
        return f"AS1: тестовый привод в cbc {'' if changed else 'уже '}{state}"
    if args:
        return HELP
    return f"AS1: тестовый привод в cbc {'включён' if mod.svc.switches.is_on(SWITCH) else 'выключен'}\n{HELP}"


def refusal(mod: Autosup10Module, account_id: int, chat_id: int) -> str | None:
    """Why this message may not be driven; None - it may."""
    accounts = mod.cfg().drive_accounts
    if account_id not in accounts:
        return f"аккаунт {account_id} не в drive_accounts"
    kind = mod.svc.accounts().get(account_id)
    if kind is None:
        return f"аккаунт {account_id} не в пуле"
    if chat_id > 0:
        return None if chat_id in accounts and chat_id != account_id else f"личный чат {chat_id} не из drive_accounts"
    role = mod.svc.runtime().group_role(chat_id)
    if role == CBC_ROLE:
        if not mod.svc.switches.is_on(SWITCH):
            return "привод в группе cbc выключен: /drive on"
        return None if kind == "user" else f"аккаунт {account_id} — бот: в cbc пишут только аккаунты людей"
    return None if role in GROUP_ROLES else f"группа {chat_id} с ролью {role}: только {', '.join(GROUP_ROLES)}"


# ---- the protection of the group cbc -------------------------------------------------------------------------------
async def foreign(mod: Autosup10Module, ref: str) -> str | None:
    """Why the mailings meant by `ref` (a number or a name) may not be touched; None - all are own, or there are none.
    Own: the author is one of `drive_accounts` and it was made since the last /drive on."""
    if ref.isdecimal():
        ref = str(int(ref))  # the bot and CBC read «0005» as 5
    since, accounts = mod.svc.switches.since(SWITCH), mod.cfg().drive_accounts
    for run in await C.find_runs(mod.svc.db.pool, ref):
        if run.author not in accounts or since is None or run.created_at < since:
            name = f" «{run.name}»" if run.name else ""
            return f"рассылка №{run.run_id}{name} создана не приводом после /drive on: трогать нельзя"
    return None


async def _draft(mod: Autosup10Module, account_id: int, chat_id: int) -> Any:
    return await mod.svc.db.pool.fetchrow(
        "SELECT step, target, edit_run FROM bot_v_content_drafts WHERE tg_id = $1 AND chat_id = $2",
        account_id, chat_id)


async def text_refusal(mod: Autosup10Module, account_id: int, chat_id: int, text: str) -> str | None:
    """Why this text (or caption) may not be written in cbc. It is read as the core, CBC and the bot read it: as
    typed and with the markdown taken off."""
    manifest = mod.svc.runtime().manifest
    is_command = False
    for form in dict.fromkeys((text, extract(text, manifest).text)):
        if C.answer_of(form) is not None:
            return "«да» и «нет» отвечают на вопросы CBC и могут подтвердить чужую рассылку"
        cancel = CANCEL.match(form.strip())
        if cancel is not None:
            is_command = True
            if (why := await foreign(mod, cancel.group(1))) is not None:
                return why
        found = parse_command(form, manifest.bare_commands)
        if found is None:
            if _LATIN.match(form.strip()):
                return f"команда не разобрана: {form.strip()[:40]}"
            continue
        is_command = True
        name, ref = C.command_of(form) or (found["name"], "")
        if name not in ALLOWED:
            return f"команда /{name} не из списка привода"
        if ref and (why := await foreign(mod, ref)) is not None:
            return why
    if not is_command:
        draft = await _draft(mod, account_id, chat_id)
        if draft is not None and draft["step"] == "source":
            return "открыт шаг «Добавить источник»: он меняет адреса для всех"
    return None


async def press_refusal(mod: Autosup10Module, account_id: int, chat_id: int, data: str) -> str | None:
    """Why this button may not be pressed in cbc."""
    if not data.startswith(PRESS):
        return "в cbc нажимаются только кнопки Content"
    what, _, value = data[len(PRESS):].partition(":")
    if what == "s":
        return "«Добавить источник» меняет адреса для всех"
    if what in TARGET_PRESSES and value not in DRIVE_TARGETS:
        return f"адрес {value} не разрешён приводу: только {', '.join(DRIVE_TARGETS)}"
    if what == "ed":
        return await foreign(mod, value)
    if what == "ok":
        draft = await _draft(mod, account_id, chat_id)
        if draft is None:
            return f"у аккаунта {account_id} нет черновика рассылки в этой группе"
        if draft["target"] not in DRIVE_TARGETS:
            return f"адрес черновика {draft['target']} не разрешён приводу: только {', '.join(DRIVE_TARGETS)}"
        if draft["edit_run"] is not None:
            return await foreign(mod, str(draft["edit_run"]))
    return None


# ---- the rows ------------------------------------------------------------------------------------------------------
def buttons_of(markup: Any) -> list[dict[str, Any]]:
    data = json.loads(markup) if isinstance(markup, str) else markup
    return [b for row in (data or {}).get("inline", []) for b in row]


async def _message_of(mod: Autosup10Module, account_id: int, chat_id: int, task_id: int, data: str) -> int:
    """The number the pressing account has for the message of the bot's task; the button is there now."""
    pool = mod.svc.db.pool
    columns = "id, account_id, action, target_msg_id, delivered_msg_id, text, finished_at"
    task = await pool.fetchrow(f"SELECT {columns} FROM outbound_tasks WHERE id = $1 AND chat_id = $2 "
                               "AND action IN ('send', 'edit') AND status = 'delivered'", task_id, chat_id)
    if task is None or mod.svc.accounts().get(task["account_id"]) != "bot":
        return _refuse(f"задача {task_id} — не доставленное сообщение бота в этой группе")
    bot, number = task["account_id"], task["delivered_msg_id"]
    if task["action"] == "edit":
        number = task["target_msg_id"]
        task = await pool.fetchrow(f"SELECT {columns} FROM outbound_tasks WHERE chat_id = $1 AND account_id = $2 "
                                   "AND action = 'send' AND status = 'delivered' AND delivered_msg_id = $3 "
                                   "ORDER BY id DESC LIMIT 1", chat_id, bot, number)
    if task is None or number is None:
        return _refuse(f"исходное сообщение бота для задачи {task_id} не найдено")
    # The message as it is now: the last delivered version (a simplified one went without its buttons, D-OBX-15).
    last = await pool.fetchrow(
        "SELECT markup, simplified FROM outbound_tasks WHERE chat_id = $1 AND account_id = $2 AND status = 'delivered' "
        "AND ((action = 'send' AND delivered_msg_id = $3) OR (action = 'edit' AND target_msg_id = $3)) "
        "ORDER BY id DESC LIMIT 1", chat_id, bot, number)
    if last is None or last["simplified"] or not any(b.get("data") == data for b in buttons_of(last["markup"])):
        return _refuse(f"под сообщением задачи {task_id} сейчас нет кнопки {data}")
    return mod.seen.find(account_id, chat_id, task["text"], task["finished_at"].timestamp())


def _refuse(why: str) -> int:
    raise Refused(why)


async def _cbc_draft(mod: Autosup10Module, row: Any) -> OutboundDraft:
    """The task of a row for the group cbc; Refused - it may not be done."""
    account, chat, text = int(row["account_id"]), int(row["chat_id"]), str(row["text"])
    common: dict[str, Any] = {"chat_id": chat, "text": text, "kind": "notify", "via_account": account,
                              "priority": int(row["priority"]), "dedup_key": f"as1:drive:{row['id']}"}
    if row["action"] == "click":
        if row["bot_task"] is None:
            raise Refused("нажатие в cbc — только по задаче бота (bot_task)")
        if (why := await press_refusal(mod, account, chat, text)) is not None:
            raise Refused(why)
        target = await _message_of(mod, account, chat, int(row["bot_task"]), text)
        return OutboundDraft(rule="as1.drive.click", action="click", target_msg_id=target, **common)
    if (why := await text_refusal(mod, account, chat, text)) is not None:
        raise Refused(why)
    media: tuple[int, int] | None = None
    if row["pic_id"] is not None:
        media = await C.pic_card(mod.svc.db.pool, int(row["pic_id"]))
        if media is None:
            raise Refused(f"у изображения №{row['pic_id']} нет карточки в cbcdb")
        if account not in mod.svc.chats().get(media[0], ([], None))[0]:
            raise Refused(f"аккаунта {account} нет в группе cbcdb: картинку взять неоткуда")
    elif not text.strip():
        raise Refused("пустое сообщение")
    raw = json.loads(row["entities"]) if isinstance(row["entities"], str) else row["entities"]
    return OutboundDraft(rule="as1.drive", reply_to=row["reply_to"], as_human=True, entities=list(raw or []),
                         media_chat_id=media[0] if media else None, media_msg_id=media[1] if media else None, **common)


async def _row_draft(mod: Autosup10Module, row: Any) -> OutboundDraft:
    account, chat = int(row["account_id"]), int(row["chat_id"])
    why = refusal(mod, account, chat)
    if why is not None:
        raise Refused(why)
    if chat < 0 and mod.svc.runtime().group_role(chat) == CBC_ROLE:
        return await _cbc_draft(mod, row)
    if row["pic_id"] is not None or row["bot_task"] is not None:
        raise Refused("картинка и нажатие по задаче бота — только в группе cbc")
    click = row["action"] == "click"  # a button of the bot pressed by the test player (D-BOT-6)
    raw = json.loads(row["entities"]) if isinstance(row["entities"], str) else row["entities"]
    return OutboundDraft(
        chat_id=chat, text=str(row["text"]), rule="as1.drive.click" if click else "as1.drive",
        kind="notify", via_account=account, reply_to=None if click else row["reply_to"],
        action="click" if click else "send", target_msg_id=row["target_msg_id"] if click else None,
        entities=None if click else raw, priority=int(row["priority"]), dedup_key=f"as1:drive:{row['id']}")


async def drive(mod: Autosup10Module) -> None:
    pool = mod.svc.db.pool
    for row in await pool.fetch("SELECT * FROM as1_drive WHERE done_at IS NULL ORDER BY id LIMIT 20"):
        why = task = None
        try:
            draft = await _row_draft(mod, row)
            assert mod.svc.outbox is not None
            task = await mod.svc.outbox(draft, "autosup_1_0")
            if task is None:  # made before, the mark of the row was lost
                task = await pool.fetchval("SELECT id FROM outbound_tasks WHERE dedup_key = $1", draft.dedup_key)
        except Refused as exc:
            why = str(exc)
        except Exception as exc:  # a bad row does not stop the others
            if is_connection_error(exc):
                raise
            log.exception("AS1 drive #%s", row["id"])
            why = f"ошибка привода: {exc!r}"[:500]
        if why is not None:
            log.warning("AS1 drive #%s refused: %s", row["id"], why)
        await pool.execute("UPDATE as1_drive SET done_at = now(), task_id = $2, error = $3 WHERE id = $1",
                           row["id"], task, why)
