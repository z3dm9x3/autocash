"""The dialog list is read a page at a time and a FloodWait does not start it over (D-POOL-1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from telethon import errors, types

from autocash.core.telegram import telethon_client
from autocash.core.telegram.api import FloodWait
from autocash.core.telegram.telethon_client import TelethonClient

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def dialog(i: int) -> Any:
    return SimpleNamespace(entity=types.User(id=1000 + i), id=1000 + i, dialog=SimpleNamespace(pts=None),
                           message=SimpleNamespace(date=T0 - timedelta(minutes=i), id=i + 1), input_entity=f"peer:{i}")


class FakeTelethon:
    """A list of dialogs newest first; Telegram stops the account with a FloodWait after `budget` requests."""

    def __init__(self, count: int, budget: int) -> None:
        self.dialogs = [dialog(i) for i in range(count)]
        self.budget = budget
        self.calls: list[tuple[Any, int, bool]] = []
        self.requests_since_flood = 0

    async def get_dialogs(self, *, limit: int, offset_date: Any, offset_id: int, offset_peer: Any,
                          ignore_pinned: bool) -> list[Any]:
        self.calls.append((offset_peer, offset_id, ignore_pinned))
        self.requests_since_flood += 1
        if self.requests_since_flood > self.budget:
            self.requests_since_flood = 0
            raise errors.FloodWaitError(request=None, capture=26)
        start = 0
        if offset_id:
            start = next(i for i, d in enumerate(self.dialogs) if d.message.id == offset_id) + 1
        return self.dialogs[start:start + limit]


def adapter(fake: FakeTelethon) -> TelethonClient:
    client = TelethonClient.__new__(TelethonClient)
    client._client = fake
    client.account_id, client.kind = 8052249908, "user"
    client.extra_call = None
    client._dialogs_paging = None
    return client


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(telethon_client, "DIALOGS_PAUSE_S", 0.0)


async def test_a_floodwait_in_the_middle_goes_on_from_the_same_page() -> None:
    fake = FakeTelethon(count=450, budget=2)  # five pages; Telegram stops the account after two requests
    client = adapter(fake)
    floods = 0
    result = None
    while result is None:
        try:
            result = await client.get_dialogs()
        except FloodWait as exc:
            assert exc.seconds == 26
            floods += 1
            assert floods < 5, "the reading starts over instead of going on"
    assert sorted(d.chat_id for d in result) == sorted(1000 + i for i in range(450))  # none lost, none twice
    assert floods == 2 and len(fake.calls) == 5 + floods  # five pages, and the two that were stopped asked again
    first, stopped, again = fake.calls[0], fake.calls[2], fake.calls[3]
    assert first[1] == 0 and not first[2]  # the first page: from the top, with the pinned ones
    assert stopped[1] == 200 and stopped[2]  # the third page is asked after the 200th dialog, pinned ones left out
    assert again[1:] == stopped[1:]  # after the stop: the same page again, not the list from the top


async def test_a_list_read_to_the_end_leaves_no_state() -> None:
    fake = FakeTelethon(count=30, budget=10)
    client = adapter(fake)
    assert len(await client.get_dialogs()) == 30
    assert client._dialogs_paging is None
    assert len(await client.get_dialogs()) == 30 and len(fake.calls) == 2  # the next reading starts anew


async def test_an_old_half_read_list_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeTelethon(count=250, budget=1)
    client = adapter(fake)
    with pytest.raises(FloodWait):
        await client.get_dialogs()
    assert client._dialogs_paging is not None
    monkeypatch.setattr(telethon_client, "DIALOGS_RESUME_S", -1.0)  # everything left over is "old"
    fake.requests_since_flood = 0
    with pytest.raises(FloodWait):
        await client.get_dialogs()
    assert fake.calls[2][1] == 0  # started again from the top
