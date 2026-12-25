"""kassa_site: the tabs of Dmitry (WEB 3.2: tickets, templates, kassas, database, Afterburner; D-WEB-5).

His program runs in the browser as it was, in a frame of the site (`/l0/`): static/l0/ is his page split into files -
`markup.html`, `l0.css`, `l0.js`, `kassas.json` (his own base of kassas: not the kassas of orders), `cards.json`.
`l0-site.js` / `l0-site.css` join it to the site: the themes, the tabs, the saving. The page saved itself by downloading
an edited copy; here every change writes the base, the cards and the templates to `<data>/site_l0.json` by itself
(l0-site.js), which from then on is read instead of the files of the code. `.bak` files: the save before, and the days.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import date
from pathlib import Path
from typing import Any

FILES = Path(__file__).resolve().parent / "static" / "l0"
STORE = "site_l0.json"
DAYS_KEPT = 14  # copies of the days before
MAX_SAVE = 16 * 1024 * 1024  # the cards may hold files

# Before l0.js: the cards where it looks for them; the templates saved on the site replace those of the browser once
# per change (what was typed in the browser and not saved yet stays).
START = """document.getElementById("databaseCardsData").textContent = JSON.stringify(SITE_CARDS);
if (SITE_TEMPLATES) {
  const text = JSON.stringify(SITE_TEMPLATES);
  if (localStorage.getItem("ks-l0-templates") !== text) {
    localStorage.setItem("webL031StandardTemplatesCache", text);
    localStorage.setItem("ks-l0-templates", text);
  }
}
"""


class SaveError(ValueError):
    """What came is not the data of the tabs: the text is the answer."""


def _records(value: Any, what: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise SaveError(f"{what}: нужен список записей")
    return value


# The section of the site -> what of the data it shows; the kassas are changed only in their own section.
PARTS = {"tickets": "kassas", "kassas": "kassas", "templates": "templates", "database": "cards"}
EMPTY: dict[str, Any] = {"kassas": {"version": "", "archive": [], "rows": []}, "cards": [], "templates": None}


def parts_of(open_: frozenset[str]) -> set[str]:
    return {part for section, part in PARTS.items() if section in open_}


def checked(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or not isinstance(body.get("kassas"), dict):
        raise SaveError("Нет базы касс")
    kassas = body["kassas"]
    return {"kassas": {"version": str(kassas.get("version") or "")[:100],
                       "archive": _records(kassas.get("archive"), "Архив касс"),
                       "rows": _records(kassas.get("rows"), "Кассы")},
            "cards": _records(body.get("cards"), "Карточки"),
            "templates": None if body.get("templates") is None else _records(body["templates"], "Шаблоны")}


class L0Data:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / STORE

    def load(self) -> dict[str, Any]:
        """The saved data, else those of the code (`templates` None: the ones inside l0.js). A broken file is an
        error, not a silent return to the data of the code."""
        if self.path.exists():
            return checked(json.loads(self.path.read_text("utf-8")))
        return {"kassas": json.loads((FILES / "kassas.json").read_text("utf-8")),
                "cards": json.loads((FILES / "cards.json").read_text("utf-8")), "templates": None}

    def save(self, body: Any, open_: frozenset[str] | None = None) -> None:
        """`open_`: the sections of the person - the rest of the data stays as it is (D-WEB-11)."""
        new = checked(body)
        if open_ is not None:
            mine = parts_of(open_ - {"tickets"})
            before = self.load()
            new = {k: new[k] if k in mine else before[k] for k in new}
        text = json.dumps(new, ensure_ascii=False)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(text, "utf-8")
        if self.path.exists():
            day = self.path.with_name(f"site_l0.{date.today():%Y-%m-%d}.bak")  # as the day began: every change is saved
            if not day.exists():
                shutil.copyfile(self.path, day)
                for old in sorted(self.path.parent.glob("site_l0.????-??-??.bak"))[:-DAYS_KEPT]:
                    old.unlink(missing_ok=True)
            os.replace(self.path, self.path.with_suffix(".bak"))  # the one before
        os.replace(tmp, self.path)

    def script(self, open_: frozenset[str] | None = None) -> str:
        """The data as a script: l0.js takes them when it starts. `open_`: only the data of these sections."""
        data = self.load()
        if open_ is not None:
            data = {k: v if k in parts_of(open_) else EMPTY[k] for k, v in data.items()}
        return (f"const EMBEDDED_KASSA_DATABASE = {json.dumps(data['kassas'], ensure_ascii=False)};\n"
                f"const SITE_CARDS = {json.dumps(data['cards'], ensure_ascii=False)};\n"
                f"const SITE_TEMPLATES = {json.dumps(data['templates'], ensure_ascii=False)};\n" + START)

    @staticmethod
    def page() -> str:
        return (FILES / "page.html").read_text("utf-8").replace(
            "{markup}", (FILES / "markup.html").read_text("utf-8"))
