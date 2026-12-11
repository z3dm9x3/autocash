"""RM: registration of a person who writes in private for the first time (D-RM-11, D-RM-30).

The protocols contact.first / contact.second are abolished: RM only writes the user, without looking at the
history of the dialog and without any call to Telegram.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest

from autocash.core.app import App
from autocash.modules.api import Context, Event, Module
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import started, wait_for

ADMIN = 8001
NEW = 9101  # writes for the first time ever
OLD = 9102  # wrote to the account before the monitor knew them
KNOWN = 9103  # is in rm_users already


class Recorder(Module):
    """A module that would take part in the old contact protocols: it must get nothing now."""

    name: ClassVar[str] = "recorder"
    protocols: ClassVar[list[str]] = ["contact.first", "contact.second"]

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def handle(self, event: Event, ctx: Context) -> None:
        return None

    async def on_protocol(self, protocol: str, subject: int, data: dict[str, Any]) -> None:
        self.calls.append((protocol, subject))


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "recorder": {}}
    return config


async def contact_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any],
                      recorder: Recorder) -> App:
    for user in (NEW, OLD, KNOWN):
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    # OLD has a history with the account from before: a message the monitor never saw.
    fake._acct_seq[ACCOUNT] += 1
    fake.chats[OLD].messages.append(FakeMessage(OLD, OLD, "давнее сообщение", datetime(2025, 1, 1, tzinfo=UTC),
                                                {ACCOUNT: fake._acct_seq[ACCOUNT]}))
    rm = RoleManagerModule({ADMIN: "admin", KNOWN: "user"})
    return await started(app_factory(cfg=cfg, modules=[rm, recorder]))


async def runs(app: App) -> list[tuple[str, int, str]]:
    rows = await app.db.pool.fetch("SELECT protocol, subject, status FROM protocol_runs ORDER BY id")
    return [(r["protocol"], int(r["subject"]), r["status"]) for r in rows]


async def test_new_person_is_registered_without_protocols(app_factory: AppFactory, fake: FakeTelegram,
                                                          cfg: dict[str, Any]) -> None:
    recorder = Recorder()
    app = await contact_app(app_factory, fake, cfg, recorder)
    fake.post(NEW, NEW, "здравствуйте")
    fake.post(OLD, OLD, "снова пишу")  # a history in Telegram changes nothing: it is not looked at
    await app.idle()
    fake.post(NEW, NEW, "ещё вопрос")
    await app.idle()
    await app.protocols.run_pending()
    assert recorder.calls == [] and await runs(app) == []
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 2 FROM rm_users WHERE tg_id = ANY($1)",
                                                [NEW, OLD]), what="both registered")
    rows = await app.db.pool.fetch("SELECT tg_id, role, source, had_dm FROM rm_users WHERE tg_id = ANY($1) "
                                   "ORDER BY tg_id", [NEW, OLD])
    assert [dict(r) for r in rows] == [{"tg_id": t, "role": "user", "source": "dm", "had_dm": True}
                                       for t in (NEW, OLD)]
    assert await app.db.pool.fetchval("SELECT count(*) FROM rm_history WHERE tg_id = $1", NEW) == 1
    assert app.store.directory.user_role(NEW) == "user"
    assert [t for _, chat, t, _ in fake.sent if chat in (NEW, OLD)] == []  # nothing is said to the user
    processed = await app.db.pool.fetchval(
        "SELECT count(*) FROM trace_module WHERE module = 'role_manager' AND status = 'processed'")
    assert processed == 3  # no MODULE_TIMEOUT: only the base
    columns = await app.db.pool.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'rm_users' "
        "AND column_name IN ('contact_protocol', 'contact_at')")
    assert columns == []


async def test_a_known_user_is_not_written_again(app_factory: AppFactory, fake: FakeTelegram,
                                                 cfg: dict[str, Any]) -> None:
    recorder = Recorder()
    app = await contact_app(app_factory, fake, cfg, recorder)
    # Imported users are in the base: nothing is written for them.
    await app.db.pool.execute("INSERT INTO rm_users (tg_id, source, had_dm) VALUES ($1, 'import:cmd', true)", NEW)
    fake.post(KNOWN, KNOWN, "привет")
    fake.post(NEW, NEW, "привет")  # the directory did not know them yet: the base decides
    await app.idle()
    await app.protocols.run_pending()
    assert recorder.calls == [] and await runs(app) == []
    assert await app.db.pool.fetchval("SELECT source FROM rm_users WHERE tg_id = $1", NEW) == "import:cmd"
    assert app.store.directory.user_role(KNOWN) == "user"
    assert app.store.directory.user_role(NEW) == "user"
