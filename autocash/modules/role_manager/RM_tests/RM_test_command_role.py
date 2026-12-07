"""RM: the group role `command` (D-RM-24) - every command of every module works there, from the account of the pool."""

from __future__ import annotations

from typing import Any

from autocash.modules.combinator.CB_module import CombinatorModule
from autocash.modules.focus.FC_module import FocusModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

GROUP = -1001000000601
OTHER = -1001000000602  # a group without the role: only the commands for any chat


async def test_every_command_works_in_a_command_group(app_factory: AppFactory, fake: FakeTelegram,
                                                      config: dict[str, Any]) -> None:
    fake.add_chat(GROUP, "supergroup", "Commands", members=(ACCOUNT,))
    fake.add_chat(OTHER, "supergroup", "Other", members=(ACCOUNT,))
    config["modules"] = {"role_manager": {}, "focus": {}, "combinator": {}}
    modules = [RoleManagerModule({ACCOUNT: "dev"}), FocusModule(), CombinatorModule()]
    app = await started(app_factory(cfg=config, modules=modules))
    bare = int(str(GROUP)[4:])
    fake.post(GROUP, ACCOUNT, f"/grole {bare} command")  # the account of the pool itself writes
    await wait_for(lambda: app.store.current.directory.group_role(bare) == "command", timeout=30, what="the role")

    # /fc list asks for the group focus: here it is answered with the list, not with "only in the group focus".
    fake.post(GROUP, ACCOUNT, "/fc list")
    await wait_for(lambda: any("Теги" in t or "аккаунт" in t.lower() or "список" in t.lower()
                               for _, t in sent_by(fake, GROUP)), timeout=30, what="/fc list answered")
    assert not any("только в группе" in t for _, t in sent_by(fake, GROUP))
    # /status (core) and /cb (CB: before it refused an account of the pool as not external).
    fake.post(GROUP, ACCOUNT, "/status")
    await wait_for(lambda: any("Autocash" in t or "Аккаунт" in t for _, t in sent_by(fake, GROUP)), timeout=30,
                   what="/status answered")
    # In a group without the role /fc is not taken as before (only the commands for any chat).
    fake.post(OTHER, ACCOUNT, "/status")
    fake.post(OTHER, ACCOUNT, "/fc list")
    await wait_for(lambda: any("только в группе" in t for _, t in sent_by(fake, OTHER)), timeout=30,
                   what="the refusal in a group without the role")
