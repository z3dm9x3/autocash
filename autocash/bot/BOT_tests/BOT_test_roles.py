"""Bot (D-BOT-1, D-BOT-2): users and roles in the bot, /bot role, the stub of a role without a flow, the menu of user,
appeals by the buttons. The router on a real PostgreSQL; the answers are caught instead of the Outbox."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from autocash.bot import BOT_router
from autocash.bot.BOT_config import (
    BotConfig,
    BotsupConfig,
    BotTexts,
    ContentTexts,
    CredentialsError,
    TaskTexts,
    load_credentials,
)
from autocash.bot.BOT_router import Router
from autocash.core.storage.pg import Database

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = {
    "role_manager": ROOT / "autocash/modules/role_manager/RM_migrations",
    "players": ROOT / "autocash/modules/players/players_migrations",
    "ticket_system": ROOT / "autocash/modules/ticket_system/TS_migrations",
    "autosup_1_0": ROOT / "autocash/modules/autosup_1_0/AS_migrations",
    "informator": ROOT / "autocash/modules/informator/IF_migrations",
    "bot": ROOT / "autocash/bot/BOT_migrations",
    "orders": ROOT / "autocash/modules/orders/orders_migrations",  # the geo of a cashier (D-BOT-14)
}
BOT_ID = 900
INCOME = -1001000000900
DEV, ADMIN, MANAGER, PLAYER, CASHER, VIP = 100, 200, 300, 400, 500, 600
T = BotTexts()
CFG = BotConfig(botsup=BotsupConfig(operator_hours="00:00-24:00"))  # the operators always work


class Runtime:
    def __init__(self, groups: dict[int, str]) -> None:
        self.groups = groups

    config = SimpleNamespace(modules={})  # no sheet of the kassas

    def group_role(self, chat_id: int) -> str | None:
        return self.groups.get(chat_id)


class Services:
    def __init__(self) -> None:
        self.cards: list[Any] = []
        self.groups = {INCOME: "botincome"}
        self.members: dict[int, tuple[list[int], str | None]] = {INCOME: ([BOT_ID], "income")}

    def notify(self, card: Any, **_: Any) -> None:
        self.cards.append(card)

    def runtime(self) -> Runtime:
        return Runtime(self.groups)

    def chats(self) -> dict[int, tuple[list[int], str | None]]:
        return self.members

    def usernames(self) -> dict[int, str]:
        return {BOT_ID: "cash_sup_bot"}


class Chat:
    """What the bot would send: (chat, text, markup, rule, edit)."""

    def __init__(self) -> None:
        self.out: list[tuple[int, str, dict[str, Any] | None, str, int | None]] = []
        self.user = 0

    async def send(self, text: str, *, markup: dict[str, Any] | None = None, rule: str = "bot.reply",
                   chat_id: int | None = None, dedup_key: str | None = None, edit: int | None = None,
                   entities: list[dict[str, Any]] | None = None, priority: int | None = None) -> int | None:
        self.out.append((chat_id if chat_id is not None else self.user, text, markup, rule, edit))
        return len(self.out)

    def to(self, chat_id: int) -> list[tuple[str, dict[str, Any] | None, str, int | None]]:
        return [(text, markup, rule, edit) for c, text, markup, rule, edit in self.out if c == chat_id]


@pytest.fixture
async def db(pg_dsn: str) -> AsyncIterator[Database]:
    database = Database(pg_dsn)
    await database.connect()
    await database.migrate(MIGRATIONS, {"autosup_1_0": ("ticket_system",), "bot": ("informator", "orders"),
                                        "orders": ("role_manager", "players")})
    yield database
    await database.close()


@pytest.fixture
def svc() -> Services:
    return Services()


@pytest.fixture
def chat() -> Chat:
    return Chat()


@pytest.fixture
def router(db: Database, svc: Services) -> Router:
    return Router(db.pool, lambda: CFG, svc.notify, svc)


async def say(router: Router, chat: Chat, tg_id: int, text: str = "", *, data: str | None = None,
              msg_id: int = 1) -> list[tuple[str, dict[str, Any] | None, str, int | None]]:
    chat.out.clear()
    chat.user = tg_id
    await router.on_message(BOT_ID, tg_id, text, msg_id, datetime.now(UTC), chat.send, data=data)
    return chat.to(tg_id)


def texts(out: list[Any]) -> list[str]:
    return [o[0] for o in out]


def menu_titles(out: list[Any]) -> list[str]:
    markup = out[-1][1]
    return [row[0]["text"] for row in markup["inline"]]


# ---- users and roles: Role Manager (D-BOT-3) -------------------------------------------------------------------
async def rm(db: Database, tg_id: int, role: str, username: str | None = None) -> None:
    await db.pool.execute("INSERT INTO rm_users (tg_id, role, username) VALUES ($1, $2, $3) ON CONFLICT (tg_id) "
                          "DO UPDATE SET role = EXCLUDED.role", tg_id, role, username)


async def view_of(db: Database, tg_id: int) -> str | None:
    value: str | None = await db.pool.fetchval("SELECT view_role FROM bot_views WHERE tg_id = $1", tg_id)
    return value


async def test_the_role_is_the_one_of_role_manager(router: Router, chat: Chat, db: Database) -> None:
    assert texts(await say(router, chat, PLAYER, "/start")) == [T.menu]  # unknown to RM: user
    await rm(db, DEV, "dev")
    await rm(db, ADMIN, "admin")
    await rm(db, CASHER, "casher_polygon")
    await rm(db, VIP, "user_vip")
    # admin / dev: the flow of manager with «⭐ Content» (D-BOT-10)
    assert texts(await say(router, chat, DEV, "/start")) == [ContentTexts().manager_menu]
    assert texts(await say(router, chat, ADMIN, "/start")) == [ContentTexts().manager_menu]
    assert texts(await say(router, chat, CASHER, "/start")) == [TaskTexts().menu]  # the flow of casher
    assert texts(await say(router, chat, VIP, "/start")) == [T.menu]
    assert await db.pool.fetchval("SELECT to_regclass('bot_users')") is None  # no list of its own


async def test_bot_role_only_above_manager(router: Router, chat: Chat, db: Database) -> None:
    await rm(db, MANAGER, "manager")
    assert texts(await say(router, chat, MANAGER, "/bot role user")) == [T.no_rights]
    assert texts(await say(router, chat, PLAYER, "/bot role dev")) == [T.no_rights]
    assert await view_of(db, MANAGER) is None


async def test_view_role_and_back(router: Router, chat: Chat, db: Database) -> None:
    await rm(db, DEV, "dev")
    await say(router, chat, DEV, "/bot role support")
    assert await view_of(db, DEV) == "support"
    assert texts(await say(router, chat, DEV, "что-нибудь")) == [T.role_stub.format(role="support")]
    await say(router, chat, DEV, "/bot role user")
    assert texts(await say(router, chat, DEV, "/start")) == [T.menu]  # the flow of user
    assert "Role Manager" in texts(await say(router, chat, DEV, "/bot role"))[0]  # rights stay: dev
    await say(router, chat, DEV, "/bot role dev")
    assert await view_of(db, DEV) is None
    assert "Нет такой роли" in texts(await say(router, chat, DEV, "/bot role boss"))[0]
    assert texts(await say(router, chat, DEV, f"/bot role casher {PLAYER}")) == [T.bot_usage]  # roles: /urole only


async def test_start_stub_for_roles_without_flow(router: Router, chat: Chat, db: Database) -> None:
    await rm(db, PLAYER, "support")
    assert texts(await say(router, chat, PLAYER, "/start")) == ["Вы - support"]
    await rm(db, DEV, "dev")
    await say(router, chat, DEV, "/bot role support")
    assert texts(await say(router, chat, DEV, "/start")) == ["Вы - support"]  # the active role
    assert await say(router, chat, DEV, data="m:operator") == []  # a press: nothing without a flow
    assert BOT_router.flow_of("user") is not None
    assert BOT_router.flow_of("support") is None  # an empty folder
    await rm(db, MANAGER, "manager")  # a manager without the mark content: only «Мои заявки» (D-BOT-11)
    assert texts(await say(router, chat, MANAGER, "/start")) == ["Меню менеджера"]


# ---- the flow of casher (D-BOT-7, D-BOT-8) -------------------------------------------------------------------------
async def test_start_of_a_cashier(router: Router, chat: Chat, db: Database) -> None:
    menu = TaskTexts().menu
    await rm(db, CASHER, "casher")
    assert texts(await say(router, chat, CASHER, "/start")) == [menu]
    assert texts(await say(router, chat, CASHER, "привет")) == [menu]
    assert await say(router, chat, CASHER, data="m:operator") == []  # not a button of the cashier
    await rm(db, CASHER, "casher_polygon")
    assert texts(await say(router, chat, CASHER, "/start")) == [menu]  # Polygon: the same flow
    await rm(db, CASHER, "user")  # the role is read at every /start
    assert texts(await say(router, chat, CASHER, "/start")) == [T.menu]
    await rm(db, DEV, "dev")
    await say(router, chat, DEV, "/bot role casher")
    assert texts(await say(router, chat, DEV, "/start")) == [menu]


# ---- the flow of user (D-BOT-2) ------------------------------------------------------------------------------------
async def test_menu_and_scamer_button(router: Router, chat: Chat, db: Database) -> None:
    out = await say(router, chat, PLAYER, "/start")
    assert texts(out) == [T.menu]
    assert menu_titles(out) == ["Бот пополнения", "Промо и акции", "Вопрос по депозиту", "Вопрос по выводу",
                                "Общие вопросы", "Стать партнёром", "Позвать оператора"]
    await db.pool.execute("INSERT INTO rm_users (tg_id, role, scamer) VALUES ($1, 'user', true)", PLAYER)
    out = await say(router, chat, PLAYER, "ещё")
    assert menu_titles(out)[-1] == "Почему меня заблокировали?"


async def test_scamer_by_another_tgid_of_the_player(router: Router, chat: Chat, db: Database) -> None:
    other = PLAYER + 1
    await db.pool.execute("INSERT INTO rm_users (tg_id, role, scamer) VALUES ($1, 'user', true)", other)
    await db.pool.execute("INSERT INTO players (player_id) VALUES (77) ON CONFLICT DO NOTHING")
    for tg in (PLAYER, other):
        await db.pool.execute("INSERT INTO players_nodes (kind, value, player_id) VALUES ('tg', $1, 77)", str(tg))
    out = await say(router, chat, PLAYER, "привет")
    assert "Почему меня заблокировали?" in menu_titles(out)


async def test_stub_buttons_do_nothing(router: Router, chat: Chat, db: Database) -> None:
    for code in ("topup", "partner", "blocked", "unknown"):
        assert await say(router, chat, PLAYER, data=f"m:{code}") == []  # «blocked»: hidden from a non-scamer
    assert await db.pool.fetchval("SELECT count(*) FROM as1_appeals") == 0


async def test_submenus_and_back(router: Router, chat: Chat) -> None:
    """«Вопрос по депозиту / выводу» - a submenu with «« Назад» / «Позвать оператора» at the bottom (D-BOT-5)."""
    out = await say(router, chat, PLAYER, data="m:deposit")
    assert texts(out) == ["Вопрос по депозиту"]
    assert out[0][1] is not None
    rows = out[0][1]["inline"]
    assert [r[0]["text"] for r in rows[:-1]] == ["Как пополнить", "Депозит не поступил"]
    assert rows[-1] == [{"text": T.back_button, "data": "b:"}, {"text": "Позвать оператора", "data": "m:operator"}]
    assert menu_titles(await say(router, chat, PLAYER, data="m:withdrawal"))[:-1] == ["Как вывести",
                                                                                     "Вывод не поступил"]
    assert texts(await say(router, chat, PLAYER, data="b:")) == [T.menu]  # «Назад» - the main menu


async def test_operator_opens_an_appeal_and_closes(router: Router, chat: Chat, db: Database) -> None:
    out = await say(router, chat, PLAYER, data="m:operator", msg_id=5)
    assert out == [(T.appeal_open, {"keyboard": [[T.close_button]]}, "bot.appeal.open", None)]
    row = await db.pool.fetchrow("SELECT * FROM as1_appeals")
    assert (row["tg_id"], row["account_id"], row["origin"], row["status"], row["category"]) == (
        PLAYER, BOT_ID, "bot", "operator", "OTHER")
    card = chat.to(INCOME)
    assert len(card) == 1 and card[0][0].startswith(f"[Бот] ❗ Обращение #{row['id']} — открыто")
    assert "├ кнопка: Позвать оператора" in card[0][0] and "@cash_sup_bot" in card[0][0]
    assert card[0][0].endswith("└ текст: —")
    # the appeal is open: no menu, messages are kept, a second press is refused
    assert await say(router, chat, PLAYER, "у меня вопрос", msg_id=6) == []
    assert await db.pool.fetchval("SELECT text FROM as1_messages WHERE appeal_id = $1", row["id"]) == "у меня вопрос"
    assert texts(await say(router, chat, PLAYER, data="m:operator")) == [T.appeal_exists]
    # the card was delivered: closing edits it
    await db.pool.execute(
        "INSERT INTO outbound_tasks (trace_id, dedup_key, module, rule, kind, priority, chat_id, text, random_id, "
        "queued_at, status, delivered_msg_id, target_type, binding) VALUES (gen_random_uuid(), $1, 'bot', 'bot.card', "
        "'notify', 5, $2, 'x', 1, now(), 'delivered', 42, 'group', 'explicit')",
        f"bot:card:{row['id']}:{INCOME}", INCOME)
    out = await say(router, chat, PLAYER, T.close_button)
    assert out == [(T.appeal_closed, {"remove": True}, "bot.appeal.closed", None)]
    assert await db.pool.fetchval("SELECT status FROM as1_appeals") == "closed"
    edit = chat.to(INCOME)[0]
    assert edit[3] == 42 and "Обращение" in edit[0] and "— закрыто" in edit[0] and "(игроком)" in edit[0]
    assert edit[0].endswith("└ текст: у меня вопрос")
    assert texts(await say(router, chat, PLAYER, "снова")) == [T.menu]  # the menu again


async def test_blocked_for_a_scamer(router: Router, chat: Chat, db: Database) -> None:
    await db.pool.execute("INSERT INTO rm_users (tg_id, role, scamer) VALUES ($1, 'user', true)", PLAYER)
    await say(router, chat, PLAYER, data="m:blocked")
    row = await db.pool.fetchrow("SELECT category, case_type FROM as1_appeals")
    assert (row["category"], row["case_type"]) == ("BLOCK", "BLOCK-GEN")
    assert "├ scamer: да" in chat.to(INCOME)[0][0]


async def test_no_card_group_is_reported(router: Router, chat: Chat, svc: Services) -> None:
    svc.groups.clear()
    await say(router, chat, PLAYER, data="m:operator")
    assert chat.to(INCOME) == [] and "botincome" in str(svc.cards[-1].title)


# ---- credentials ---------------------------------------------------------------------------------------------------
def test_credentials(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    with pytest.raises(CredentialsError):
        load_credentials(BotConfig(env_file=str(env)), tmp_path)
    env.write_text("BOT_TOKEN=1:abc\nOWNER_ID=42\nBOT_API_ID=7\nBOT_API_HASH=h\n", encoding="utf-8")
    creds = load_credentials(BotConfig(env_file=str(env)), tmp_path)
    assert (creds.token, creds.api_id, creds.api_hash) == ("1:abc", 7, "h")
    env.write_text("BOT_TOKEN=1:abc\n", encoding="utf-8")
    acc = tmp_path / "acc_1 A"
    acc.mkdir()
    (acc / "account.env").write_text("TG_API_ID=9\nTG_API_HASH=x\nTG_PHONE=+1\n", encoding="utf-8")
    creds = load_credentials(BotConfig(env_file=str(env)), tmp_path)
    assert (creds.api_id, creds.api_hash) == (9, "x")
