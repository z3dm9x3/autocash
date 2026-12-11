"""RM tests use the shared fixtures of the project tests (fake Telegram, a real PostgreSQL)."""

import pytest as _pytest

from autocash.core.pool import hours as _hours
from tests.conftest import *  # noqa: F403


@_pytest.fixture(autouse=True)
def _away_reads_the_hours_of_autosup(monkeypatch: _pytest.MonkeyPatch) -> None:
    """The tests of 0.5 give the folder of account.yaml in the config of 0.5; AW (a submodule of 1.0 since TZ-13)
    reads `pool.accounts_dir`. Here only: the folder of 0.5 when the pool has none (0.5 is removed in TZ-13 part 5)."""
    real = _hours.accounts_dir

    def accounts_dir(runtime: object, own: str | None = None) -> object:
        if not own:
            mods = getattr(getattr(runtime, "config", None), "modules", {}) or {}
            autosup = mods.get("autosup")
            own = (autosup.config if autosup is not None else {}).get("accounts_dir")
        return real(runtime, own)

    monkeypatch.setattr(_hours, "accounts_dir", accounts_dir)
