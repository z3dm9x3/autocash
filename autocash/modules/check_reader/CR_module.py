"""CR - Check Reader: `/cr check` in reply to a message with a PDF receipt -> the receipt in one normal form
(CR_readme.md, customer 2026-12-11, D-CR-1).

Only staff of the level manager and higher; another sender gets nothing, the refusal goes to `logs` (D-RM-8). The
command works in any chat where an account of the pool sees it (read groups, groups that are not read, `logs`,
private dialogs). `handle` only checks the command: the message is read and the file downloaded in the background by
the account that saw the command (no calls to Telegram on the way of the incoming, А-8), the PDF goes to PDFR, the
text to CR_parse; the answer - a reply to the command, in the same chat, through the Outbox. Errors of the code go to
the journal `errors` (D-ERR-1). Nothing is stored: receipts are read on request only (customer 2026-12-14, T-2).
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from autocash.core.commands.rights import deny
from autocash.core.directory import MANAGERS
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import FloodWait, TelegramError
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.check_reader import CR_parse
from autocash.modules.pdf_reader import PDFR_contract as PDFR_reader

log = logging.getLogger(__name__)

NAME = "check_reader"
COMMAND = "cr"
PDF = "pdf"  # the media type of a PDF document (telethon_client.media_info)
HELP = "CR: /cr check — ответом на сообщение с PDF-чеком: содержимое чека (сумма, время, отправитель, получатель)."
NO_REPLY = "CR: ответьте командой /cr check на сообщение с PDF-чеком."


class CRConfig(BaseModel):
    timeout_s: float = Field(default=120.0, gt=0)  # the whole check: the queue of the limiter, download, reading
    banks_file: str | None = None  # another file of templates (tuning); default - CR_banks.yaml of the module


@dataclass(frozen=True, slots=True)
class Job:
    account: int  # the account that saw the command: it sees the message with the file
    chat: int
    target: int  # the message with the receipt (its number for that account)
    command: int  # the command message: the answer replies to it
    key: str  # the dedup key of the answer


class CheckReaderModule(Module):
    name: ClassVar[str] = NAME
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    commands_any_chat: ClassVar[list[str]] = [COMMAND]  # «везде»: also in groups that are not read
    commands_logs_chat: ClassVar[list[str]] = [COMMAND]
    config_model: ClassVar[type[BaseModel] | None] = CRConfig
    # handle() writes nothing but ctx.reply; the background answer is deduplicated by its key (D-QUEUE-1).
    retry_safe: ClassVar[bool] = True

    def __init__(self) -> None:
        self._bg: set[asyncio.Task[Any]] = set()

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> CRConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return CRConfig.model_validate(mod.config if mod is not None else {})

    def templates(self) -> CR_parse.Templates:
        path = self.cfg().banks_file
        return CR_parse.templates(Path(path) if path else CR_parse.BANKS_FILE)

    async def start(self) -> None:
        self.templates()  # a broken file of templates stops the start, not the first command

    async def stop(self) -> None:
        for task in list(self._bg):
            task.cancel()

    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type != f"command.{COMMAND}" or rec.origin == "system":
            return
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in MANAGERS:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        args = [str(a).lower() for a in rec.fields.get("args") or []]
        if args != ["check"]:
            ctx.reply(HELP, rule=f"command.{COMMAND}", kind="command_reply")
            return
        if rec.reply_to is None:
            ctx.reply(NO_REPLY, rule=f"command.{COMMAND}", kind="command_reply")
            return
        job = Job(rec.account_id, rec.chat_id, rec.reply_to, rec.msg_id,
                  f"cr.check:{rec.chat_id}:{rec.account_id}:{rec.msg_id}")
        task = asyncio.create_task(self._run(job, rec.trace_id), name=f"cr-check-{rec.chat_id}-{rec.msg_id}")
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    # ---- the background ----------------------------------------------------------------------------------------
    async def _run(self, job: Job, trace_id: str) -> None:
        entities: list[dict[str, Any]] | None = None
        timeout = self.cfg().timeout_s
        try:
            check = await asyncio.wait_for(self.check(job), timeout)
            text, ents = CR_parse.card(check).render()
            entities = ents or None
        except CR_parse.CheckError as exc:
            text = exc.text
        except PDFR_reader.PdfError:
            text = "CR: PDF не читается (повреждён, защищён паролем или больше 5 МБ)."
        except FloodWait as exc:
            text = f"CR: Telegram просит подождать {int(exc.seconds)} с — повторите команду позже."
        except TelegramError as exc:
            text = f"CR: сообщение с чеком не получено из Telegram: {exc.code}."
        except TimeoutError:
            text = f"CR: чек не разобран за {timeout:g} с — повторите команду позже."
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("CR: /cr check of %s:%s failed", job.chat, job.target)
            self.svc.error("cr.check", exc=exc, account_id=job.account, chat_id=job.chat, msg_id=job.target,
                           trace_id=trace_id)
            text = "CR: чек не разобран — ошибка Autocash, она записана в журнал ошибок."
        await self._answer(job, text, entities)

    async def check(self, job: Job) -> CR_parse.Check:
        """The message with the receipt read by the account, its PDF downloaded and read."""
        read, download = self.svc.read_messages, self.svc.download
        assert read is not None and download is not None, "the core gives read_messages and download"
        found = [m for m in await read(job.account, job.chat, [job.target]) if m.msg_id == job.target]
        if not found:
            raise CR_parse.CheckError("no_message", "CR: сообщение не найдено (удалено или аккаунт его не видит).")
        msg = found[0]
        if msg.media_type != PDF:
            raise CR_parse.CheckError("no_pdf", "CR: в сообщении нет PDF-файла.")
        with tempfile.TemporaryDirectory(prefix="cr_") as folder:
            path = await download(job.account, job.chat, job.target, str(Path(folder) / "check.pdf"), urgent=True)
            if path is None:
                raise CR_parse.CheckError("no_file", "CR: файл чека не скачан из Telegram.")
            doc = await PDFR_reader.to_document(path)
        tpl = self.templates()
        return await asyncio.to_thread(CR_parse.read, doc, msg.file_name, tpl)

    async def _answer(self, job: Job, text: str, entities: list[dict[str, Any]] | None) -> None:
        create = self.svc.outbox
        if create is None:
            return
        draft = OutboundDraft(chat_id=job.chat, text=text, entities=entities, rule=f"command.{COMMAND}",
                              kind="command_reply", reply_to=job.command,
                              via_account=job.account if job.chat > 0 else None, dedup_key=job.key)
        try:
            await create(draft, NAME)
        except Exception as exc:
            log.exception("CR: the answer to %s:%s was not queued", job.chat, job.command)
            self.svc.error("cr.answer", exc=exc, account_id=job.account, chat_id=job.chat, msg_id=job.command)
