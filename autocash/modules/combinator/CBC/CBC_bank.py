"""CBC Bank: a copy of the pictures, texts and custom emoji of CBC on the disk (D-CBC-23), for the site and code.

    CBC Bank/pics/<number>-<made>.jpg    a picture of CBC (its card in cbcdb). `made` - the second it was added: a
                                         number is given again after a delete, the old file is not the new picture
    CBC Bank/uploads/<the same name>     a picture uploaded on the site, until its card is in cbcdb (D-CBC-25)
    CBC Bank/texts/<number>.json         a text: title, plain, entities
    CBC Bank/emoji/<document_id>.webp    a custom emoji as Telegram draws it, not moving
    CBC Bank/emoji/index.json            {"emoji": {id: {"n", "alt", "mono"}},
                                          "sets": [{"id", "title", "hash", "emoji"}],
                                          "asked": the same - the sets of the emoji sent to «Добавить источник»}
    CBC Bank/mailings/<number>/          every mailing of Content with its material (CBC_archive, D-CBC-24)

The database is the truth, the folder its copy: what is missing is made again, what is deleted there goes here too (an
emoji stays: a text may come back with it). The key of a custom emoji is its `document_id`, one for all accounts of
Telegram; it is a string in JSON (JavaScript rounds a number this big). `n` is its short number for people: «e12».
`mono` - an emoji of one colour that takes the colour of the text.

The emoji of the texts are always read; the sets added to the accounts of the pool - with the switch `cbcemoji`
(/cbc emoji on | off, off by default). An emoji sent to «Добавить источник» brings its whole set, the switch on or off:
a person asked for it (`cbc.emoji_asked`). It all goes slowly in the background: one failed file does not stop the
others.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from autocash.core.telegram.api import FloodWait, TelegramError
from autocash.modules.combinator.CBC import CBC_design as design

log = logging.getLogger(__name__)
FOLDER = Path(__file__).resolve().parent / "CBC Bank"
SWITCH = "cbcemoji"
CUSTOM_EMOJI = "MessageEntityCustomEmoji"
EVERY_S = 30.0  # a look at the base
SETS_EVERY_S = 3600.0  # a look at the sets of the accounts
BATCH = 10  # emoji of one request: they hold the limiter of the account while they are read
PAUSE_S = 3.0  # between the requests for emoji and sets
RETRY_S = 3600.0  # what Telegram did not give is asked for again after this long
PIC_SIDE, EMOJI_SIDE = 2560, 128
ORPHAN_S = 3600.0  # an uploaded file nobody has in the base this long goes


# ---- the files: read by the site ------------------------------------------------------------------------------------
def pic_name(pic_id: int, made: datetime) -> str:
    return f"{pic_id}-{int(made.timestamp())}.jpg"


def pic_file(name: str) -> Path:
    return FOLDER / "pics" / name


def upload_file(name: str) -> Path:
    return FOLDER / "uploads" / name


def find_pic(name: str) -> Path:
    """The file of a picture: in the bank, or one uploaded on the site a moment ago."""
    path = pic_file(name)
    return path if path.exists() else upload_file(name)


def save_upload(name: str, data: bytes) -> None:
    _write(upload_file(name), data)


def jpeg(data: bytes) -> bytes:
    """What the site was given, made a JPG anew; OSError / ValueError - not a picture."""
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as im:
            if im.width * im.height > 50_000_000 or max(im.size) > 20 * min(im.size):
                raise ValueError("the sides of the picture")  # Telegram takes no photo longer than 20 to 1
            fixed = ImageOps.exif_transpose(im)
            fixed.thumbnail((PIC_SIDE, PIC_SIDE))
            out = io.BytesIO()
            fixed.convert("RGB").save(out, "JPEG", quality=92)
    except (Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError(str(exc)) from exc
    return out.getvalue()


def emoji_file(document_id: str) -> Path:
    return FOLDER / "emoji" / f"{document_id}.webp"


def emoji_index() -> dict[str, Any]:
    try:
        found = json.loads((FOLDER / "emoji" / "index.json").read_text("utf-8"))
        return {"emoji": dict(found["emoji"]), "sets": list(found["sets"]), "asked": list(found.get("asked", []))}
    except FileNotFoundError:
        return {"emoji": {}, "sets": [], "asked": []}


def emoji_ids(entities: list[dict[str, Any]]) -> list[int]:
    """The custom emoji of a text, no repeats."""
    return list(dict.fromkeys(int(e["document_id"]) for e in entities if e.get("_") == CUSTOM_EMOJI))


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _write_json(path: Path, value: Any) -> None:
    _write(path, json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8"))


def _save_pic(path: Path, tmp: Path) -> None:
    """The picture as Telegram gave it; another format or a huge one becomes a JPG."""
    data = tmp.read_bytes()
    with Image.open(io.BytesIO(data)) as im:
        if im.format != "JPEG" or max(im.size) > PIC_SIDE:
            fixed = ImageOps.exif_transpose(im)
            fixed.thumbnail((PIC_SIDE, PIC_SIDE))
            out = io.BytesIO()
            fixed.convert("RGB").save(out, "JPEG", quality=90)
            data = out.getvalue()
    _write(path, data)


def _save_emoji(path: Path, data: bytes) -> None:
    with Image.open(io.BytesIO(data)) as im:
        picture = im.convert("RGBA")
        picture.thumbnail((EMOJI_SIDE, EMOJI_SIDE))
        out = io.BytesIO()
        picture.save(out, "WEBP", quality=90)
    _write(path, out.getvalue())


def _mirror_texts(rows: list[dict[str, Any]]) -> None:
    folder = FOLDER / "texts"
    folder.mkdir(parents=True, exist_ok=True)
    wanted = set()
    for row in rows:
        path = folder / f"{row['id']}.json"
        wanted.add(path.name)
        data = json.dumps(row, ensure_ascii=False, indent=1).encode("utf-8")
        if not path.exists() or path.read_bytes() != data:
            _write(path, data)
    for old in folder.glob("*.json"):
        if old.name not in wanted:
            old.unlink(missing_ok=True)


def _missing_pics(wanted: set[str]) -> set[str]:
    """The pictures with no file; the files of the deleted ones go."""
    folder = FOLDER / "pics"
    folder.mkdir(parents=True, exist_ok=True)
    there = {p.name for p in folder.glob("*.jpg")}
    for name in there - wanted:
        (folder / name).unlink(missing_ok=True)
    return wanted - there


def _uploaded(cards: set[str], waiting: set[str]) -> None:
    """An uploaded file whose card is there becomes the file of the bank; one of nobody goes."""
    for path in (FOLDER / "uploads").glob("*.jpg"):
        if path.name in cards:
            target = pic_file(path.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, target)
        elif path.name not in waiting and time.time() - path.stat().st_mtime > ORPHAN_S:
            path.unlink(missing_ok=True)


# ---- the copying: run by CBC ----------------------------------------------------------------------------------------
class Bank:
    def __init__(self, svc: Any) -> None:
        self.svc = svc
        self._task: asyncio.Task[None] | None = None
        self._next = 0.0
        self._sets_next = 0.0
        self._later: dict[Any, float] = {}  # what was not given -> when to ask again

    def tick(self) -> None:
        """Called by the worker of CBC; the work goes in the background: the sends do not wait for it."""
        if time.monotonic() < self._next or (self._task is not None and not self._task.done()):
            return
        self._next = time.monotonic() + EVERY_S
        self._task = asyncio.create_task(self._run(), name="cbc-bank")

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        for step in (self.asked, self.texts, self.pics, self.archive, self.sets):
            try:
                await step()
            except FloodWait as exc:
                self._next = time.monotonic() + max(EVERY_S, exc.seconds)
                return
            except Exception:
                log.exception("CBC bank: %s failed", step.__name__)

    def _due(self, key: Any) -> bool:
        return time.monotonic() >= self._later.get(key, 0.0)

    def _not_now(self, key: Any) -> None:
        self._later[key] = time.monotonic() + RETRY_S

    def _users(self) -> list[int]:
        return sorted(a for a, kind in self.svc.accounts().items() if kind == "user")

    async def texts(self) -> None:
        rows = []
        ids: list[int] = []
        for r in await self.svc.db.pool.fetch(
                "SELECT id, title, plain, entities, created_at FROM cbc.texts ORDER BY id"):
            entities = json.loads(r["entities"]) if isinstance(r["entities"], str) else r["entities"]
            ids += emoji_ids(entities or [])
            rows.append({"id": int(r["id"]), "title": r["title"], "plain": r["plain"],
                         "entities": [{**e, "document_id": str(e["document_id"])} if "document_id" in e else e
                                      for e in entities or []],
                         "created_at": r["created_at"].isoformat()})
        await asyncio.to_thread(_mirror_texts, rows)
        users = self._users()
        if users:
            await self.emoji(users[0], ids)

    async def pics(self) -> None:
        rows = {pic_name(int(r["id"]), r["created_at"]): r for r in await self.svc.db.pool.fetch(
            "SELECT id, created_at, card_chat, card_msg FROM cbc.pics WHERE card_msg IS NOT NULL AND how <> $1",
            design.HOW)}
        waiting = {pic_name(int(r["id"]), r["created_at"]) for r in await self.svc.db.pool.fetch(
            "SELECT id, created_at FROM cbc.pics WHERE upload AND card_msg IS NULL")}
        await asyncio.to_thread(_uploaded, set(rows), waiting)
        # «Актуал матч» of these days, for the bank of the site; a day before: the zones differ
        for r in await design.ready(self.svc.db.pool, (datetime.now(UTC) - timedelta(days=1)).date()):
            rows[pic_name(int(r["pic_id"]), r["created_at"])] = r
        missing = await asyncio.to_thread(_missing_pics, set(rows))
        for name in sorted(missing):
            row, users = rows[name], self._users()
            members = self.svc.chats().get(row["card_chat"], ([], None))[0]
            reader = next((a for a in users if a in members), None)
            if reader is None or self.svc.download is None or not self._due(name):
                continue
            tmp = pic_file(name + ".part")
            try:
                got = await self.svc.download(reader, int(row["card_chat"]), int(row["card_msg"]), str(tmp))
                if got is None:
                    raise OSError("the card has no file")
                await asyncio.to_thread(_save_pic, pic_file(name), Path(got))
            except FloodWait:
                raise
            except (TelegramError, OSError, TimeoutError) as exc:  # not a picture: an OSError of Pillow
                log.warning("CBC bank: picture %s is not saved: %r", name, exc)
                self._not_now(name)
            finally:
                await asyncio.to_thread(tmp.unlink, True)

    async def emoji(self, account: int, ids: list[int]) -> None:
        """The files of these custom emoji, those that are not there yet."""
        if self.svc.custom_emoji is None:
            return
        index = await asyncio.to_thread(emoji_index)
        known = index["emoji"]
        there = await asyncio.to_thread(lambda: {p.stem for p in (FOLDER / "emoji").glob("*.webp")})
        todo = [i for i in dict.fromkeys(ids) if (str(i) not in known or str(i) not in there) and self._due(i)]
        for at in range(0, len(todo), BATCH):
            part = todo[at:at + BATCH]
            try:
                found = {e.id: e for e in await self.svc.custom_emoji(account, part)}
            except FloodWait:
                raise
            except (TelegramError, OSError, TimeoutError) as exc:
                log.warning("CBC bank: %s emoji are not read: %r", len(part), exc)
                found = {}
            for i in part:
                try:
                    if i not in found:
                        raise OSError("Telegram gave no picture")
                    await asyncio.to_thread(_save_emoji, emoji_file(str(i)), found[i].picture)
                except OSError as exc:
                    log.warning("CBC bank: emoji %s is not saved: %r", i, exc)
                    self._not_now(i)
                    continue
                n = known[str(i)]["n"] if str(i) in known else 1 + max((e["n"] for e in known.values()), default=0)
                known[str(i)] = {"n": n, "alt": found[i].alt, "mono": found[i].mono}
            await self._keep(index)
            if at + BATCH < len(todo):
                await asyncio.sleep(PAUSE_S)

    async def _keep(self, index: dict[str, Any]) -> None:
        await asyncio.to_thread(_write_json, FOLDER / "emoji" / "index.json", index)

    async def asked(self) -> None:
        """The sets of the emoji sent to «Добавить источник» (D-CBC-24)."""
        pool, users = self.svc.db.pool, self._users()
        ids = [int(r["document_id"]) for r in await pool.fetch(
            "SELECT document_id FROM cbc.emoji_asked WHERE done_at IS NULL ORDER BY asked_at, document_id LIMIT 50")]
        if not ids or not users or self.svc.emoji_sets_of is None or self.svc.emoji_set is None:
            return
        done = "UPDATE cbc.emoji_asked SET done_at = now(), title = $2, got = $3, total = $4, error = $5 " \
               "WHERE document_id = ANY($1::bigint[])"
        try:
            of = await self.svc.emoji_sets_of(users[0], ids)
        except FloodWait:
            raise
        except TelegramError as exc:  # refused: said on the site, asked for again when it is sent again
            await pool.execute(done, ids, None, 0, 1, exc.code)
            return
        await pool.execute(done, [i for i in ids if i not in of], None, 0, 1, "набор не найден")
        for one in {s.id: s for s in of.values()}.values():
            sent = [i for i in ids if i in of and of[i].id == one.id]
            try:
                whole = await self.svc.emoji_set(users[0], one)
            except FloodWait:
                raise
            except TelegramError as exc:  # this set only: the others go on
                await pool.execute(done, sent, one.title, 0, 1, exc.code)
                continue
            index = await asyncio.to_thread(emoji_index)
            row = {"id": str(one.id), "title": one.title, "hash": one.hash, "emoji": [str(i) for i in whole]}
            index["asked"] = [s for s in index["asked"] if s["id"] != row["id"]] + [row]
            await self._keep(index)
            for i in whole:
                self._later.pop(i, None)  # asked for by a person: not put off
            await self.emoji(users[0], whole)
            known = (await asyncio.to_thread(emoji_index))["emoji"]
            got = sum(str(i) in known for i in whole)
            await pool.execute(done, sent, one.title, got, len(whole), None if got else "картинки не скачались")
            log.info("CBC bank: the set %r is asked for: %s of %s emoji", one.title, got, len(whole))

    async def archive(self) -> None:
        from autocash.modules.combinator.CBC import CBC_archive  # it reads the contract, and the contract - this file
        await CBC_archive.keep(self.svc.db.pool, FOLDER)

    async def sets(self) -> None:
        """The sets of custom emoji added to the user accounts of the pool."""
        if (not self.svc.switches.is_on(SWITCH) or time.monotonic() < self._sets_next
                or self.svc.emoji_sets is None or self.svc.emoji_set is None):
            return
        users = self._users()
        if not users:
            return
        listed: dict[str, Any] = {}  # the set -> (the account that has it, the set)
        for account in users:
            for one in await self.svc.emoji_sets(account):
                listed.setdefault(str(one.id), (account, one))
        old = {s["id"]: s for s in (await asyncio.to_thread(emoji_index))["sets"]}
        sets: list[dict[str, Any]] = []
        for key, (account, one) in listed.items():
            if key in old and old[key]["hash"] == one.hash:
                sets.append({**old[key], "title": one.title})
                continue
            ids = await self.svc.emoji_set(account, one)
            sets.append({"id": key, "title": one.title, "hash": one.hash, "emoji": [str(i) for i in ids]})
            await asyncio.sleep(PAUSE_S)
        index = await asyncio.to_thread(emoji_index)
        index["sets"] = sets
        await self._keep(index)
        for (account, _), one_set in zip(listed.values(), sets, strict=True):
            if not self.svc.switches.is_on(SWITCH):
                return
            await self.emoji(account, [int(i) for i in one_set["emoji"]])
        self._sets_next = time.monotonic() + SETS_EVERY_S
