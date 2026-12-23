"""RM: roles of groups and users in PostgreSQL; /grole, /urole, /rm on the fake Telegram."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.directory import Directory
from autocash.modules.role_manager.RM_contract import manager_code, manager_codes
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, KASSA, LOGS, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

ADMIN = 8001
DEV = 8002
MANAGER = 8003
GROUP = -1003845234572634  # a supergroup with no role: "other" by default
BASIC = -4456727448  # a basic group with no role
BARE = 3845234572634


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}}
    return config


async def rm_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    fake.add_chat(GROUP, "supergroup", members=(ACCOUNT,))
    fake.add_chat(BASIC, "group", members=(ACCOUNT,))
    users = {ADMIN: "admin", DEV: "dev", MANAGER: "manager"}  # written into rm_users at start
    return await started(app_factory(cfg=cfg, modules=[RoleManagerModule(users)]))


async def stored(app: App, chat_id: int) -> int:
    return int(await app.db.pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", chat_id))


async def ask(fake: FakeTelegram, chat_id: int, text: str, sender: int = ADMIN) -> str:
    before = len(sent_by(fake, chat_id))
    fake.post(chat_id, sender, text)
    await wait_for(lambda: len(sent_by(fake, chat_id)) > before, what=f"answer to {text}")
    return sent_by(fake, chat_id)[-1][1]


def logs(fake: FakeTelegram) -> list[str]:
    return [t for _, t in sent_by(fake, LOGS)]


async def test_tables_roles_and_the_seed(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    roles = {(r["code"], r["scope"]) for r in await app.db.pool.fetch("SELECT code, scope FROM rm_roles")}
    # A player is no role: it is the PlayerID of the module players (D-RM-18).
    assert {c for c, s in roles if s == "user"} == {"user", "user_vip", "casher", "casher_polygon", "support",
                                                       "manager", "admin", "dev"}
    assert {c for c, s in roles if s == "group"} == {"other", "tech", "dop", "ww", "cbc", "cbcdb", "focus", "ts",
                                                           "bufferbox", "index", "polygon", "sup",
                                                           "failcheck", "wwlogs", "command", "asdebug",
                                                           "botincome", "bothold", "botsup", "botlog", "mgr", "info",
                                                           "cbc_design"}
    users = {r["tg_id"]: r["role"] for r in await app.db.pool.fetch("SELECT tg_id, role FROM rm_users")}
    assert users == {ADMIN: "admin", DEV: "dev", MANAGER: "manager"}
    rights = await app.db.pool.fetch("SELECT role, command FROM rm_permissions")
    assert [(r["role"], r["command"]) for r in rights] == [("admin", "*")]
    directory = app.store.directory
    assert directory.allowed(DEV) == {"*"} and directory.allowed(ADMIN) == {"*"}
    assert directory.allowed(MANAGER) == set() and directory.allowed(PLAYER) == set()
    assert directory.user_role(PLAYER) == "user"  # not in the table: a user


async def test_group_without_role_is_other_and_not_read(app_factory: AppFactory, fake: FakeTelegram,
                                                        cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    assert app.store.current.source(GROUP).roles == frozenset({"other"})
    assert app.store.current.source(GROUP).policy == "presence"
    fake.post(GROUP, PLAYER, "note: not read")
    fake.post(KASSA, PLAYER, "note: read")  # a source of the configuration is read as before
    await app.idle()
    assert await stored(app, GROUP) == 0
    assert await stored(app, KASSA) == 1


async def test_grole_sets_the_role_logs_it_and_tells_nothing_to_the_group(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    answer = await ask(fake, KASSA, f"/grole {BARE} tech")
    assert answer == f"Группа {BARE}: роль tech (было: роль other (по умолчанию))."
    row = await app.db.pool.fetchrow("SELECT role, updated_by FROM rm_groups WHERE group_tg_id = $1", BARE)
    assert (row["role"], row["updated_by"]) == ("tech", ADMIN)
    history = await app.db.pool.fetchrow("SELECT author, before, after FROM rm_history WHERE entity = 'group'")
    assert (history["author"], history["before"], history["after"]) == (ADMIN, None, "tech")
    await wait_for(lambda: any(t.startswith("[RM] ✅ Роль группы") for t in logs(fake)),
                   what="the change in logs")
    assert sent_by(fake, GROUP) == []  # the group itself is told nothing
    fake.post(GROUP, PLAYER, "note: now read")  # tech is read (policy full)
    await app.idle()
    assert await stored(app, GROUP) == 1


async def test_every_id_form_show_and_remove(app_factory: AppFactory, fake: FakeTelegram,
                                             cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    assert "роль dop (было" in await ask(fake, KASSA, "/grole -1003845234572634 dop")
    assert await ask(fake, KASSA, "/grole 1003845234572634") == f"Группа {BARE}: роль dop"
    assert "уже установлена" in await ask(fake, KASSA, f"/grole -{BARE} dop")
    assert "роль other (было: роль dop)" in await ask(fake, KASSA, f"/grole {BARE} -dop")
    assert "4456727448: роль ww" in await ask(fake, KASSA, "/rm set -4456727448 ww")  # a group role: a group
    assert app.store.directory.groups == {BARE: "other", 4456727448: "ww"}


async def test_urole_and_rm_set_for_users(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    assert await ask(fake, KASSA, f"/urole {MANAGER}") == f"Пользователь {MANAGER}: роль manager"
    answer = await ask(fake, KASSA, f"/urole {MANAGER} support")
    assert answer == f"Пользователь {MANAGER}: роль support (было: manager)."
    assert "роль admin (было: support)" in await ask(fake, KASSA, f"/rm set {MANAGER} Admin")  # a user role: a user
    assert app.store.directory.allowed(MANAGER) == {"*"}
    assert await app.db.pool.fetchval("SELECT role FROM rm_users WHERE tg_id = $1", MANAGER) == "admin"
    # No such user: the author is told, nothing changes.
    assert "нет в базе пользователей" in await ask(fake, KASSA, f"/urole {PLAYER} admin")
    assert "нет в базе пользователей" in await ask(fake, KASSA, f"/rm set {PLAYER} admin")
    assert "роли 'bogus' нет" in await ask(fake, KASSA, f"/rm set {MANAGER} bogus")
    assert "роли пользователя 'tech' нет" in await ask(fake, KASSA, f"/urole {MANAGER} tech")


async def test_without_rights_nothing_in_the_chat_a_notice_in_logs(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    fake.post(KASSA, MANAGER, f"/grole {BARE} tech")  # a manager has no commands for now
    fake.post(GROUP, PLAYER, "/rm ?")  # a user without rights, in a group that is not read
    fake.post(GROUP, PLAYER, "/rm ?")
    fake.post(KASSA, PLAYER, "/start")  # not our command: no reaction at all
    await app.idle()
    await wait_for(lambda: len([t for t in logs(fake) if "Отказ в правах" in t]) == 2, what="notices")
    notices = [t for t in logs(fake) if "Отказ в правах" in t]
    assert any(f"кто: {MANAGER} (manager)\n├ команда: /grole" in t for t in notices)
    assert any(f"кто: {PLAYER} (user)\n├ команда: /rm" in t for t in notices)  # once: 1 per 10 min
    assert sent_by(fake, KASSA) == [] and sent_by(fake, GROUP) == []
    assert app.store.directory.groups == {}
    denied = await app.db.pool.fetchval("SELECT count(*) FROM trace_module WHERE reason_code = 'ACCESS_DENIED'")
    assert denied == 3


async def test_dev_may_always_run_commands(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    await app.db.pool.execute("DELETE FROM rm_permissions")  # even with no rights in the table
    await app.modules[0].reload()  # type: ignore[attr-defined]
    assert "роль tech" in await ask(fake, KASSA, f"/grole {BARE} tech", sender=DEV)


async def test_rm_question_in_a_group_that_is_not_read(app_factory: AppFactory, fake: FakeTelegram,
                                                       cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    fake.post(GROUP, PLAYER, "note: not read")
    assert await ask(fake, GROUP, "/rm ?") == f"Группа {BARE}: роль other (по умолчанию)"
    await app.idle()
    # Only the command is stored, the rest of the group is still not read.
    texts = [r["text"] for r in await app.db.pool.fetch("SELECT text FROM messages WHERE chat_id = $1", GROUP)]
    assert texts == ["/rm ?"]


async def test_rm_id_shows_the_tgid_of_the_chat(app_factory: AppFactory, fake: FakeTelegram,
                                                cfg: dict[str, Any]) -> None:
    await rm_app(app_factory, fake, cfg)
    assert await ask(fake, GROUP, "/rm id") == f"Группа: TGID {GROUP}\nДля /grole: {BARE}"
    assert await ask(fake, BASIC, "/rm ID") == f"Группа: TGID {BASIC}\nДля /grole: 4456727448"
    fake.add_chat(ADMIN, "private", members=(ACCOUNT,))
    assert await ask(fake, ADMIN, "/rm id") == f"Личный диалог: TGID {ADMIN}"
    fake.post(GROUP, PLAYER, "/rm id")  # no rights: nothing in the chat
    await wait_for(lambda: any("команда: /rm" in t for t in logs(fake)), what="the refusal in logs")
    assert sum("TGID" in t for _, t in sent_by(fake, GROUP)) == 1


async def test_roles_survive_a_restart_without_postgres(app_factory: AppFactory, fake: FakeTelegram,
                                                        cfg: dict[str, Any], tmp_path: Path) -> None:
    await rm_app(app_factory, fake, cfg)
    await ask(fake, KASSA, f"/grole {BARE} tech")
    # The snapshot next to the buffer holds the roles: read before PostgreSQL is reachable.
    snapshot = Directory()
    assert snapshot.load(tmp_path / "directory.json")
    assert snapshot.groups == {BARE: "tech"} and snapshot.user_role(ADMIN) == "admin"
    assert snapshot.policy("tech") == "full" and snapshot.allowed(DEV) == {"*"}


def test_a_title_of_a_new_role_is_made_of_its_code() -> None:
    from autocash.modules.role_manager.RM_module import role_title
    assert role_title("newgrop") == "Newgrop"
    assert role_title("new_grop") == "New Grop"
    assert role_title("casher_of_polygon") == "Casher of Polygon"
    assert role_title("the_big_one") == "The Big One"


async def test_roles_are_added_from_the_bot(app_factory: AppFactory, fake: FakeTelegram,
                                            cfg: dict[str, Any]) -> None:
    """D-RM-24: /urole add <code>, /grole add <code> [policy]; admin and dev only; no deletion."""
    app = await rm_app(app_factory, fake, cfg)
    directory = app.store.directory
    assert "добавлена: New Grop" in await ask(fake, GROUP, "/grole add new_grop")
    assert directory.roles["new_grop"].scope == "group" and directory.policy("new_grop") == "full"
    assert "политика presence" in await ask(fake, GROUP, "/grole add quiet presence")
    assert directory.policy("quiet") == "presence"
    assert "(было: full)" in await ask(fake, GROUP, "/grole add new_grop meta")  # the policy after the creation
    assert await app.db.pool.fetchval("SELECT policy FROM rm_roles WHERE code = 'new_grop'") == "meta"
    assert "добавлена: Casher X" in await ask(fake, GROUP, "/urole add casher_x")
    assert directory.permissions.get("casher_x", set()) == directory.permissions.get("user", set())  # as `user`
    assert "политика presence" in await ask(fake, GROUP, "/grole add only_write write")  # write = presence
    row = await app.db.pool.fetchrow("SELECT scope, policy FROM rm_roles WHERE code = 'casher_x'")
    assert tuple(row) == ("user", None)
    assert "уже есть" in await ask(fake, GROUP, "/urole add casher_x")
    assert "уже есть" in await ask(fake, GROUP, "/grole add casher_x")  # one code is one role in any scope
    assert "политика 'wide' неизвестна" in await ask(fake, GROUP, "/grole add other_one wide")
    assert "латиница" in await ask(fake, GROUP, "/urole add Bad-Code")
    assert any("овая роль группы new_grop" in t for t in logs(fake))
    assert "роль new_grop" in await ask(fake, GROUP, f"/grole {GROUP} new_grop")  # the new role is given as any
    before = len(sent_by(fake, GROUP))
    fake.post(GROUP, MANAGER, "/urole add sneaky")  # a manager has no right: nothing in the chat
    await wait_for(lambda: any("Отказ в правах" in t for t in logs(fake)), what="the refusal")
    assert len(sent_by(fake, GROUP)) == before and "sneaky" not in directory.roles


async def test_grole_without_an_id_takes_the_group_of_the_command(app_factory: AppFactory, fake: FakeTelegram,
                                                                   cfg: dict[str, Any]) -> None:
    """D-RM-28: `/grole <role>` sets the role of the group it is written in; `/grole` shows it."""
    app = await rm_app(app_factory, fake, cfg)
    assert "роль tech (было" in await ask(fake, GROUP, "/grole tech")
    assert app.store.directory.groups.get(BARE) == "tech"
    assert await ask(fake, GROUP, "/grole") == f"Группа {BARE}: роль tech"
    assert "Не выполнено" in await ask(fake, GROUP, "/grole nosuchrole")  # not a role: read as a group ID


async def test_grole_manager_group_with_a_name(app_factory: AppFactory, fake: FakeTelegram,
                                              cfg: dict[str, Any]) -> None:
    """`/grole manager <Имя>` (D-RM-31): the group role mgr, shown as «manager», and the mark of the manager; one group
    a manager; without a name - the common task group; another role removes the mark."""
    app = await rm_app(app_factory, fake, cfg)
    pool = app.db.pool
    assert "роль manager (lena)" in await ask(fake, GROUP, "/grole manager Lena")
    assert app.store.current.group_role(GROUP) == "mgr"
    assert await pool.fetchval("SELECT manager_name FROM rm_groups WHERE group_tg_id = $1", BARE) == "lena"
    assert "роль manager (lena)" in await ask(fake, GROUP, "/grole")
    assert "уже есть группа" in await ask(fake, KASSA, f"/grole {str(BASIC)[1:]} manager lena")
    assert "роль manager (общая)" in await ask(fake, GROUP, f"/grole {BARE} manager")
    assert await pool.fetchval("SELECT manager_name FROM rm_groups WHERE group_tg_id = $1", BARE) is None
    assert "роль tech" in await ask(fake, GROUP, "/grole tech")
    assert app.store.current.group_role(GROUP) == "tech"
    assert "роль manager (olga)" in await ask(fake, GROUP, f"/grole {BARE} manager Olga")
    assert "роль other" in await ask(fake, GROUP, f"/grole {BARE} -manager")
    assert await pool.fetchval("SELECT manager_name FROM rm_groups WHERE group_tg_id = $1", BARE) is None


async def test_managers_by_code_or_name(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-RM-32: the managers of the config; /grole … manager and /urole … manager take the code or any spelling,
    keep the code; an unknown one is refused with the list; another role of the user drops his code."""
    cfg["modules"]["role_manager"] = {"config": {"managers": {"danil": ["Данил"], "vlad": ["Vlad", "Влад"]}}}
    app = await rm_app(app_factory, fake, cfg)
    pool = app.db.pool
    codes = await manager_codes(pool)
    assert manager_code(codes, " ВЛАД ") == "vlad" and manager_code(codes, "Kolya") == "kolya"
    assert manager_code(codes, "") is None
    assert "роль manager (danil)" in await ask(fake, GROUP, "/grole manager Данил")
    assert await pool.fetchval("SELECT manager_name FROM rm_groups WHERE group_tg_id = $1", BARE) == "danil"
    answer = await ask(fake, GROUP, "/grole manager Olga")
    assert "менеджера 'Olga' нет" in answer and "danil (Данил)" in answer
    await pool.execute("INSERT INTO rm_users (tg_id, role) VALUES (8010, 'user')")
    assert "роль manager (danil — Данил)" in await ask(fake, GROUP, "/urole 8010 manager danil")
    assert app.store.directory.user_role(8010) == "manager"
    assert "роль manager (vlad — Vlad)" in await ask(fake, GROUP, "/urole 8010 manager Влад")
    assert "роль manager (vlad — Vlad)" in await ask(fake, GROUP, "/urole 8010")
    assert "менеджера" in await ask(fake, GROUP, "/urole 8010 manager kolya")
    await ask(fake, GROUP, "/urole 8010 support")
    assert await pool.fetchval("SELECT manager_code FROM rm_users WHERE tg_id = 8010") is None


async def test_content_mark(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-BOT-10: /urole <TGID> manager content - the role manager and the mark content; -content takes the mark off."""
    app = await rm_app(app_factory, fake, cfg)
    pool = app.db.pool
    await pool.execute("INSERT INTO rm_users (tg_id, role) VALUES (8011, 'user')")
    assert "роль manager, доступ content выдан" in await ask(fake, GROUP, "/urole 8011 manager content")
    assert app.store.directory.user_role(8011) == "manager"
    assert await pool.fetchval("SELECT content FROM rm_v_users WHERE tg_id = 8011") is True
    assert "доступ content уже есть" in await ask(fake, GROUP, "/urole 8011 manager content")
    assert "доступ content" in await ask(fake, GROUP, "/urole 8011")
    assert "доступ content снят" in await ask(fake, GROUP, "/urole 8011 -content")
    assert await pool.fetchval("SELECT content FROM rm_users WHERE tg_id = 8011") is False
    assert app.store.directory.user_role(8011) == "manager"


async def test_the_roles_of_the_site_are_applied_at_the_start(app_factory: AppFactory, fake: FakeTelegram,
                                                              cfg: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
                                                              tmp_path: Path) -> None:
    """D-RM-33: the roles picked on the site wait in site_roles.json; Role Manager sets them at its start and empties
    the file; the second level of manager: a code, content, basic (exclusive)."""
    from autocash import platform
    from autocash.modules.role_manager import RM_site

    monkeypatch.setattr(platform, "_data", tmp_path)
    cfg["modules"]["role_manager"] = {"config": {"managers": {"danil": ["Данил"]}}}
    RM_site.save(tmp_path / RM_site.FILE, {ADMIN: {"role": "manager", "sub": "danil"},
                                           MANAGER: {"role": "manager", "sub": "content"},
                                           DEV: {"role": "boss", "sub": None}})
    app = await rm_app(app_factory, fake, cfg)
    pool = app.db.pool
    row = await pool.fetchrow("SELECT role, manager_code, content FROM rm_users WHERE tg_id = $1", ADMIN)
    assert tuple(row) == ("manager", "danil", False) and app.store.directory.user_role(ADMIN) == "manager"
    row = await pool.fetchrow("SELECT role, manager_code, content FROM rm_users WHERE tg_id = $1", MANAGER)
    assert tuple(row) == ("manager", None, True)
    assert app.store.directory.user_role(DEV) == "dev"  # no such role: left as it is
    assert not (tmp_path / RM_site.FILE).exists()
    await wait_for(lambda: any("Роль пользователя изменена" in t and "сайт касс" in t for _, t in sent_by(fake, LOGS)),
                   timeout=30, what="the card of the change")


async def test_the_design_group_gets_its_role(app_factory: AppFactory, fake: FakeTelegram,
                                              cfg: dict[str, Any]) -> None:
    """D-RM-35: the migration gives the role only in the base that knows the group, and never takes another role."""
    app = await rm_app(app_factory, fake, cfg)
    pool = app.db.pool
    sql = (Path(__file__).parents[1] / "RM_migrations" / "034_rm_cbc_design.sql").read_text(encoding="utf-8")
    role = "SELECT role FROM rm_groups WHERE group_tg_id = 5076808339"
    assert await pool.fetchval(role) is None
    await pool.execute("INSERT INTO chat_membership (chat_id, account_id, can_send) VALUES (-5076808339, $1, true)",
                       ACCOUNT)
    await pool.execute(sql)
    assert await pool.fetchval(role) == "cbc_design"
    await pool.execute("UPDATE rm_groups SET role = 'cbc' WHERE group_tg_id = 5076808339")
    await pool.execute(sql)
    assert await pool.fetchval(role) == "cbc"
