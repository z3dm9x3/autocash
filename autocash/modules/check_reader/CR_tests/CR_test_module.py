"""CR: /cr check on the fake Telegram and a real PostgreSQL - the PDF downloaded by the account, read, answered
through the Outbox in reply to the command; the errors; the rights (manager+, D-CR-1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.check_reader.CR_module import HELP, NO_REPLY, CheckReaderModule
from autocash.modules.pdf_reader.PDFR_tests.PDFR_make import make_pdf
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import sent_by, started, wait_for

MANAGER = 8003
CASHER = 6001
GROUP = -1003845234572634  # a supergroup with no role: not read, the command works anyway («везде»)
PLAYER = 7001

# Latin templates: the test PDF (Helvetica) has latin letters only; this also tests `banks_file`.
BANKS = """
banks:
  - id: test
    name: Test Bank
    detect: [TESTBANK]
    fields:
      sender_bank: [value: Test Bank]
common:
  transfer_at: [label: Date]
  amount: [label: Amount]
  receiver_name: [label: Receiver]
  receiver_phone: [label: Phone]
  status: [label: Status]
status: {ok: [success], fail: [declined]}
"""
RECEIPT = ["TESTBANK receipt", "Date 03.12.2026 18:02:58", "Amount 1 500 RUB", "Receiver Ivan I.",
           "Phone +7 900 111-22-33", "Status Success"]


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    banks = tmp_path / "banks.yaml"
    banks.write_text(BANKS, "utf-8")
    config["modules"] = {"check_reader": {"config": {"banks_file": str(banks)}}}
    config["users"] = {MANAGER: ["manager"], CASHER: ["casher"]}
    return config


async def cr_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    fake.add_chat(GROUP, "supergroup", members=(ACCOUNT,))
    return await started(app_factory(cfg=cfg, modules=[CheckReaderModule()]))


def pdf(fake: FakeTelegram, name: str, data: bytes) -> FakeMessage:
    fake.files[name] = data
    return fake.post(GROUP, PLAYER, "", media_type="pdf", file_name=name)


async def ask(fake: FakeTelegram, text: str, reply_to: FakeMessage | None = None, sender: int = MANAGER) -> str:
    before = len(sent_by(fake, GROUP))
    fake.post(GROUP, sender, text, reply_to=reply_to.id_for(ACCOUNT) if reply_to is not None else None)
    await wait_for(lambda: len(sent_by(fake, GROUP)) > before, what=f"the answer to {text}")
    return sent_by(fake, GROUP)[-1][1]


async def test_the_receipt_in_the_normal_form_in_reply_to_the_command(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await cr_app(app_factory, fake, cfg)
    msg = pdf(fake, "Чек_1500.pdf", make_pdf(RECEIPT, created="D:20261203150303Z"))
    answer = await ask(fake, "/cr check", msg)
    assert answer.splitlines() == [
        "[CR] 🧾 Чек · Test Bank",
        "├ файл: Чек_1500.pdf",
        "├ перевод: 03.12.2026 18:02:58 МСК",
        "├ сумма: 1 500 ₽",
        "├ отправитель: — · — · Test Bank",
        "├ получатель: Ivan I. · +79001112233 · —",
        "├ операция СБП: —",
        "├ финализация: ✅ Success",
        "└ документ создан: 03.12.2026 18:03:03 МСК",  # 15:03:03 UTC of the metadata
    ]
    row = await app.db.pool.fetchrow("SELECT reply_to, kind, entities IS NOT NULL AS ents FROM outbound_tasks "
                                     "WHERE rule = 'command.cr'")
    command = next(m for m in fake.chats[GROUP].messages if m.text == "/cr check")
    assert (row["reply_to"], row["kind"], row["ents"]) == (command.id_for(ACCOUNT), "command_reply", True)


async def test_the_errors_are_answered(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    await cr_app(app_factory, fake, cfg)
    assert await ask(fake, "/cr") == HELP
    assert await ask(fake, "/cr check") == NO_REPLY
    text = fake.post(GROUP, PLAYER, "вот чек")
    assert await ask(fake, "/cr check", text) == "CR: в сообщении нет PDF-файла."
    assert "нет текста" in await ask(fake, "/cr check", pdf(fake, "scan.pdf", make_pdf([])))
    assert "данных чека нет" in await ask(fake, "/cr check", pdf(fake, "letter.pdf", make_pdf(["Hello", "World"])))
    assert "не читается" in await ask(fake, "/cr check", pdf(fake, "broken.pdf", b"%PDF-1.4 broken"))


async def test_only_managers_and_higher(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    await cr_app(app_factory, fake, cfg)
    msg = pdf(fake, "check.pdf", make_pdf(RECEIPT))
    before = len(sent_by(fake, GROUP))
    fake.post(GROUP, CASHER, "/cr check", reply_to=msg.id_for(ACCOUNT))
    await wait_for(lambda: any("/cr" in t for _, t in sent_by(fake, LOGS)), what="the refusal in logs")
    assert len(sent_by(fake, GROUP)) == before  # the chat gets nothing (D-RM-8)
    assert "[CR] 🧾 Чек · Test Bank" in await ask(fake, "/cr check", msg)  # a manager is answered
