-- players: the main MelID of a player (D-PLAYERS-6) and the chats of a user (D-PLAYERS-7).

-- One row per player: computed by players_store.refresh_main, never by hand.
-- basis: deposits - the most successful deposits of the term; first - none of them, the MelID named first.
CREATE TABLE IF NOT EXISTS players_main_mels (
    player_id       bigint      PRIMARY KEY REFERENCES players (player_id),
    mel_id          text        NOT NULL,
    deposits        int         NOT NULL DEFAULT 0,
    last_deposit_at timestamptz,
    basis           text        NOT NULL CHECK (basis IN ('deposits', 'first')),
    changed_at      timestamptz NOT NULL DEFAULT now()
);

-- The chats of a USER (TGID): chat_no is the ChatID given by its owner (Autosup 1.5, as15_chats.id). A player has no
-- rows of his own: players_v_player_chats finds them through his users, so joins and splits need no rewriting.
CREATE TABLE IF NOT EXISTS players_user_chats (
    chat_no    bigint      PRIMARY KEY,
    tg_id      bigint      NOT NULL,
    account_id bigint      NOT NULL,
    added_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tg_id, account_id)
);

-- The main MelID of every user who has a player. Between two computations a player may be new, joined or split: then the
-- row is absent or names a MelID that is not his any more, and the MelID of his earliest link stands in. `ident` is the TGID as text: a search by it uses the index of the nodes.
CREATE OR REPLACE VIEW players_v_main_mels AS
SELECT n.value::bigint AS tg_id, n.player_id, coalesce(m.mel_id, f.mel_id) AS mel_id, coalesce(m.deposits, 0) AS deposits,
       m.last_deposit_at, coalesce(m.basis, 'first') AS basis, n.value AS ident
FROM players_nodes n
LEFT JOIN LATERAL (
    SELECT x.mel_id, x.deposits, x.last_deposit_at, x.basis FROM players_main_mels x
    JOIN players_nodes k ON k.kind = 'mel' AND k.value = x.mel_id AND k.player_id = x.player_id
    WHERE x.player_id = n.player_id
) m ON true
LEFT JOIN LATERAL (
    SELECT l.mel_id FROM players_nodes k JOIN players_links l ON l.mel_id = k.value AND l.state = 'active'
    WHERE m.mel_id IS NULL AND k.player_id = n.player_id AND k.kind = 'mel'
    ORDER BY l.first_seen, l.link_id LIMIT 1
) f ON true
WHERE n.kind = 'tg';

CREATE OR REPLACE VIEW players_v_user_chats AS SELECT chat_no, tg_id, account_id, added_at FROM players_user_chats;

-- For reference only: the chats of all users of the player.
CREATE OR REPLACE VIEW players_v_player_chats AS
SELECT n.player_id, c.chat_no, c.tg_id, c.account_id
FROM players_user_chats c JOIN players_nodes n ON n.kind = 'tg' AND n.value = c.tg_id::text;
