"""D-CORE-3: the text of private dialogs is kept forever, the text of groups goes when its term expires (FT-5.3)."""

from __future__ import annotations

from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

PLAYER = 9701


async def test_private_text_stays_and_group_text_expires(app_factory: AppFactory, fake: FakeTelegram) -> None:
    fake.add_chat(PLAYER, "private", "player", members=(ACCOUNT,))
    group = next(c for c, chat in fake.chats.items() if c < 0 and ACCOUNT in chat.members)
    app = await started(app_factory())
    pool = app.db.pool
    fake.post(PLAYER, PLAYER, "вопрос в личке")
    fake.post(group, PLAYER, "сообщение в группе")
    await wait_for(lambda: pool.fetchval("SELECT count(*) = 2 FROM messages WHERE sorted_at IS NOT NULL"),
                   what="sorted")
    rows = await pool.fetch("SELECT chat_id, text_expires_at FROM messages")
    terms = {r["chat_id"]: r["text_expires_at"] for r in rows}
    assert terms[PLAYER] is None and terms[group] is not None

    # A private message stored before the change still carries a term: it is not cleared either.
    await pool.execute("UPDATE messages SET text_expires_at = now() - interval '1 day'")
    await app.run_maintenance()
    assert {r["chat_id"]: r["text"] for r in await pool.fetch("SELECT chat_id, text FROM messages")} == {
        PLAYER: "вопрос в личке", group: None}
