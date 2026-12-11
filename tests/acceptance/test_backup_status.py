"""TZ-01: a failed backup or restore check (data/backup.status.json) is one card in `logs` (D-OPS-1)."""

from __future__ import annotations

import json

from autocash.core.app import App
from tests.conftest import LOGS
from tests.fake_telegram.server import FakeTelegram


def _write(app: App, status: dict[str, object]) -> None:
    (app._data_dir / "backup.status.json").write_text(json.dumps(status), encoding="utf-8")


async def test_a_failed_backup_is_one_card(app: App, fake: FakeTelegram) -> None:
    assert app.backup_check() is False  # no file
    _write(app, {"ok": True, "what": "snapshot", "kind": "half", "at": "2026-12-11T01:30:00Z"})
    assert app.backup_check() is False
    _write(app, {"ok": False, "what": "snapshot", "kind": "daily", "error": "pg_dump exit code 1",
                 "at": "2026-12-11T01:30:00Z"})
    assert app.backup_check() is True
    assert app.backup_check() is False  # the same failure: once
    _write(app, {"ok": False, "what": "verify", "kind": "", "file": "autocash_half_x.dump",
                 "error": "restored less than dumped", "at": "2026-12-13T02:30:00Z"})
    assert app.backup_check() is True
    await app.idle()
    cards = [t for _, chat, t, _ in fake.sent if chat == LOGS and t.startswith("[Бекап]")]
    assert cards == [
        "[Бекап] 🧱 Бекап не создан\n├ вид: daily\n├ ошибка: pg_dump exit code 1\n└ время: 11.12 04:30",
        "[Бекап] ❌ Проверка восстановления\n├ вид: autocash_half_x.dump\n├ ошибка: restored less than dumped\n"
        "└ время: 13.12 05:30",
    ]
