"""AW: the templates of the away reply - one common and one of every account (D-AW-3, customer 2026-12-21).

The file `<data>/away_templates.json` is the only place of the texts; the site of the kassas (tab Accounts) edits it,
the module away reads it on every reply (again only when the file changed). The file:

    {"common": "<text>", "accounts": {"<TGID>": {"mode": "common" | "own", "on": true | false, "text": "<text>"}}}

  * mode common - the account answers with the common template (an account not in the file too);
    own - with its own text (an empty own text falls back to the common one);
  * on - the switch: false - the account sends no away reply (its mode and text are kept);
  * the mode "off" of before (2026-12-21 morning) reads as common with on false.

No file yet: it is made from the config of the module (`away_text` -> common, `skip_accounts` -> off).
Written atomically (a temp file, then replace), so a reader never sees half a file.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FILE = "away_templates.json"
MODES = ("common", "own")
MAX_TEXT = 4000  # a Telegram message is at most 4096 characters


class TemplateError(ValueError):
    pass


@dataclass
class Templates:
    common: str
    accounts: dict[int, dict[str, Any]] = field(default_factory=dict)

    def mode(self, account_id: int) -> str:
        return str(self.accounts.get(account_id, {}).get("mode", "common"))

    def on(self, account_id: int) -> bool:
        return bool(self.accounts.get(account_id, {}).get("on", True))

    def own(self, account_id: int) -> str:
        return str(self.accounts.get(account_id, {}).get("text", ""))

    def text_for(self, account_id: int) -> str | None:
        """The away text of the account; None - the account sends none."""
        if not self.on(account_id):
            return None
        own = self.own(account_id).strip()
        return own if self.mode(account_id) == "own" and own else self.common

    def to_json(self) -> dict[str, Any]:
        return {"common": self.common,
                "accounts": {str(k): dict(v) for k, v in sorted(self.accounts.items())}}


def check_text(text: object, what: str) -> str:
    if not isinstance(text, str):
        raise TemplateError(f"{what}: нужен текст")
    text = text.replace("\r\n", "\n").strip()
    if len(text) > MAX_TEXT:
        raise TemplateError(f"{what}: не длиннее {MAX_TEXT} символов")
    return text


def parse(data: object) -> Templates:
    if not isinstance(data, dict):
        raise TemplateError("шаблоны: нужен объект")
    common = check_text(data.get("common", ""), "общий шаблон")
    if not common:
        raise TemplateError("общий шаблон пуст")
    accounts: dict[int, dict[str, Any]] = {}
    raw = data.get("accounts") or {}
    if not isinstance(raw, dict):
        raise TemplateError("accounts: нужен объект")
    for key, value in raw.items():
        try:
            account_id = int(key)
        except (TypeError, ValueError):
            raise TemplateError(f"аккаунт {key!r}: нужен TGID") from None
        if not isinstance(value, dict):
            raise TemplateError(f"аккаунт {account_id}: нужен объект")
        mode, on = value.get("mode", "common"), value.get("on", True)
        if mode == "off":  # the format of before: off was a mode
            mode, on = "common", False
        if mode not in MODES or not isinstance(on, bool):
            raise TemplateError(f"аккаунт {account_id}: mode — {', '.join(MODES)}, on — true / false")
        accounts[account_id] = {"mode": mode, "on": on,
                                "text": check_text(value.get("text", ""), f"шаблон {account_id}")}
    return Templates(common, accounts)


def seed(away_text: str, skip_accounts: list[int]) -> Templates:
    return Templates(away_text.strip(), {a: {"mode": "common", "on": False, "text": ""} for a in skip_accounts})


def save(path: Path, templates: Templates) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(templates.to_json(), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load(path: Path) -> Templates | None:
    """The templates of the file; None - no file. TemplateError: a broken file."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TemplateError(f"{path.name}: не JSON ({exc})") from None
    return parse(data)


class Reader:
    """The file read again only when it changed (its mtime and size)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._stamp: tuple[int, int] | None = None
        self._value: Templates | None = None

    def get(self) -> Templates | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            self._stamp, self._value = None, None
            return None
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp != self._stamp:
            self._value = load(self.path)
            self._stamp = stamp
        return self._value
