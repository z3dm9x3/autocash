"""EW: /endwork - the appeals of the day the support answered (D-AS-26)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from autocash.modules.autosup.AS_module import AutosupModule
from autocash.modules.autosup.EW.EW_module import EndworkModule, _diff
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

MANAGER, USER1, USER2, PLAYER1, PLAYER2 = 8101, 8102, 8103, 8201, 8202


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "accounts" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {},
                         "autosup": {"config": {"accounts_dir": str(tmp_path / "accounts")}},
                         "endwork": {"config": {"reports": []}}}
    return config


async def test_endwork_counts_the_answered_and_the_unanswered_chats(app_factory: AppFactory, fake: FakeTelegram,
                                                                    cfg: dict[str, Any]) -> None:
    for player in (PLAYER1, PLAYER2):
        fake.add_chat(player, "private", f"player {player}", members=(ACCOUNT,))
    rm = RoleManagerModule({MANAGER: "manager", USER1: "user"})
    app = await started(app_factory(cfg=cfg, modules=[rm, PlayersModule(), AutosupModule(), EndworkModule()]))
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
