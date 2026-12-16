"""IF: the contract for other modules (D-ARCH-4) - the only file of informator another module imports.

The bot (BOT_informator.py) makes the dialog of «ℹ️ Informator ℹ️» of these: the draft (`store`), the numbers of players
(`players`), the texts (`text`). The mailing itself is sent by the module (IF_module.py).
"""

from autocash.modules.informator import IF_players as players
from autocash.modules.informator import IF_store as store
from autocash.modules.informator import IF_text as text
from autocash.modules.informator.IF_store import Group

__all__ = ["Group", "players", "store", "text"]
