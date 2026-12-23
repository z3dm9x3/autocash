"""RM: roles of users and groups; commands /grole, /urole, /rm (RM_readme.md).

The roles live in PostgreSQL (tables rm_*, D-RM-7). The core keeps them in memory, with a local
snapshot, in its Directory: RM fills it at start and after every change, so the gateway and the
rights work while PostgreSQL is down.

Feedback (AGENTS.md, rule 9): the answer goes to the chat of the command; a change is written to
the group `logs`; the user or group whose role changed is told nothing. A command without rights
is not answered in the chat: the refusal goes to `logs` (D-RM-8).
"""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import ClassVar, cast

from pydantic import BaseModel

from autocash import platform
from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.commands.render import clip
from autocash.core.commands.rights import can_run, deny
from autocash.core.config.loader import Runtime
from autocash.core.config.schema import Policy
from autocash.core.directory import USER, RoleDef
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.record import MessageRecord
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.orders import orders_contract
from autocash.modules.role_manager import RM_active as active
from autocash.modules.role_manager import RM_managers as managers
from autocash.modules.role_manager import RM_site as site
from autocash.modules.role_manager import RM_store as store
from autocash.modules.role_manager.RM_ids import RMIdError, bare, resolve

log = logging.getLogger(__name__)

PREFIX = "RM"
ADD = "add"  # /urole add <code>, /grole add <code> [policy] (D-RM-24)
ADD_PRIORITY = 10  # the answer of a role command: after everything of the middle priority 5
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
POLICIES = ("full", "meta", "presence", "ignore")
POLICY_ALIASES = {"write": "presence"}  # «только запись» (заказчик, 2026-12-02)
PARTICLES = frozenset({"a", "an", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to", "и", "в", "на", "с",
                       "к", "по", "из", "за", "для", "или"})


def role_title(code: str) -> str:
    """new_grop -> New Grop, casher_of_polygon -> Casher of Polygon: every word capitalised but the particles
    (not the first word); `_` is a space."""
    words = code.split("_")
    return " ".join(w.capitalize() if i == 0 or w not in PARTICLES else w for i, w in enumerate(w for w in words if w))


SERVICE_USERS = frozenset({777000})  # Telegram's own service notifications
SCAMER = "scamer"  # a mark of a user, not a role (D-RM-21)
SUP = "sup"  # `/grole <ID> sup <КАССА>`: the role sup with a kassa (D-RM-29)
# `/grole <ID> manager [Имя]`: the task group of a manager (D-RM-31). The code `manager` is the role of users (one
# code is one role), so the group role is `mgr`; it is shown and typed as «manager».
MGR = "mgr"
MANAGER = "manager"
CONTENT = "content"  # a mark: makes the mailings of CB Content in the bot (D-BOT-10)
BOT = "bot"  # a mark: the user is a bot (a kassa bot that Telegram does not call one, D-AS-16)
USAGE = ("Использование:\n"
         "/grole <ID группы> <роль> — роль группы; /grole <ID группы> — показать\n"
         "/grole <роль> | /grole — то же для группы, где введена команда\n"
         "/grole <ID группы> sup <КАССА> [<КАССА> …] — sup одной или нескольких касс: их заявки идут в эту группу\n"
         "/grole <ID группы> manager [имя] — группа задач менеджера (без имени — общая: всё без менеджера)\n"
         "/urole <TGID> <роль> — роль пользователя; /urole <TGID> — показать\n"
         "/urole <TGID> manager <имя> — именной менеджер (имя — код или имя из таблицы: danil, Данил)\n"
         "/urole add <код> — новая роль пользователя\n"
         "/grole add <код> [full|meta|presence|write|ignore] — новая роль группы; с политикой у готовой роли — смена\n"
         "/urole <TGID> manager content — менеджер с доступом к Content в боте; /urole <TGID> -content — снять\n"
         "/urole <TGID> scamer | -scamer — метка scamer (снятие — со всех юзеров его PlayerID)\n"
         "/rm set <ID> <роль> — то же: по роли понятно, группа это или пользователь\n"
         "/rm ? — в группе: роль этой группы\n"
         "/rm list active | /rm list dop|ww active — активные группы (были заявки за 14 дней)\n"
         "/rm id — TGID этого чата: группы или личного диалога")


def chat_id_text(chat_id: int) -> str:
    """/rm id: the TGID of the chat the command was written in (D-RM-19)."""
    if chat_id > 0:
        return f"Личный диалог: TGID {chat_id}"
    return f"Группа: TGID {chat_id}\nДля /grole: {bare(chat_id)}"


class RMConfig(BaseModel):
    # The managers (D-RM-32): code -> [the name in the sheet of the kassas, other spellings]. Written into rm_managers.
    managers: dict[str, list[str]] = {}


def kassas_text(kassas: list[str]) -> str:
    return f"{'касса' if len(kassas) == 1 else 'кассы'} {', '.join(kassas)}"


class RoleManagerModule(Module):
    name: ClassVar[str] = "role_manager"
    subscriptions: ClassVar[list[str]] = ["command.grole", "command.urole", "command.rm"]
    commands: ClassVar[list[str]] = ["grole", "urole", "rm"]
    commands_any_chat: ClassVar[list[str]] = ["grole", "urole", "rm"]
    migrations: ClassVar[Path | None] = Path(__file__).parent / "RM_migrations"
    config_model: ClassVar[type[BaseModel] | None] = RMConfig
    private_dialogs: ClassVar[bool] = True  # every private message: contacts (D-RM-11)
    periodic_s: ClassVar[float | None] = 60.0  # the daily check of the status active (D-RM-25)

    def __init__(self, users: dict[int, str] | None = None) -> None:
        # Users written into rm_users at start if they are not there (tests and tools); the role of a
        # user who is already there is not changed. Production uses RM_cli or /urole.
        self._seed = dict(users or {})
        self._active: active.ActiveCheck | None = None
        self._kassas: dict[int, list[str]] = {}  # a group sup -> its kassas (D-RM-29, D-RM-34)
        self._managers: dict[int, str] = {}  # a task group of a manager -> his name (D-RM-31)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def rt(self) -> Runtime:
        rt: Runtime = self.svc.runtime()
        return rt

    def cfg(self) -> RMConfig:
        mod = self.rt().config.modules.get(self.name)
        return RMConfig.model_validate(mod.config if mod is not None else {})

    async def _sync_managers(self) -> None:
        """rm_managers = `managers` of the config (D-RM-32); an empty config leaves the table as it is."""
        managers = self.cfg().managers
        if not managers:
            return
        async with self.svc.db.pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM rm_managers WHERE NOT code = ANY($1::text[])",
                               [c.lower() for c in managers])
            for code, names in managers.items():
                name = names[0] if names else code
                await conn.execute(
                    "INSERT INTO rm_managers (code, name, aliases) VALUES ($1, $2, $3) ON CONFLICT (code) DO UPDATE "
                    "SET name = EXCLUDED.name, aliases = EXCLUDED.aliases", code.lower(), name, list(names[1:]))

    async def _manager_code(self, name: str) -> tuple[str | None, str]:
        """(the code of the manager, "") or (None, the error): any spelling of rm_managers; none configured - the
        name itself."""
        pool = self.svc.db.pool
        known = await pool.fetch("SELECT code, name FROM rm_managers ORDER BY code")
        if not known:
            return managers.fold(name), ""
        code = (await managers.manager_codes(pool)).get(managers.fold(name))
        if code is None:
            listed = ", ".join(f"{r['code']} ({r['name']})" for r in known)
            return None, f"Не выполнено: менеджера {name!r} нет. Менеджеры: {listed}."
        return str(code), ""

    async def _manager_title(self, code: str) -> str:
        name = await self.svc.db.pool.fetchval("SELECT name FROM rm_managers WHERE code = $1", code)
        return f"{code} — {name}" if name and name != code else code

    # ---- start: PostgreSQL -> the Directory of the core ----------------------------------------
    async def start(self) -> None:
        if self._seed:
            added = await store.add_users(self.svc.db.pool, self._seed, source="seed")
            if added:
                log.info("RM: users added at start: %s", added)
        await self.reload()
        await self.apply_site()

    async def apply_site(self) -> None:
        """The roles picked on the site of the kassas (RM_site, D-RM-33): applied at the start, the file emptied."""
        path = platform.data_dir() / site.FILE
        try:
            wanted = site.load(path)
        except (site.PendingError, OSError) as exc:
            self.svc.error("rm.site_roles", exc=exc)
            return
        if not wanted:
            return
        pool = self.svc.db.pool
        directory = self.rt().directory
        known = await managers.manager_codes(pool)
        for tg_id, want in wanted.items():
            role, sub = want["role"], want["sub"]
            if role not in directory.roles_of("user"):
                self.svc.error("rm.site_roles", error=f"{tg_id}: роли {role!r} нет")
                continue
            code = None
            if sub not in (None, site.BASIC, site.CONTENT):
                code = managers.manager_code(known, sub)
            row = await pool.fetchrow("SELECT role, manager_code, content FROM rm_users WHERE tg_id = $1", tg_id)
            if row is None:
                await store.add_users(pool, {tg_id: USER}, source="site")
                row = {"role": USER, "manager_code": None, "content": False}
            before = f"{row['role']}" + (f" ({site.level(row['role'], row['manager_code'], row['content'])})"
                                         if row["role"] == MANAGER else "")
            if row["role"] != role:
                await store.set_user_role(pool, tg_id, role, 0)
                directory.set_user(tg_id, role)
            content = sub == site.CONTENT if role == MANAGER else bool(row["content"])
            await pool.execute("UPDATE rm_users SET manager_code = $2, content = $3, updated_at = now() "
                               "WHERE tg_id = $1", tg_id, code if role == MANAGER else None, content)
            after = role + (f" ({sub or site.BASIC})" if role == MANAGER else "")
            if after != before:
                self.svc.notify(logcard.card("RM", "Роль пользователя изменена", logcard.SUCCESS)
                                .row("кто", logcard.User(tg_id)).row("роль", f"{before} → {after}")
                                .row("автор", "сайт касс"))
        site.save(path, {})

    async def reload(self) -> None:
        await self._sync_managers()
        roles, permissions, users, groups = await store.load(self.svc.db.pool)
        directory = self.rt().directory
        directory.replace(roles, permissions, users, groups)
        self._kassas = {}
        for r in await self.svc.db.pool.fetch("SELECT group_tg_id, kassa FROM rm_sup_kassas ORDER BY group_tg_id, pos"):
            self._kassas.setdefault(int(r["group_tg_id"]), []).append(str(r["kassa"]))
        self._managers = {int(r["group_tg_id"]): str(r["manager_name"]) for r in await self.svc.db.pool.fetch(
            "SELECT group_tg_id, manager_name FROM rm_groups WHERE manager_name IS NOT NULL")}
        directory.bots = {int(r["tg_id"]) for r in await self.svc.db.pool.fetch(
            "SELECT tg_id FROM rm_users WHERE is_bot")}

    async def _bot(self, rec: MessageRecord) -> None:
        """A private message whose sender Telegram calls a bot: remembered (memory first: the protocols of the
        contact may run before the base is written)."""
        tg_id = rec.sender_id
        if rec.sender_role != "bot" or tg_id is None or tg_id != rec.chat_id:
            return
        directory = self.rt().directory
        if tg_id in directory.bots:
            return
        directory.bots.add(tg_id)
        await self.svc.db.pool.execute(
            "INSERT INTO rm_users (tg_id, role, source, is_bot) VALUES ($1, 'user', 'contact', true) "
            "ON CONFLICT (tg_id) DO UPDATE SET is_bot = true, updated_at = now()", tg_id)
        log.info("RM: user %s is a bot", tg_id)

    # ---- events --------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if rec.origin == "system":
            return  # never react to the system's own messages
        if rec.chat_id > 0:
            await self._bot(rec)  # a bot is known before its contact protocol runs (D-AS-12)
            await self._contact(rec)  # RM first: the user is in the base before any other module acts
        name = event.msg_type.removeprefix("command.")
        if not event.msg_type.startswith("command.") or name not in self.commands:
            return
        rt = self.rt()
        if not can_run(rt, rec.sender_id, rec.chat_id, name):
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, name)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        args = [str(a) for a in event.fields.get("args", [])]
        author = rec.sender_id or 0
        if name == "grole":
            text = await self._group(args, author, rec.chat_id)
        elif name == "urole":
            text = await self._user(args, author)
        else:
            text = await self._rm(args, rec.chat_id, author)
        draft = ctx.reply(text, rule=f"command.{name}", kind="command_reply")
        if args and args[0].lower() == ADD and name in ("grole", "urole"):
            draft.priority = ADD_PRIORITY

    async def periodic(self) -> None:
        """The status active of the groups dop / ww: once a day at 01:00 MSK (D-RM-25)."""
        if self._active is None:
            self._active = active.ActiveCheck(lambda: self.svc.db.pool, self._send_active)
        await self._active.tick()

    async def _send_active(self, text: str) -> None:
        """A change of the status goes to `logs`; the message deletes itself in 3 minutes, priority 10."""
        logs = self.rt().config.service_chats.logs
        if logs is None or self.svc.outbox is None:
            self.svc.notify(text)
            return
        body, entities = as_card(f"RM: {text}").render()  # D-LOG-1
        draft = OutboundDraft(chat_id=logs, text=body, rule="rm.active", kind="notify", priority=active.PRIORITY,
                              entities=entities or None, delete_after_s=active.DELETE_AFTER_S,
                              dedup_key=f"rm:active:{uuid.uuid4()}")
        await self.svc.outbox(draft, self.name)

    async def _list(self, args: list[str]) -> str:
        """/rm list active; /rm list dop|ww active (D-RM-25)."""
        words = [a.lower() for a in args[1:]]
        if words == ["active"]:
            role = None
        elif len(words) == 2 and words[0] in active.ROLES and words[1] == "active":
            role = words[0]
        else:
            return "Использование: /rm list active — все активные группы; /rm list dop|ww active — только этой роли"
        rows = await active.listed(self.svc.db.pool, role)
        what = f"Активные группы {role}" if role else "Активные группы"
        if not rows:
            return f"{what}: нет."
        return clip(f"{what}: {len(rows)}\n" + "\n".join(active.line(r) for r in rows))

    async def _rm(self, args: list[str], chat_id: int, author: int) -> str:
        if args and args[0].lower() == "list":
            return await self._list(args)
        if [a.lower() for a in args] == ["id"]:
            return chat_id_text(chat_id)
        if args == ["?"]:
            if chat_id > 0:
                return "/rm ? работает в группе: показывает роль этой группы."
            return f"Группа {bare(chat_id)}: {self._group_text(bare(chat_id))}"
        if len(args) == 3 and args[0].lower() == "set":
            role = self.rt().directory.roles.get(args[2].lower())
            if role is None:
                return f"Не выполнено: роли {args[2]!r} нет. {self._roles_text()}"
            if role.scope == "user":
                return await self._user(args[1:], author)
            return await self._group(args[1:], author)
        return USAGE

    # ---- contacts: the first private message of a user who is not in the base ------------------
    async def _contact(self, rec: MessageRecord) -> None:
        """A user absent from rm_users wrote to a pool account in private: registered as `user` (D-RM-11, D-RM-30).

        Only the base: no history check, no Telegram call, no protocol (contact.first / contact.second were
        abolished, D-RM-30). Runs once: a user who is in the base is not written again.
        """
        tg_id = rec.sender_id
        if rec.origin != "external" or rec.event != "new" or tg_id is None or tg_id in SERVICE_USERS:
            return
        if tg_id != rec.chat_id or tg_id in self.rt().directory.users:
            return  # not the user's own message in their dialog, or a known user
        added = await store.add_contact(self.svc.db.pool, tg_id)
        if added:
            self.rt().directory.set_user(tg_id, USER)
            log.info("RM: new user %s (via account %s)", tg_id, rec.account_id)
        else:
            # Written meanwhile (another account, the importer): take the role from the base.
            found = await store.user(self.svc.db.pool, tg_id)
            if found is not None:
                self.rt().directory.set_user(tg_id, str(found["role"]))

    # ---- users ---------------------------------------------------------------------------------
    async def _add_role(self, scope: str, args: list[str], author: int) -> str:
        """/urole add <code>; /grole add <code> [policy]: a new role from the bot (D-RM-24)."""
        directory = self.rt().directory
        if not args or len(args) > (2 if scope == "group" else 1):
            return USAGE
        code = args[0].lower()
        policy = args[1].lower() if len(args) == 2 else None
        policy = POLICY_ALIASES.get(policy or "", policy)
        if policy is not None and policy not in POLICIES:
            return f"Не выполнено: политика {args[1]!r} неизвестна. Политики: {', '.join(POLICIES)}."
        if not CODE_RE.match(code) or code.lstrip("-") == SCAMER:
            return ("Не выполнено: код роли — латиница в нижнем регистре, цифры и _, начинается с буквы, "
                    f"2–32 символа; не {args[0]!r}.")
        pool = self.svc.db.pool
        exists = directory.roles.get(code)
        if exists is not None:
            if scope == "group" and exists.scope == "group" and policy is not None:
                if exists.policy == policy:
                    return f"Роль группы {code}: политика {policy} уже установлена."
                await store.set_role_policy(pool, code, policy)
                directory.roles[code] = RoleDef(code, "group", exists.title, cast(Policy, policy))
                directory._changed()
                self.svc.notify(as_card(
                    f"{PREFIX}: роль группы {code}: политика {exists.policy} → {policy}; автор {author}",
                                        logcard.SUCCESS))
                return f"Роль группы {code}: политика {policy} (было: {exists.policy})."
            where = "группы" if exists.scope == "group" else "пользователя"
            return f"Не выполнено: роль {code} уже есть ({where})."
        title = role_title(code)
        wanted = cast(Policy, policy or "full") if scope == "group" else None
        if not await store.add_role(pool, code, scope, title, wanted):
            return f"Не выполнено: роль {code} уже есть."
        directory.roles[code] = RoleDef(code, scope, title, wanted)
        if scope == "user":  # a new role of users has the rights of `user` (D-RM-24)
            directory.permissions[code] = set(directory.permissions.get(USER, set()))
        directory._changed()
        kind = "группы" if scope == "group" else "пользователя"
        extra = f", политика {wanted}" if wanted else ""
        self.svc.notify(as_card(
            f"{PREFIX}: новая роль {kind} {code} ({title}{extra}); автор {author}", logcard.SUCCESS))
        return f"Роль {kind} {code} добавлена: {title}{extra}."

    async def _user(self, args: list[str], author: int) -> str:
        if args and args[0].lower() == ADD:
            return await self._add_role("user", args[1:], author)
        if len(args) == 3 and args[1].lower() == MANAGER and args[2].lower() == CONTENT:
            return await self._content(args[0], True, author, manager=True)
        if len(args) >= 3 and args[1].lower() == MANAGER:
            return await self._named_manager(args[0], " ".join(args[2:]), author)
        if not args or len(args) > 2:
            return USAGE
        try:
            tg_id = int(args[0])
        except ValueError:
            return f"Не выполнено: TGID — число, а не {args[0]!r}."
        directory = self.rt().directory
        found = await store.user(self.svc.db.pool, tg_id)
        if found is None:
            return f"Не выполнено: пользователя {tg_id} нет в базе пользователей."
        if len(args) == 1:
            mark = ", метка scamer" if found["scamer"] else ""
            code, content = await self.svc.db.pool.fetchrow(
                "SELECT manager_code, content FROM rm_users WHERE tg_id = $1", tg_id)
            mark += ", доступ content" if content else ""
            named = f" ({await self._manager_title(code)})" if code and found["role"] == MANAGER else ""
            return f"Пользователь {tg_id}: роль {found['role']}{named}{mark}"
        role = args[1].lower()
        if role.lstrip("-") == SCAMER:
            return await self._scamer(tg_id, not role.startswith("-"), author)
        if role.lstrip("-") == CONTENT:
            return await self._content(args[0], not role.startswith("-"), author)
        if role.lstrip("-") == BOT:
            return await self._bot_mark(tg_id, not role.startswith("-"), author)
        if role not in directory.roles_of("user"):
            return f"Не выполнено: роли пользователя {args[1]!r} нет. Роли: {', '.join(directory.roles_of('user'))}."
        if found["role"] == role:
            return f"Пользователь {tg_id}: роль {role} уже установлена."
        before = await store.set_user_role(self.svc.db.pool, tg_id, role, author)
        directory.set_user(tg_id, role)
        await self.svc.db.pool.execute("UPDATE rm_users SET manager_code = NULL WHERE tg_id = $1", tg_id)
        # The user is not told (feedback rule): only the logs and the author of the command.
        self.svc.notify(logcard.card("RM", "Роль пользователя изменена", logcard.SUCCESS)
                        .row("кто", logcard.User(tg_id)).row("роль", f"{before} → {role}")
                        .row("автор", logcard.User(author or 0)))
        return f"Пользователь {tg_id}: роль {role} (было: {before})."

    async def _named_manager(self, tg_arg: str, name: str, author: int) -> str:
        """`/urole <TGID> manager <имя>` (D-RM-32): the role manager and the code of the manager - the signature of
        his presses («В работе — Данил»); the presses are not limited by it."""
        try:
            tg_id = int(tg_arg)
        except ValueError:
            return f"Не выполнено: TGID — число, а не {tg_arg!r}."
        pool = self.svc.db.pool
        found = await store.user(pool, tg_id)
        if found is None:
            return f"Не выполнено: пользователя {tg_id} нет в базе пользователей."
        code, error = await self._manager_code(name)
        if code is None:
            return error
        old = await pool.fetchval("SELECT manager_code FROM rm_users WHERE tg_id = $1", tg_id)
        title = await self._manager_title(code)
        if found["role"] == MANAGER and old == code:
            return f"Пользователь {tg_id}: роль manager ({title}) уже установлена."
        before = found["role"]
        if before != MANAGER:
            before = await store.set_user_role(pool, tg_id, MANAGER, author)
            self.rt().directory.set_user(tg_id, MANAGER)
        await pool.execute("UPDATE rm_users SET manager_code = $2, updated_at = now() WHERE tg_id = $1", tg_id, code)
        before_text = f"{before} ({old})" if before == MANAGER and old else str(before)
        self.svc.notify(logcard.card("RM", "Роль пользователя изменена", logcard.SUCCESS)
                        .row("кто", logcard.User(tg_id)).row("роль", f"{before_text} → manager ({title})")
                        .row("автор", logcard.User(author or 0)))
        return f"Пользователь {tg_id}: роль manager ({title}) (было: {before_text})."

    async def _content(self, tg_arg: str, on: bool, author: int, *, manager: bool = False) -> str:
        """The mark content (D-BOT-10): `/urole <TGID> manager content` - the role manager (if lower) and the mark;
        `/urole <TGID> content | -content` - the mark alone."""
        try:
            tg_id = int(tg_arg)
        except ValueError:
            return f"Не выполнено: TGID — число, а не {tg_arg!r}."
        pool = self.svc.db.pool
        found = await store.user(pool, tg_id)
        if found is None:
            return f"Не выполнено: пользователя {tg_id} нет в базе пользователей."
        before = found["role"]
        changed_role = manager and before not in (MANAGER, "admin", "dev")
        had = bool(await pool.fetchval("SELECT content FROM rm_users WHERE tg_id = $1", tg_id))
        if had == on and not changed_role:
            return f"Пользователь {tg_id}: доступ content {'уже есть' if on else 'не стоит'}."
        if changed_role:
            await store.set_user_role(pool, tg_id, MANAGER, author)
            self.rt().directory.set_user(tg_id, MANAGER)
        await pool.execute("UPDATE rm_users SET content = $2, updated_at = now(), updated_by = $3 WHERE tg_id = $1",
                           tg_id, on, author)
        role = f"{before} → {MANAGER}" if changed_role else str(before)
        what = "выдан" if on else "снят"
        self.svc.notify(logcard.card("RM", f"Доступ content {what}", logcard.SUCCESS)
                        .row("кто", logcard.User(tg_id)).row("роль", role).row("автор", logcard.User(author or 0)))
        return f"Пользователь {tg_id}: роль {MANAGER if changed_role else before}, доступ content {what}."

    async def _bot_mark(self, tg_id: int, on: bool, author: int) -> str:
        """The mark of a bot (D-AS-16): his private messages make no appeals, Autosup does not write to him."""
        before = await self.svc.db.pool.fetchval("SELECT is_bot FROM rm_users WHERE tg_id = $1", tg_id)
        if bool(before) == on:
            return f"Пользователь {tg_id}: метка бота {'уже стоит' if on else 'не стоит'}."
        await self.svc.db.pool.execute("UPDATE rm_users SET is_bot = $2, updated_at = now() WHERE tg_id = $1",
                                       tg_id, on)
        bots = self.rt().directory.bots
        if on:
            bots.add(tg_id)
        else:
            bots.discard(tg_id)
        what = "поставлена" if on else "снята"
        self.svc.notify(as_card(f"{PREFIX}: метка бота {what}: {tg_id}; автор {author}", logcard.SUCCESS))
        return f"Пользователь {tg_id}: метка бота {what}."

    async def _scamer(self, tg_id: int, on: bool, author: int) -> str:
        """The mark scamer (D-RM-21): on - this user; off - every user of his player."""
        changed = await store.set_scamer(self.svc.db.pool, tg_id, on, author)
        if not changed:
            return f"Пользователь {tg_id}: метка scamer {'уже стоит' if on else 'не стоит'}."
        what = "поставлена" if on else "снята"
        users = ", ".join(str(t) for t in changed)
        self.svc.notify(as_card(f"{PREFIX}: метка scamer {what}: {users}; автор {author}", logcard.SUCCESS))
        return f"Метка scamer {what}: {users}."

    # ---- groups --------------------------------------------------------------------------------
    async def _group(self, args: list[str], author: int, chat_id: int | None = None) -> str:
        if args and args[0].lower() == ADD:
            return await self._add_role("group", args[1:], author)
        # No group ID: the group the command is written in (D-RM-28). `/grole` - show; `/grole <role>` - set.
        if chat_id is not None and chat_id < 0 and len(args) >= 2 and args[0].lower() == SUP:
            args = [str(bare(chat_id)), *args]
        if len(args) >= 3 and args[1].lower() == SUP:
            return await self._sup_kassa(args[0], " ".join(args[2:]), author)
        # The task group of a manager (D-RM-31): «manager» is typed for the group role mgr.
        if chat_id is not None and chat_id < 0 and args and args[0].lower() in (MANAGER, MGR):
            args = [str(bare(chat_id)), *args]
        if len(args) >= 2 and args[1].lower() in (MANAGER, MGR):
            return await self._manager_group(args[0], " ".join(args[2:]).strip(), author)
        args = [MGR if a.lower() == MANAGER else "-" + MGR if a.lower() == "-" + MANAGER else a for a in args]
        if chat_id is not None and chat_id < 0:
            if not args:
                args = [str(bare(chat_id))]
            elif len(args) == 1 and args[0].lower() in self.rt().directory.roles_of("group"):
                args = [str(bare(chat_id)), args[0]]
        if not args or len(args) > 2:
            return USAGE
        try:
            group = resolve(args[0], await self._known())
        except RMIdError as exc:
            return f"Не выполнено: {exc}"
        if len(args) == 1:
            return f"Группа {group}: {self._group_text(group)}"
        directory = self.rt().directory
        wanted = args[1].lower()
        removing = wanted.startswith("-")
        role = wanted[1:] if removing else wanted
        if role not in directory.roles_of("group"):
            return f"Не выполнено: роли группы {role!r} нет. Роли: {', '.join(directory.roles_of('group'))}."
        current = directory.group_role(group)
        if removing:
            if current != role:
                return f"Не выполнено: у группы {group} {self._group_text(group)}, а не {role}."
            role = "other"
        if current == role and not (role == SUP and group in self._kassas):
            return f"Группа {group}: роль {role} уже установлена."
        before_text = self._group_text(group)
        await store.set_group_role(self.svc.db.pool, group, role, author)
        await self.svc.db.pool.execute("UPDATE rm_groups SET manager_name = NULL WHERE group_tg_id = $1", group)
        await self.svc.db.pool.execute("DELETE FROM rm_sup_kassas WHERE group_tg_id = $1", group)
        self._kassas.pop(group, None)
        self._managers.pop(group, None)
        directory.set_group(group, role)
        # The group itself is not told (feedback rule): only the logs and the author of the command.
        self.svc.notify(logcard.card("RM", "Роль группы изменена", logcard.SUCCESS)
                        .row("группа", logcard.Code(group)).row("роль", f"{before_text} → {role}")
                        .row("автор", logcard.User(author or 0)))
        return f"Группа {group}: роль {role} (было: {before_text})."

    def _group_text(self, group: int) -> str:
        role = self.rt().directory.group_role(group)
        if role == SUP and group in self._kassas:
            return f"роль sup ({kassas_text(self._kassas[group])})"
        if role == MGR:
            name = self._managers.get(group)
            return f"роль manager ({name})" if name else "роль manager (общая)"
        return f"роль {role}" if role is not None else "роль other (по умолчанию)"

    async def _find_kassas(self, names: str) -> list[str]:
        """The kassas of `sup mongi monetra blade`: a name may have spaces, so the longest run of words that is a kassa
        is taken first; a comma always ends a name. ValueError - a name that is not a kassa."""
        found: list[str] = []
        for part in names.split(","):
            words = part.split()
            while words:
                for n in range(len(words), 0, -1):
                    try:
                        kassa, _ = await orders_contract.find_kassa(self.svc.db.pool, " ".join(words[:n]))
                    except ValueError:
                        if n == 1:
                            raise
                        continue
                    if kassa not in found:
                        found.append(kassa)
                    words = words[n:]
                    break
        if not found:
            raise ValueError("Имя кассы пустое.")
        return found

    async def _sup_kassa(self, group_arg: str, names: str, author: int) -> str:
        """`/grole <ID> sup <КАССА> [<КАССА> …]`: the group sup of the kassas (D-RM-29, D-RM-34) - the role sup and the
        list of its kassas; the command gives the whole list, the former one is replaced."""
        pool = self.svc.db.pool
        try:
            group = resolve(group_arg, await self._known())
        except RMIdError as exc:
            return f"Не выполнено: {exc}"
        try:
            kassas = await self._find_kassas(names)
        except ValueError as exc:
            return f"Не выполнено: {exc}"
        taken = await pool.fetch("SELECT kassa, group_tg_id FROM rm_sup_kassas WHERE lower(kassa) = ANY($1::text[]) "
                                 "AND group_tg_id <> $2 ORDER BY pos", [k.lower() for k in kassas], group)
        if taken:
            return "Не выполнено: " + "; ".join(
                f"у кассы {r['kassa']} уже есть sup — группа {r['group_tg_id']}" for r in taken) + "."
        after = kassas_text(kassas)
        if self._kassas.get(group) == kassas:
            return f"Группа {group}: роль sup, {after} уже установлены."
        before_text = self._group_text(group)
        if self.rt().directory.group_role(group) != SUP:
            await store.set_group_role(pool, group, SUP, author)
            self.rt().directory.set_group(group, SUP)
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM rm_sup_kassas WHERE group_tg_id = $1", group)
            await conn.executemany("INSERT INTO rm_sup_kassas (group_tg_id, kassa, pos) VALUES ($1, $2, $3)",
                                   [(group, k, n) for n, k in enumerate(kassas, 1)])
        self._kassas[group] = kassas
        self.svc.notify(logcard.card("RM", "Роль группы изменена", logcard.SUCCESS)
                        .row("группа", logcard.Code(group)).row("роль", f"{before_text} → sup ({after})")
                        .row("автор", logcard.User(author or 0)))
        return f"Группа {group}: роль sup, {after} (было: {before_text})."

    async def _manager_group(self, group_arg: str, name: str, author: int) -> str:
        """`/grole <ID> manager [Имя]` (D-RM-31): the group role mgr and the mark of the manager (none - the common
        task group). One group a manager."""
        pool = self.svc.db.pool
        try:
            group = resolve(group_arg, await self._known())
        except RMIdError as exc:
            return f"Не выполнено: {exc}"
        if name:
            code, error = await self._manager_code(name)
            if code is None:
                return error
            name = code
            other = await pool.fetchval("SELECT group_tg_id FROM rm_groups WHERE lower(manager_name) = lower($1) "
                                        "AND group_tg_id <> $2", name, group)
            if other is not None:
                return f"Не выполнено: у менеджера {name} уже есть группа {other}."
        if self.rt().directory.group_role(group) == MGR and (self._managers.get(group) or "") == name:
            return f"Группа {group}: {self._group_text(group)} уже установлена."
        before_text = self._group_text(group)
        if self.rt().directory.group_role(group) != MGR:
            await store.set_group_role(pool, group, MGR, author)
            self.rt().directory.set_group(group, MGR)
        await pool.execute("UPDATE rm_groups SET manager_name = $2 WHERE group_tg_id = $1", group, name or None)
        await pool.execute("DELETE FROM rm_sup_kassas WHERE group_tg_id = $1", group)
        self._kassas.pop(group, None)
        if name:
            self._managers[group] = name
        else:
            self._managers.pop(group, None)
        after = self._group_text(group)
        self.svc.notify(logcard.card("RM", "Роль группы изменена", logcard.SUCCESS)
                        .row("группа", logcard.Code(group)).row("роль", f"{before_text} → {after}")
                        .row("автор", logcard.User(author or 0)))
        return f"Группа {group}: {after} (было: {before_text})."

    def _roles_text(self) -> str:
        directory = self.rt().directory
        groups = [MANAGER if r == MGR else r for r in directory.roles_of("group")]
        return (f"Роли пользователей: {', '.join(directory.roles_of('user'))}; "
                f"роли групп: {', '.join(groups)}.")

    async def _known(self) -> set[int]:
        """Bare ids of the groups the system knows: where pool accounts are, with a role, in `sources`."""
        rt = self.rt()
        known = {bare(c) for c in await store.member_groups(self.svc.db.pool)}
        known |= set(rt.directory.groups)
        known |= {bare(c) for c in rt.sources if c < 0}
        return known
