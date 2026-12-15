"""DRP - Drop (formerly Saved Sync, SVS): the folder Send of a pool account <-> its Saved Messages, both ways, and
ТЗ from the Saved Messages to files (DRP_readme.md, D-DRP-1, D-SVS-1).

  * PC -> Telegram: a file put into `<root>/<TGID Имя>/Send/` goes to the Saved Messages of that account as a
    document. The folder is looked at every `poll_s`; a file goes once its size and time stopped changing between
    two looks (it is copied in full). The send is an Outbox task (priority 10), bound to the account;
  * Telegram -> PC: a new message with a file or a photo in the Saved Messages (an event of the pipeline) is
    downloaded into the same folder;
  * no echo: every content (sha256) is kept in `drp_files`; a known content is never sent or downloaded again.
    The folder is a mirror: a sent file stays; deletions and edits are not synced. Bots have no Saved Messages;
  * ТЗ: a new text of the Saved Messages that starts with «тз» and a space (any case) is written, without that
    prefix, to `<tz_dir>/tz-N.txt` (N - the next number); one file per message (`drp_tz`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel

from autocash import platform
from autocash.core import logcard
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.api import Context, Event, Module, Services

log = logging.getLogger(__name__)

NAME = "drop"
PREFIX = "DRP"
FILE_KINDS = ("photo", "document", "pdf")  # media of a message that is a file (not a link preview, a poll...)
TMP = ".drp_tmp"
_SESSION = re.compile(r"^(?:acc|bot)_\d+\s*")
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
TZ_TEXT = re.compile(r"^тз[ \t\r\n ]+(.*)$", re.IGNORECASE | re.DOTALL)  # «тз» and a space (customer, 2026-12-14)
TZ_FILE = re.compile(r"^tz-(\d+)\.txt$", re.IGNORECASE)


class DRPConfig(BaseModel):
    root: str = ""  # the folder of the accounts; empty - <project>/data/accounts
    folder: str = "Send"
    poll_s: float = 2.0
    max_mb: float = 50.0  # a bigger file is not sent: a card to logs
    priority: int = 10  # of the Outbox task (customer, 2026-12-09)
    ttl_s: float = 86400.0
    caption: str = ""
    # The folder of ТЗ files; empty - <project>/knowledge/tasks (customer, 2026-12-14). Outside --data by the
    # customer's choice (D-DRP-1).
    tz_dir: str = ""


def safe_name(name: str) -> str:
    """A file or folder name Windows accepts."""
    name = _BAD.sub("_", name).strip().rstrip(".")
    return name or "file"


def skipped(name: str) -> bool:
    """Hidden, temporary and partial files are not sent."""
    low = name.lower()
    return (name.startswith((".", "~$")) or low.endswith((".tmp", ".part", ".crdownload", ".partial"))
            or low in ("desktop.ini", "thumbs.db"))


def unique(folder: Path, name: str) -> Path:
    """`name` in the folder, or `stem (1).ext`... when that one is taken."""
    path = folder / name
    stem, ext = os.path.splitext(name)
    n = 1
    while path.exists():
        path = folder / f"{stem} ({n}){ext}"
        n += 1
    return path


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan(folder: Path) -> list[tuple[str, int, float]]:
    """(name, size, mtime) of the files of the folder, not hidden or partial."""
    out = []
    with os.scandir(folder) as it:
        for entry in it:
            if entry.is_file() and not skipped(entry.name):
                st = entry.stat()
                out.append((entry.name, st.st_size, st.st_mtime))
    return out


def tz_body(text: str | None) -> str | None:
    """The ТЗ of a text «тз …» without the prefix; None - not a ТЗ (or nothing after the prefix)."""
    m = TZ_TEXT.match(text or "")
    if m is None:
        return None
    body = m.group(1).strip()
    return body or None


def write_tz(folder: Path, body: str) -> Path:
    """`tz-N.txt` in the folder (created), N - one more than the biggest there; never overwrites."""
    folder.mkdir(parents=True, exist_ok=True)
    nums = [int(m.group(1)) for p in folder.iterdir() if (m := TZ_FILE.match(p.name))]
    n = max(nums, default=0) + 1
    while True:
        path = folder / f"tz-{n}.txt"
        try:
            with path.open("x", encoding="utf-8", newline="") as fh:
                fh.write(body)
            return path
        except FileExistsError:
            n += 1


class DropModule(Module):
    name = NAME
    subscriptions: ClassVar[list[str]] = []
    private_dialogs: ClassVar[bool] = True  # the Saved Messages are the private chat of the account with itself
    config_model: ClassVar[type[BaseModel] | None] = DRPConfig
    periodic_s: ClassVar[float | None] = 1.0  # paced by DRPConfig.poll_s
    timeout_s: ClassVar[float] = 900.0  # a download of a big file
    concurrency: ClassVar[int] = 2
    migrations: ClassVar[Path | None] = Path(__file__).parent / "DRP_migrations"

    def __init__(self) -> None:
        self._folders: dict[int, Path] = {}
        # (account, name) -> (state, size, mtime): "wait" - seen once, "done" - handled at this size and time.
        self._seen: dict[tuple[int, str], tuple[str, int, float]] = {}
        self._last_poll = 0.0
        self._tz_lock = asyncio.Lock()  # the numbers of tz-N.txt

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> DRPConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return DRPConfig.model_validate(mod.config if mod is not None else {})

    def tz_dir(self) -> Path:
        cfg = self.cfg()
        return Path(cfg.tz_dir) if cfg.tz_dir else platform.ROOT / "knowledge" / "tasks"

    # ---- the folders ---------------------------------------------------------------------
    async def folder(self, account: int) -> Path:
        """`<root>/<TGID Имя>/<folder>` of the account, created; a folder `<TGID>...` already there is kept."""
        cached = self._folders.get(account)
        if cached is not None:
            return cached
        cfg = self.cfg()
        root = Path(cfg.root) if cfg.root else platform.data_dir() / "accounts"  # under --data (TZ-11)
        name = await self.svc.db.pool.fetchval("SELECT name FROM accounts WHERE account_id = $1", account)
        name = _SESSION.sub("", str(name or "")).strip()  # the name of the session file: «acc_<id> Имя»

        def make() -> Path:
            root.mkdir(parents=True, exist_ok=True)
            found = [p for p in root.iterdir() if p.is_dir() and p.name.split(" ", 1)[0] == str(account)]
            base = found[0] if found else root / safe_name(
                f"{account} {name}" if name and str(name) != str(account) else str(account))
            path = base / cfg.folder
            (path / TMP).mkdir(parents=True, exist_ok=True)
            return path

        path = await asyncio.to_thread(make)
        self._folders[account] = path
        return path

    # ---- PC -> Telegram --------------------------------------------------------------------
    async def periodic(self) -> None:
        cfg = self.cfg()
        now = time.monotonic()
        if now - self._last_poll < cfg.poll_s:
            return
        self._last_poll = now
        # Telegram does not push our own sends back: the message of a delivered file comes from its task.
        await self.svc.db.pool.execute(
            "UPDATE drp_files f SET msg_id = t.delivered_msg_id FROM outbound_tasks t WHERE f.msg_id IS NULL "
            "AND f.task_id = t.id AND t.delivered_msg_id IS NOT NULL")
        for account, kind in sorted(self.svc.accounts().items()):
            if kind != "user":
                continue
            try:
                await self._poll(account, cfg)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("DRP: the folder of %s is not read", account)

    async def _poll(self, account: int, cfg: DRPConfig) -> None:
        folder = await self.folder(account)
        for name, size, mtime in await asyncio.to_thread(scan, folder):
            key = (account, name)
            prev = self._seen.get(key)
            if prev is not None and prev[1:] == (size, mtime) and prev[0] == "done":
                continue
            if prev is None or prev[1:] != (size, mtime):
                self._seen[key] = ("wait", size, mtime)  # look again: it may still be copied
                continue
            self._seen[key] = ("done", size, mtime)
            await self._push(account, folder / name, size, cfg)

    async def _push(self, account: int, path: Path, size: int, cfg: DRPConfig) -> int | None:
        """The file goes to the Saved Messages of the account, unless its content is known. Returns the task id."""
        pool = self.svc.db.pool
        try:
            sha = await asyncio.to_thread(sha256_of, path)
        except OSError:
            self._seen.pop((account, path.name), None)  # locked or gone: look again
            return None
        if await pool.fetchval("SELECT 1 FROM drp_files WHERE account_id = $1 AND sha256 = $2", account, sha):
            return None
        if size > cfg.max_mb * 1024 * 1024:
            self.svc.notify(logcard.card("Drop", "Файл не отправлен в избранное — больше лимита",
                                         logcard.IMPORTANT)
                            .row("аккаунт", logcard.Code(account)).row("файл", path.name)
                            .row("размер", f"{size / 1024 / 1024:.1f} МБ из {cfg.max_mb:g}"),
                            dedup_key=f"drp.big:{account}:{sha}")
            return None
        create = self.svc.outbox
        if create is None:
            return None
        # The content is noted before the send: its message, coming back as an event, is not downloaded.
        row_id = await pool.fetchval(
            "INSERT INTO drp_files (account_id, sha256, name, size, direction) VALUES ($1, $2, $3, $4, 'out') "
            "ON CONFLICT (account_id, sha256) DO NOTHING RETURNING id", account, sha, path.name, size)
        if row_id is None:
            return None
        draft = OutboundDraft(chat_id=account, text=cfg.caption, rule="drp.send", kind="notify",
                              via_account=account, file_path=str(path), priority=cfg.priority,
                              dedup_key=f"drp:{account}:{sha}", ttl_s=cfg.ttl_s)
        try:
            task_id = await create(draft, NAME)
        except Exception:
            await pool.execute("DELETE FROM drp_files WHERE id = $1", row_id)
            raise
        await pool.execute("UPDATE drp_files SET task_id = $2 WHERE id = $1", row_id, task_id)
        log.info("DRP: %s -> Saved Messages of %s (task %s)", path.name, account, task_id)
        return task_id

    # ---- Telegram -> PC --------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if rec.chat_id != rec.account_id or rec.event != "new" or rec.source != "live":
            return
        if self.svc.accounts().get(rec.account_id) != "user":
            return
        row = await ctx.fetchrow(
            "SELECT media_type, file_name, text, forwarded FROM messages WHERE account_id = $1 AND chat_id = $2 "
            "AND msg_id = $3 ORDER BY version DESC LIMIT 1", rec.account_id, rec.chat_id, rec.msg_id)
        if row is None:
            return
        if row["media_type"] in FILE_KINDS:
            await self.pull(rec.account_id, rec.msg_id, row["file_name"], ctx)
            return
        if row["media_type"] is None and not row["forwarded"]:
            body = tz_body(row["text"] if row["text"] is not None else rec.text)
            if body is not None:
                await self.save_tz(rec.account_id, rec.msg_id, body, ctx)

    async def save_tz(self, account: int, msg_id: int, body: str, ctx: Context) -> Path | None:
        """The ТЗ into `tz-N.txt`, once per message; None - this message has its file already."""
        folder = self.tz_dir()
        async with self._tz_lock, ctx.tx() as conn:
            if not await conn.fetchval(
                    "INSERT INTO drp_tz (account_id, msg_id, name) VALUES ($1, $2, '') "
                    "ON CONFLICT DO NOTHING RETURNING true", account, msg_id):
                return None
            path = await asyncio.to_thread(write_tz, folder, body)
            await conn.execute("UPDATE drp_tz SET name = $3 WHERE account_id = $1 AND msg_id = $2",
                               account, msg_id, path.name)
        log.info("DRP: ТЗ of %s (msg %s) -> %s", account, msg_id, path)
        return path

    async def pull(self, account: int, msg_id: int, file_name: str | None, ctx: Context) -> Path | None:
        """The file of a message of the Saved Messages into the folder; None - it is ours or known."""
        if file_name:
            # Our own send coming back: claimed by its name, nothing is downloaded.
            own = await ctx.fetchrow(
                "SELECT id FROM drp_files WHERE account_id = $1 AND name = $2 AND direction = 'out' "
                "AND msg_id IS NULL AND EXISTS (SELECT 1 FROM outbound_tasks t WHERE t.id = task_id "
                "AND t.finished_at IS NULL) ORDER BY id LIMIT 1", account, file_name)
            if own is not None:
                ctx.execute("UPDATE drp_files SET msg_id = $2 WHERE id = $1", own["id"], msg_id)
                return None
        download = self.svc.download
        if download is None:
            return None
        folder = await self.folder(account)
        tmp = folder / TMP / f"{msg_id}_{safe_name(file_name or 'file')}"
        saved = await download(account, account, msg_id, str(tmp), urgent=True)
        if not saved:
            return None
        got = Path(saved)
        sha = await asyncio.to_thread(sha256_of, got)
        known = await ctx.fetchrow("SELECT id FROM drp_files WHERE account_id = $1 AND sha256 = $2", account, sha)
        if known is not None:
            await asyncio.to_thread(got.unlink, missing_ok=True)
            ctx.execute("UPDATE drp_files SET msg_id = coalesce(msg_id, $2) WHERE id = $1", known["id"], msg_id)
            return None
        name = safe_name(file_name) if file_name else f"{msg_id}{got.suffix or ''}"

        def place() -> Path:
            target = unique(folder, name)
            os.replace(got, target)
            return target

        target = await asyncio.to_thread(place)
        st = target.stat()
        self._seen[(account, target.name)] = ("done", st.st_size, st.st_mtime)
        ctx.execute("INSERT INTO drp_files (account_id, sha256, name, size, direction, msg_id) "
                    "VALUES ($1, $2, $3, $4, 'in', $5) ON CONFLICT (account_id, sha256) DO NOTHING",
                    account, sha, target.name, st.st_size, msg_id)
        log.info("DRP: Saved Messages of %s -> %s", account, target.name)
        return target
