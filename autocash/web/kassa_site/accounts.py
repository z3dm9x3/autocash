"""kassa_site: the tab Accounts - the accounts of the pool and their parameters (README.md, D-AW-3, D-POOL-SW-1).

  * the accounts: the core tables `accounts`, `tg_users` and the view of Role Manager `rm_v_users` (read only, like the
    rest of the site);
  * the parameters the site writes - two files under the data folder, never the database:
    - Autosup Away (the common template, the mode of the account common / own, its switch): the file of AW
      (`AW_templates`, `<data>/away_templates.json`); no file yet - `modules.away.config` of config/autocash.yaml;
    - Autosup, Outbox (the right to write), the working hours: `<data>/account_switches.json` (core/pool/switches.py);
      not set - Autosup from `modules.autosup_1_0.config.accounts`, Outbox on, the hours from account.yaml;
  * the role of an account: the site reads the database only, so a role picked waits in `<data>/site_roles.json`
    (RM_site, D-RM-33) - Autocash «не синхронизирован» until it is restarted (`<data>/rac.request`, the module web_site
    takes it like /rac); Role Manager applies the file at its start.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from autocash.core.pool import hours, switches
from autocash.modules.autosup_1_0.AW import AW_templates
from autocash.modules.role_manager import RM_contract as rm
from autocash.modules.web_site.WEB_module import RESTART_REQUEST

log = logging.getLogger("kassa_site")
# The names on the site (customer, 2026-12-21); others - the name of the folder, a bot - @<its name>.
TITLES = {8201927395: "Дмитрий Rucash", 8052249908: "Alex"}
DAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
ACCOUNTS_SQL = (
    "SELECT a.account_id, a.name, a.kind, a.state, a.added_at, u.role, u.manager_code, coalesce(u.content, false) "
    "AS content, coalesce(u.username, t.username) AS username "
    "FROM accounts a LEFT JOIN rm_v_users u ON u.tg_id = a.account_id LEFT JOIN tg_users t ON t.user_id = a.account_id "
    "WHERE a.state <> 'removed' ORDER BY a.added_at, a.account_id")
ROLES_SQL = "SELECT code, title FROM rm_v_roles WHERE scope = 'user' ORDER BY sort, code"
MANAGERS_SQL = "SELECT code, name FROM rm_v_managers ORDER BY code"
MSK = ZoneInfo("Europe/Moscow")


def title(account_id: int, name: str, kind: str) -> str:
    if account_id in TITLES:
        return TITLES[account_id]
    tail = re.sub(r"^(acc|bot)_\d+\s*", "", name).strip() or str(account_id)
    return "@" + tail.lower() if kind == "bot" else tail


def bot_name(name: str) -> str:
    return re.sub(r"^(acc|bot)_\d+\s*", "", name).strip().lower()


class ChangeError(ValueError):
    """A wrong change from the site (shown to the user)."""


def hours_text(schedule: hours.Schedule) -> str:
    days = [DAYS[d] for d in sorted(schedule.days)]
    span = f"{schedule.start:%H:%M}–{schedule.end:%H:%M}"
    return f"{span}, {'ежедневно' if len(days) == 7 else ', '.join(days)} (МСК)"


class AccountsData:
    def __init__(self, pool: Any, data_dir: Path, root: Path) -> None:
        self.pool = pool
        self.path = data_dir / AW_templates.FILE  # the templates of away
        self.switches_path = data_dir / switches.FILE  # Autosup, Outbox, the hours
        self.roles_path = data_dir / rm.SITE_ROLES_FILE  # the roles waiting for a restart
        self.restart_path = data_dir / RESTART_REQUEST
        self.root = root  # the project: config/autocash.yaml, accounts/
        self.lock = asyncio.Lock()

    def _config(self) -> dict[str, Any]:
        try:
            data = yaml.safe_load((self.root / "config" / "autocash.yaml").read_text("utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return {}
        return data if isinstance(data, dict) else {}

    def _module(self, name: str) -> dict[str, Any]:
        mod = (self._config().get("modules") or {}).get(name) or {}
        return (mod.get("config") or {}) if isinstance(mod, dict) else {}

    def templates(self) -> AW_templates.Templates:
        found = AW_templates.load(self.path)
        if found is not None:
            return found
        away = self._module("away")
        return AW_templates.seed(str(away.get("away_text") or "Здравствуйте! Сейчас нерабочее время."),
                                 [int(a) for a in away.get("skip_accounts") or []])

    def _accounts_dir(self) -> Path:
        own = str((self._config().get("pool") or {}).get("accounts_dir") or "accounts")
        path = Path(own)
        return path if path.is_absolute() else self.root / path

    def _hours(self, account_id: int) -> dict[str, Any]:
        try:
            schedule, file = hours.load(self._accounts_dir(), account_id, self.switches_path)
        except hours.ScheduleError as exc:
            return {"text": f"account.yaml не читается: {exc}", "source": "broken", "start": "11:00", "end": "23:00",
                    "days": list(range(7))}
        source = "site" if file == self.switches_path else "file" if file else "default"
        end = "24:00" if schedule.end == datetime.max.time() else f"{schedule.end:%H:%M}"
        return {"text": hours_text(schedule), "source": source, "start": f"{schedule.start:%H:%M}", "end": end,
                "days": sorted(schedule.days)}

    def _read(self) -> tuple[AW_templates.Templates, dict[int, switches.Row], list[int]]:
        return (self.templates(), switches.load(self.switches_path),
                [int(a) for a in self._module("autosup_1_0").get("accounts") or []])

    def pending(self) -> dict[int, dict[str, Any]]:
        try:
            return rm.load_site_roles(self.roles_path)
        except rm.PendingError as exc:
            log.warning("site roles: %s", exc)
            return {}

    def sync(self) -> dict[str, Any]:
        """«Синхронизировано»: nothing waits for a restart of Autocash; «перезапуск»: the request is not taken yet."""
        pending = self.pending()
        return {"synced": not pending, "pending": len(pending), "restarting": self.restart_path.exists()}

    def restart(self, who: str) -> None:
        self.restart_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.restart_path.with_name(self.restart_path.name + ".tmp")
        tmp.write_text(who, "utf-8")
        os.replace(tmp, self.restart_path)
        log.info("accounts: restart of Autocash asked (%s)", who)

    async def roles(self) -> list[dict[str, Any]]:
        """The roles of users, manager with its second level: content, basic, the named managers."""
        managers = [{"code": str(r["code"]), "title": str(r["name"] or r["code"])}
                    for r in await self.pool.fetch(MANAGERS_SQL)]
        out = []
        for r in await self.pool.fetch(ROLES_SQL):
            code = str(r["code"])
            subs = None
            if code == "manager":
                subs = [{"code": rm.CONTENT, "title": "content"}, {"code": rm.BASIC, "title": "basic"},
                        *({"code": m["code"], "title": m["code"], "hint": m["title"]} for m in managers)]
            out.append({"code": code, "title": str(r["title"] or code), "subs": subs})
        return out

    async def view(self) -> dict[str, Any]:
        rows = await self.pool.fetch(ACCOUNTS_SQL)
        templates, sw, as_on = await asyncio.to_thread(self._read)
        pending = await asyncio.to_thread(self.pending)
        accounts = []
        for r in rows:
            account_id, kind = int(r["account_id"]), str(r["kind"])
            own = sw.get(account_id, {})
            added = r.get("added_at")
            username = r.get("username") or (bot_name(str(r["name"])) if kind == "bot" else None)
            accounts.append({
                "id": str(account_id), "title": title(account_id, str(r["name"]), kind), "kind": kind,
                "state": str(r["state"]), "username": username, "role": r.get("role"),
                "role_sub": rm.level(r.get("role"), r.get("manager_code"), bool(r.get("content"))),
                "role_pending": pending.get(account_id),
                "added": added.astimezone(MSK).strftime("%d.%m.%Y %H:%M") if added is not None else None,
                "hours": await asyncio.to_thread(self._hours, account_id),
                "away": {"mode": templates.mode(account_id), "on": templates.on(account_id),
                         "text": templates.own(account_id)},
                "autosup": bool(own.get("autosup", account_id in as_on)),
                "outbox": bool(own.get("outbox", True))})
        return {"common": templates.common, "accounts": accounts, "max": AW_templates.MAX_TEXT,
                "days": DAYS, "roles": await self.roles(), "sync": await asyncio.to_thread(self.sync)}

    async def change(self, body: dict[str, Any]) -> None:
        """One change: {"common": text} or {"account": TGID, and one of "away": {mode?, on?, text?}, "autosup": bool,
        "outbox": bool, "hours": {"start", "end", "days": [0..6]} | null}. ChangeError: a wrong value."""
        async with self.lock:
            if "role" in body:
                what = await self._role(body)
                log.info("accounts: %s", what)
                return
            try:
                what = await asyncio.to_thread(self._change, body)
            except (AW_templates.TemplateError, switches.SwitchError, hours.ScheduleError) as exc:
                raise ChangeError(str(exc)) from None
        log.info("accounts: %s", what)

    async def _role(self, body: dict[str, Any]) -> str:
        """{"account", "role": {"role", "sub"}}: the role waits in site_roles.json for a restart; the role the account
        has already - the wait is taken off."""
        try:
            account_id = int(body.get("account"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ChangeError("нужен аккаунт") from None
        want = body["role"]
        if not isinstance(want, dict) or not isinstance(want.get("role"), str):
            raise ChangeError("role: role, sub")
        roles = {r["code"]: r for r in await self.roles()}
        role, sub = want["role"].lower(), want.get("sub")
        if role not in roles:
            raise ChangeError(f"Роли {role!r} нет")
        subs = roles[role]["subs"]
        if subs is None:
            sub = None
        elif sub not in {s["code"] for s in subs}:
            raise ChangeError("Выберите подуровень роли")
        row = next((r for r in await self.pool.fetch(ACCOUNTS_SQL) if int(r["account_id"]) == account_id), None)
        if row is None:
            raise ChangeError("Аккаунта нет")
        if str(row["kind"]) == "bot":
            raise ChangeError("Роль бота не меняется")
        now = (row.get("role"), rm.level(row.get("role"), row.get("manager_code"), bool(row.get("content"))))

        def write() -> None:
            pending = self.pending()
            if (role, sub) == now:
                pending.pop(account_id, None)
            else:
                pending[account_id] = {"role": role, "sub": sub}
            try:
                rm.save_site_roles(self.roles_path, pending)
            except rm.PendingError as exc:
                raise ChangeError(str(exc)) from None

        await asyncio.to_thread(write)
        return f"role {account_id}: {role}" + (f" ({sub})" if sub else "") + " — ждёт перезапуска"

    def _change(self, body: dict[str, Any]) -> str:
        if "common" in body:
            data = self.templates().to_json()
            data["common"] = body["common"]
            AW_templates.save(self.path, AW_templates.parse(data))
            return "away: общий шаблон"
        try:
            account_id = int(body.get("account"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ChangeError("нужен аккаунт") from None
        if "away" in body:
            change = body["away"]
            if not isinstance(change, dict) or not set(change) <= {"mode", "on", "text"}:
                raise ChangeError("away: mode, on, text")
            data = self.templates().to_json()
            row = data["accounts"].get(str(account_id)) or {"mode": "common", "on": True, "text": ""}
            row.update(change)
            data["accounts"][str(account_id)] = row
            AW_templates.save(self.path, AW_templates.parse(data))
            return f"away {account_id}: {', '.join(f'{k}={v}' for k, v in change.items() if k != 'text')}"
        sw = switches.load(self.switches_path)
        row = sw.setdefault(account_id, {})
        for key in switches.KEYS:
            if key in body:
                if not isinstance(body[key], bool):
                    raise ChangeError(f"{key}: true / false")
                row[key] = body[key]
                switches.save(self.switches_path, switches.parse({str(k): v for k, v in sw.items()}))
                return f"{key} {account_id}: {body[key]}"
        if "hours" in body:
            value = body["hours"]
            if value is None:
                row.pop(switches.HOURS, None)  # back to account.yaml
            else:
                if not isinstance(value, dict) or not isinstance(value.get("days"), list):
                    raise ChangeError("hours: start, end, days")
                try:
                    days = [DAYS[int(d)] for d in value["days"]]
                except (TypeError, ValueError, IndexError):
                    raise ChangeError("hours: дни 0–6") from None
                if not days:
                    raise ChangeError("Выберите хотя бы один день")
                row[switches.HOURS] = {"work_hours": f"{value.get('start')}-{value.get('end')}", "work_days": days}
            switches.save(self.switches_path, switches.parse({str(k): v for k, v in sw.items()}))
            return f"hours {account_id}: {row.get(switches.HOURS) or 'account.yaml'}"
        raise ChangeError("нечего менять")
