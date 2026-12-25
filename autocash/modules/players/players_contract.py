"""players: the contract for other modules (TZ-15, D-ARCH-4) - the only file of players another module imports.

Links TGID—MelID and PlayerID: `add_link`, `note_name`, `idents`, `resolve`, `heal` (players_store; in the
transaction of the caller). The main MelID of a player: `main_mel` (D-PLAYERS-6). The chats of a user: `add_chats`,
`chats_of` (D-PLAYERS-7). Read: players_v_players, players_v_links, players_v_nodes, players_v_names,
players_v_main_mels, players_v_user_chats, players_v_player_chats.
"""

from autocash.modules.players.players_store import (
    add_chats,
    add_link,
    chats_of,
    heal,
    idents,
    main_mel,
    note_name,
    resolve,
)

__all__ = ["add_chats", "add_link", "chats_of", "heal", "idents", "main_mel", "note_name", "resolve"]
