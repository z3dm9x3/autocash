"""TS: the contract for other modules (TZ-15, D-ARCH-4) - the only file of Ticket System another module imports.

Appeals (the store, D-TS-17/18; in the transaction of the caller): `find_open`, `open`, `take`, `said`, `update`,
`close`, `merge`. The flags of an appeal (D-TS-19): `set_flag`, `clear_flag`.
The flag «appeal» of an order (D-TS-16): `mark`, `AUTO`, `MANUAL`, `deposit_key`, `withdrawal_key`.
The search of a withdrawal by its code: `find`, `Withdrawal`, `code_candidates`.
Read: the views ts_v_appeals, ts_v_appeal_channels, ts_v_appeal_messages, ts_v_appeal_flags,
ts_v_tickets. SQL: ts_open, ts_find_open, ts_take, ts_update, ts_merge, ts_set_flag, ts_clear_flag.
Protocols: ticket.proof.
"""

from autocash.modules.ticket_system.TS_codes import Withdrawal, find
from autocash.modules.ticket_system.TS_flags import AUTO, MANUAL, deposit_key, mark, withdrawal_key
from autocash.modules.ticket_system.TS_rules import code_candidates
from autocash.modules.ticket_system.TS_store import (
    clear_flag,
    close,
    find_open,
    merge,
    open,
    said,
    set_flag,
    take,
    update,
)

__all__ = ["AUTO", "MANUAL", "Withdrawal", "clear_flag", "close", "code_candidates", "deposit_key", "find",
           "find_open", "mark", "merge", "open", "said", "set_flag", "take", "update", "withdrawal_key"]
