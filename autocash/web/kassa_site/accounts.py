"""kassa_site: the tab Accounts - the accounts of the pool and their parameters (README.md, D-AW-3, D-POOL-SW-1).

  * the accounts: the core tables `accounts`, `tg_users` and the view of Role Manager `rm_v_users` (read only, like the
    rest of the site);
  * the parameters the site writes - two files under the data folder, never the database:
    - Autosup Away (the common template, the mode of the account common / own, its switch): the file of AW
      (`AW_templates`, `<data>/away_templates.json`); no file yet - `modules.away.config` of config/autocash.yaml;
    - Autosup, Outbox (the right to write), the working hours: `<data>/account_switches.json` (core/pool/switches.py);
      not set - Autosup from `modules.autosup_1_0.config.accounts`, Outbox on, the hours from account.yaml.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from autocash.core.pool import hours, switches
from autocash.modules.autosup_1_0.AW import AW_templates

log = logging.getLogger("kassa_site")
# The names on the site (customer, 2026-12-21); others - the name of the folder, a bot - @<its name>.
TITLES = {8201927395: "Дмитрий Rucash", 8052249908: "Alex"}
DAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
ACCOUNTS_SQL = (
    "SELECT a.account_id, a.name, a.kind, a.state, a.added_at, u.role, coalesce(u.username, t.username) AS username "
    "FROM accounts a LEFT JOIN rm_v_users u ON u.tg_id = a.account_id LEFT JOIN tg_users t ON t.user_id = a.account_id "
    "WHERE a.state <> 'removed' ORDER BY a.added_at, a.account_id")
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

    async def view(self) -> dict[str, Any]:
        rows = await self.pool.fetch(ACCOUNTS_SQL)
        templates, sw, as_on = await asyncio.to_thread(self._read)
        accounts = []
        for r in rows:
            account_id, kind = int(r["account_id"]), str(r["kind"])
            own = sw.get(account_id, {})
            added = r.get("added_at")
            username = r.get("username") or (bot_name(str(r["name"])) if kind == "bot" else None)
            accounts.append({
                "id": str(account_id), "title": title(account_id, str(r["name"]), kind), "kind": kind,
                "state": str(r["state"]), "username": username, "role": r.get("role"),
                "added": added.astimezone(MSK).strftime("%d.%m.%Y %H:%M") if added is not None else None,
                "hours": await asyncio.to_thread(self._hours, account_id),
                "away": {"mode": templates.mode(account_id), "on": templates.on(account_id),
                         "text": templates.own(account_id)},
                "autosup": bool(own.get("autosup", account_id in as_on)),
                "outbox": bool(own.get("outbox", True))})
        return {"common": templates.common, "accounts": accounts, "max": AW_templates.MAX_TEXT,
                "days": DAYS}

    async def change(self, body: dict[str, Any]) -> None:
        """One change: {"common": text} or {"account": TGID, and one of "away": {mode?, on?, text?}, "autosup": bool,
        "outbox": bool, "hours": {"start", "end", "days": [0..6]} | null}. ChangeError: a wrong value."""
        async with self.lock:
            try:
                what = await asyncio.to_thread(self._change, body)
            except (AW_templates.TemplateError, switches.SwitchError, hours.ScheduleError) as exc:
                raise ChangeError(str(exc)) from None
        log.info("accounts: %s", what)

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
