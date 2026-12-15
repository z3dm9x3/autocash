"""players: the contract for other modules (TZ-15, D-ARCH-4) - the only file of players another module imports.

Links TGID—MelID and PlayerID: `add_link`, `note_name`, `idents`, `resolve`, `heal` (players_store; in the
transaction of the caller). Read: players_v_players, players_v_links, players_v_nodes, players_v_names.
"""

from autocash.modules.players.players_store import add_link, heal, idents, note_name, resolve

__all__ = ["add_link", "heal", "idents", "note_name", "resolve"]
