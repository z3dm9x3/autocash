"""AS 1.0: the contract for other modules (TZ-15, D-ARCH-4) - the only file of Autosup 1.0 another module (the bot,
botsup) imports.

Appeals of the bot (D-BOT-2, D-BOT-5): `open_bot`, `active_bot`, `take_bot`, `close_bot`, `AppealOpen`; the engine
for botsup: `bound`, `bind`, `Channel`, `CHANNELS`, `channel`, `fields_of`; the stack of «Назад»: `push_stack`,
`set_stack`; the debug mode: `debug_on`, `debug_off`, `debug_as`, `DebugState`, `DEBUG_MARK`; the drive of the tests:
`drive`; the variants of texts: `pick`.
Read: the views as1_v_appeals, as1_v_messages, as1_v_categories, as1_v_case_types, as1_v_stages, as1_v_drive.
"""

from autocash.modules.autosup_1_0.AS_api import (
    CHANNELS,
    AppealOpen,
    Channel,
    active_bot,
    bind,
    bound,
    channel,
    close_bot,
    debug_as,
    debug_off,
    debug_on,
    drive,
    open_bot,
    push_stack,
    set_stack,
    take_bot,
)
from autocash.modules.autosup_1_0.AS_debug import MARK as DEBUG_MARK
from autocash.modules.autosup_1_0.AS_debug import State as DebugState
from autocash.modules.autosup_1_0.AS_engine import fields_of
from autocash.modules.autosup_1_0.AS_variants import pick

__all__ = ["CHANNELS", "DEBUG_MARK", "AppealOpen", "Channel", "DebugState", "active_bot", "bind", "bound", "channel",
           "close_bot", "debug_as", "debug_off", "debug_on", "drive", "fields_of", "open_bot", "pick", "push_stack",
           "set_stack", "take_bot"]
