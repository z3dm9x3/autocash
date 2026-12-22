"""EW: /endwork - the appeals of the day the support answered (D-AS-26)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from autocash.modules.autosup_1_0.EW.EW_module import MSK, EndworkModule, _diff
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, sent_by, started, wait_for

MANAGER, USER1, USER2, PLAYER1, PLAYER2 = 8101, 8102, 8103, 8201, 8202


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "accounts" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {}, "endwork": {"config": {"reports": []}}}
    config.setdefault("pool", {})["accounts_dir"] = str(tmp_path / "accounts")
    return config


async def test_endwork_counts_the_answered_and_the_unanswered_chats(app_factory: AppFactory, fake: FakeTelegram,
                                                                    cfg: dict[str, Any]) -> None:
    for player in (PLAYER1, PLAYER2):
        fake.add_chat(player, "private", f"player {player}", members=(ACCOUNT,))
    rm = RoleManagerModule({MANAGER: "manager", USER1: "user"})
    app = await started(app_factory(cfg=cfg, modules=[rm, PlayersModule(), EndworkModule()]))
    fake.post(PLAYER1, PLAYER1, "где мой вывод")
    fake.post(PLAYER1, ACCOUNT, "Сейчас посмотрю")  # the operator answers
    fake.post(PLAYER2, PLAYER2, "здравствуйте")  # nobody answers
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 3 FROM messages WHERE chat_id IN ($1, $2)",
                                                PLAYER1, PLAYER2), what="the messages stored")
    fake.post(LOGS, USER1, "/endwork")  # a user: refused, the chat gets nothing
    fake.post(LOGS, MANAGER, "/endwork")
    await wait_for(lambda: any(t.startswith("Обращений всего") for _, t in sent_by(fake, LOGS)), what="the report")
    text = next(t for _, t in sent_by(fake, LOGS) if t.startswith("Обращений всего"))
    assert text.splitlines()[0] == "Обращений всего: 1 (+1)"
    assert text.splitlines()[-1] == "Не решено: 1 (+1)"
    assert any(line.startswith("На ") and line.endswith(": 1 (+1)") for line in text.splitlines())


def test_the_difference() -> None:
    assert (_diff(5, 3), _diff(3, 5), _diff(2, 2)) == ("+2", "-2", "+0")


async def test_the_report_goes_by_a_member_of_logs_and_a_failure_is_tried_again(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], tmp_path: Path) -> None:
    """The account that works till 23:00 is not in `logs`; the member of `logs` is out of its hours: it writes."""
    now = datetime.now(MSK)
    if (now.hour == 23 and now.minute >= 55) or (now.hour == 0 and now.minute < 5):
        pytest.skip("the slot crosses midnight")
    at = now - timedelta(minutes=2)
    (tmp_path / "accounts" / f"acc_{ACCOUNT} test" / "account.yaml").write_text('work_hours: "00:00-01:00"\n',
                                                                                encoding="utf-8")
    cfg["modules"]["endwork"]["config"]["reports"] = [{"time": f"{at:%H:%M}"}]
    fake.add_chat(PLAYER1, "private", "player", members=(ACC2,))
    fake.chats[LOGS].members.discard(ACC2)
    mod = EndworkModule()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({}), PlayersModule(), mod],
                                    accounts=(ACCOUNT, ACC2)))
    good = mod.report

    async def broken(now: datetime | None = None) -> str:
        raise TimeoutError

    mod.report = broken  # type: ignore[method-assign]
    with pytest.raises(TimeoutError):
        await mod.periodic()
    assert await app.db.pool.fetchval("SELECT count(*) FROM ew_reports") == 0  # not marked as sent
    mod.report = good  # type: ignore[method-assign]
    await mod.periodic()
    await mod.periodic()
    await wait_for(lambda: any(t.startswith("Обращений всего") for _, t in sent_by(fake, LOGS)), what="the report")
    await app.idle()
    assert [a for a, t in sent_by(fake, LOGS) if t.startswith("Обращений всего")] == [ACCOUNT]
    assert await app.db.pool.fetchval("SELECT count(*) FROM ew_reports") == 1
