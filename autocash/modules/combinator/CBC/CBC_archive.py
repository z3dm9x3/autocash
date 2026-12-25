"""CBC: every mailing of Content is kept on the disk with its settings and its material (D-CBC-24).

    CBC Bank/mailings/<number>/mailing.json      the name, the address, the schedule, the text with its formatting, the
                                                 links, the author, the state
    CBC Bank/mailings/<number>/pic.jpg           a copy of its picture
    CBC Bank/mailings/<number>/*.<time>.*        what it was before an edit

The base stays the truth; the folder outlives it: a text or a picture deleted from CBC stays here. A picture of «Актуал
матч» is chosen at every send, so only its series is kept.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any

from autocash.modules.combinator.CBC import CBC_bank as bank
from autocash.modules.combinator.CBC import CBC_contract as C

NEWEST = 1000  # mailings looked at; an older one is over and kept already
CHANGING = ("state", "next_send", "pic", "note")  # not a part of the settings: they make no new version
LOST = "пикча не сохранилась"


def pic_file(run_id: int, folder: Path | None = None) -> Path:
    return (folder or bank.FOLDER) / "mailings" / str(run_id) / "pic.jpg"


def _doc(m: C.Mailing, author: int) -> dict[str, Any]:
    s = m.schedule
    own = {"button_text": m.button_text, "button_color": m.button_color} if m.button_url else {}
    return {**{k: v for k, v in own.items() if v is not None},  # none - not written: no new version of an old one
            "number": m.run_id, "name": m.name,
            "address": {"code": m.target, "title": m.title},
            "schedule": {"words": s.describe(), "kind": s.kind, "times": list(s.clock),
                         "date": s.on.isoformat() if s.on else None, "weekday": s.day, "rule": s.rule},
            "text": m.plain, "entities": [{**e, "document_id": str(e["document_id"])} if "document_id" in e else e
                                          for e in m.entities],
            "link": m.link, "button": m.button_url, "pic_id": m.pic_id, "pic_series": m.pic_src, "author": author,
            "created_at": m.created_at.isoformat(), "state": m.state,
            "next_send": m.run_at.isoformat() if m.live and m.run_at else None}


def _settings(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in CHANGING}


def _keep(m: C.Mailing, author: int, root: Path) -> None:
    folder = pic_file(m.run_id, root).parent
    file, pic, doc = folder / "mailing.json", folder / "pic.jpg", _doc(m, author)
    old = json.loads(file.read_text("utf-8")) if file.exists() else None
    if old is not None and _settings(old) != _settings(doc):  # edited: the version before stays next to it
        mark = int(file.stat().st_mtime)
        os.replace(file, folder / f"mailing.{mark}.json")
        if pic.exists() and old.get("pic_id") != m.pic_id:
            os.replace(pic, folder / f"pic.{mark}.jpg")
    folder.mkdir(parents=True, exist_ok=True)
    if m.pic_id is not None and not pic.exists() and m.pic_made is not None:
        source = bank.pic_file(bank.pic_name(m.pic_id, m.pic_made))
        if source.exists():  # else it is not copied to the bank yet: the next look takes it
            tmp = pic.with_name("pic.jpg.tmp")
            shutil.copyfile(source, tmp)
            os.replace(tmp, pic)
    doc["pic"] = pic.name if pic.exists() else None
    if m.pic_id is not None and m.pic_made is None and not pic.exists():
        doc["note"] = LOST
    if old != doc:
        tmp = file.with_name("mailing.json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, file)


async def keep(pool: Any, root: Path) -> None:
    found = await C.mailings_of(pool, NEWEST)
    authors = {int(r["id"]): int(r["author"]) for r in await pool.fetch(
        "SELECT id, author FROM cbc.runs WHERE id = ANY($1::bigint[])", [m.run_id for m in found])}
    for m in found:
        await asyncio.to_thread(_keep, m, authors[m.run_id], root)
