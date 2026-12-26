"""CK: the contract for other modules (TZ-15, D-ARCH-4) - the text helpers of the boards the bot uses too, and the
failchecks for the kassa site: reads and the one change (`fail.act`), in the transaction of the caller (D-CK-24)."""

from autocash.modules.cashcard import CK_fail as fail
from autocash.modules.cashcard.CK_text import duration, link, slot_now, units, working

__all__ = ["duration", "fail", "link", "slot_now", "units", "working"]
