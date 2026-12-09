"""OBX fuse (D-OBX-14): the steps of the windows - halved for 15 min, lower again after a window with a FloodWait,
down to 1/8, full again after a window without one."""

from __future__ import annotations

from autocash.core.outbox.OBX_fuse import Fuse


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def make() -> tuple[Fuse, Clock, list[str]]:
    clock, told = Clock(), []
    fuse = Fuse(db=None, notify=lambda card, **kw: told.append(str(card)),  # type: ignore[arg-type]
                settings=lambda: (900.0, 0.125), clock=clock)
    return fuse, clock, told


def test_a_flood_wait_halves_the_limits_for_a_window_then_they_come_back() -> None:
    fuse, clock, told = make()
    assert fuse.factor(1) == 1.0
    fuse.trip(1, "send", 5)
    assert fuse.factor(1) == 0.5 and fuse.factor(2) == 1.0  # per account
    clock.now += 899
    assert fuse.factor(1) == 0.5  # the window holds
    clock.now += 2
    assert fuse.factor(1) == 1.0  # 15 min without a FloodWait: full limits
    assert len(told) == 2


def test_a_flood_wait_in_the_window_lowers_them_again_down_to_one_eighth() -> None:
    fuse, clock, told = make()
    fuse.trip(1, "send", 5)
    fuse.trip(1, "getDialogs", 26)  # within the window: marked, the limits stay until it ends
    assert fuse.factor(1) == 0.5
    clock.now += 901
    assert fuse.factor(1) == 0.25
    fuse.trip(1, "send", 5)
    clock.now += 901
    assert fuse.factor(1) == 0.125
    fuse.trip(1, "send", 5)
    clock.now += 901
    assert fuse.factor(1) == 0.125  # the floor
    clock.now += 901
    assert fuse.factor(1) == 1.0  # a window without a FloodWait: back at once
    assert len(told) == 4  # ×½, ×¼, ×⅛ (the floor again is not told), restored
