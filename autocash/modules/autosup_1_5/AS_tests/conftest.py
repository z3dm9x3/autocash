"""The tests of Autosup 1.5 use the shared fixtures of the project tests (fake Telegram, a real PostgreSQL)."""

from typing import Any

import pytest

from autocash.modules.autosup_1_0 import AS_api as AS10_api
from autocash.modules.autosup_1_0 import AS_variants as AS10_variants
from autocash.modules.autosup_1_5 import AS_variants
from tests.conftest import *  # noqa: F403


@pytest.fixture(autouse=True)  # type: ignore[no-redef]
def fixed_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    """As in tests/conftest.py, for both versions: of the variants of a text - its own one."""

    async def first(db: Any, tg_id: int, pool: str, variants: Any) -> str:
        return next((v for v in variants if v), "")

    monkeypatch.setattr(AS_variants, "pick", first)
    monkeypatch.setattr(AS10_variants, "pick", first)


@pytest.fixture(autouse=True)
def no_autosup_1_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """The module of Autosup 1.0 left by a test before this one is not the running one."""
    monkeypatch.setattr(AS10_api, "_MODULE", [])
