"""SS: /history <TGID> - the dialog of an account with a person, as a text file (D-SS-13).

The account that got the command (the sender when the operator writes from the account itself, else the account that
saw the command) reads its private dialog with `<TGID>` from Telegram - the oldest messages first, pages of 100
through its limiter at the background priority (the lowest, like the scan), `history_per_minute` pages a minute (3).
The dialog goes to the chat of the command as one text file: date (MSK), who wrote, the text, marks of media, edits
and replies. At most `history_max` messages (2000: the first ones of the dialog; `/history <TGID> N` - fewer).

No dialog (the account never wrote with this person, or does not know them) or an empty one: the answer says so.
The reading runs in the background, one at a time per account; a restart of Autocash stops it (the command is given
again). A dialog of a player is never answered into the dialog of another player: the file goes to `logs` then.
"""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from autocash.core import logcard
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import FloodWait, RawEvent, TelegramError
from autocash.modules.silent_seeker.SS_scanner import MSK

if TYPE_CHECKING:
    from autocash.modules.silent_seeker.SS_module import SilentSeekerModule, SSConfig

log = logging.getLogger(__name__)

PAGE = 100
# Telegram says so when the account has no dialog with the user (never met, unknown access hash, deactivated).
NO_DIALOG = frozenset({"PEER_ID_INVALID", "USER_ID_INVALID", "INPUT_USER_DEACTIVATED", "USER_DEACTIVATED",
                       "CHANNEL_PRIVATE", "CHAT_ID_INVALID"})
HELP = ("/history <TGID> [N] — диалог этого аккаунта с игроком файлом: сообщения от первого (до 2000) или первые N.\n"
        "Читается через аккаунт, которому дана команда, 3 запроса в минуту.")


def parse(args: list[str], maximum: int) -> tuple[int, int]:
    """`<TGID> [N]` -> (tgid, how many messages at most)."""
    if not 1 <= len(args) <= 2 or not all(a.isdigit() for a in args) or int(args[0]) <= 0:
        raise ValueError(f"Формат: /history <TGID> [N]\n{HELP}")
    limit = int(args[1]) if len(args) == 2 else maximum
    if not 1 <= limit <= maximum:
        raise ValueError(f"N — от 1 до {maximum}.\n{HELP}")
    return int(args[0]), limit


def render(account: int, tgid: int, events: list[RawEvent], now: datetime) -> str:
    """The text file of a dialog: a header, then a message per paragraph, oldest first."""
    stamp = lambda dt: dt.astimezone(MSK).strftime("%d.%m.%Y %H:%M:%S") if dt is not None else "—"  # noqa: E731
    dated = [e.date for e in events if e.date is not None]
    lines = [f"Диалог аккаунта {account} с {tgid} — сообщений {len(events)}"
             + (f", {stamp(min(dated))} — {stamp(max(dated))}" if dated else "") + " (МСК)",
             f"Прочитано {stamp(now)} МСК", ""]
    for e in sorted(events, key=lambda ev: ev.msg_id):
        who = "Аккаунт" if e.sender_id == account else "Игрок" if e.sender_id == tgid else str(e.sender_id)
        marks = []
        if e.reply_to:
            marks.append(f"ответ на #{e.reply_to}")
        if e.forwarded:
            marks.append("переслано")
        if e.media_type:
            marks.append(e.media_type + (f" {e.file_name}" if e.file_name else ""))
        if e.edit_date is not None or e.kind == "edit":
            marks.append("изменено")
        head = f"[{stamp(e.date)}] #{e.msg_id} {who}" + (f" ({', '.join(marks)})" if marks else "") + ":"
        body = (e.plain if e.plain is not None else e.text) or ""
        lines.append(head + (" " + body.replace("\n", "\n    ") if body else ""))
    return "\n".join(lines) + "\n"


class History:
    def __init__(self, module: SilentSeekerModule) -> None:
        self.module = module
        self.jobs: dict[int, asyncio.Task[None]] = {}  # account -> the reading that runs
        self.who: dict[int, int] = {}  # account -> the TGID being read (for the answer "already reading")

    def reader(self, sender: int | None, seen_by: int | None) -> int | None:
        """The account that "typed" the command: the sender when it is an account of the pool, else the one that saw."""
        accounts = self.module.svc.accounts()
        if sender is not None and sender in accounts:
            return sender
        return seen_by if seen_by in accounts else None

    def start(self, cfg: SSConfig, account: int, tgid: int, limit: int, chat_id: int, reply_to: int | None,
              key: str) -> str:
        """Start the reading; the text of the immediate answer. Raises ValueError when it can not be started."""
        if self.module.svc.accounts().get(account) != "user":
            raise ValueError("Это аккаунт-бот: личных диалогов с игроками у него нет.")
        if account in self.jobs and not self.jobs[account].done():
            raise ValueError(f"Аккаунт {account} уже читает диалог с {self.who.get(account)}, дождитесь файла.")
        self.who[account] = tgid
        self.jobs[account] = asyncio.create_task(self._guard(cfg, account, tgid, limit, chat_id, reply_to, key),
                                                 name=f"ss-history-{account}")
        pages = math.ceil(limit / PAGE)
        minutes = max(pages - 1, 0) / cfg.history_per_minute
        return (f"SS: читаю диалог аккаунта {account} с {tgid} — до {limit} сообщений, {cfg.history_per_minute:g} "
                f"запроса в минуту, самое большее около {minutes:.0f} мин. Файл придёт сюда.")

    async def _guard(self, cfg: SSConfig, account: int, tgid: int, limit: int, chat_id: int, reply_to: int | None,
                     key: str) -> None:
        try:
            text, file = await self._read(cfg, account, tgid, limit)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("SS: /history %s via %s failed", tgid, account)
            text, file = f"SS: диалог с {tgid} не прочитан — ошибка Autocash, подробности в журнале.", None
        create = self.module.svc.outbox
        if create is None:
            return
        name = f"history_{account}_{tgid}.txt"
        draft = OutboundDraft(chat_id=chat_id, text=text, rule="command.history", kind="command_reply",
                              reply_to=reply_to, via_account=account if chat_id > 0 else None,
                              dedup_key=f"ss.history:{key}", file_name=name if file is not None else None,
                              file_text=file)
        try:
            await create(draft, self.module.name)
        except Exception:
            log.exception("SS: the answer of /history %s was not queued", tgid)

    async def _read(self, cfg: SSConfig, account: int, tgid: int, limit: int) -> tuple[str, str | None]:
        """(caption or the answer, the content of the file or None)."""
        read = self.module.svc.read_history
        assert read is not None, "the core does not give read_history"
        pause = 60.0 / cfg.history_per_minute
        events: list[RawEvent] = []
        after = 0
        while len(events) < limit:
            try:
                page = await read(account, tgid, after, min(PAGE, limit - len(events)))
            except FloodWait as exc:
                log.warning("SS: /history: FloodWait %.0f s on account %s", exc.seconds, account)
                await asyncio.sleep(exc.seconds * cfg.flood_extra)
                continue
            except TelegramError as exc:
                if exc.code in NO_DIALOG and not events:
                    return "Истории с этим игроком у аккаунта нет.", None
                return f"SS: диалог с {tgid} не прочитан: {exc.code}" + (f" (получено {len(events)})" if events
                                                                         else ""), None
            if not page:
                break
            events += page
            after = max(e.msg_id for e in page)
            if len(events) < limit:
                await asyncio.sleep(pause)
        if not events:
            return "Истории с этим игроком у аккаунта нет.", None
        content = render(account, tgid, events, datetime.now(UTC))
        cut = " Прочитаны первые сообщения диалога (предел)." if len(events) >= limit else ""
        return f"Диалог аккаунта {account} с {tgid}: сообщений {len(events)}.{cut}", content


def logs_card(account: int, tgid: int, who: int | None, chat_id: int) -> logcard.Card:
    """The note to `logs` when the answer goes there instead of the chat of the command (a dialog of a player)."""
    return (logcard.card("SS", "История диалога читается, файл придёт в logs", logcard.INFO)
            .row("аккаунт", logcard.User(account)).row("игрок", logcard.User(tgid))
            .row("кто дал команду", logcard.User(who) if who else "").row("чат команды", logcard.Code(chat_id)))
