-- orders: Autocash is independent of Cash Monitor Dev (D-INDEP-1). Cash Monitor Dev is the old model; its
-- database is never read. Orders come only from Telegram (Silent Seeker reads the history, D-SS-*).
--   * the scan of the archive (orders_history_step, through dblink) is dropped;
--   * the groups of the kassas and the people who write in them are kept under neutral names: they are filled
--     from Telegram now (orders_kassas, orders_kassa_senders);
--   * the mark "cards settled up to" of each reader: orders_settle (was orders_history).

DROP FUNCTION IF EXISTS orders_history_step(text, text, int, bigint[], boolean, int, int);

ALTER TABLE orders_history_chats RENAME TO orders_kassas;
ALTER TABLE orders_history_senders RENAME TO orders_kassa_senders;

CREATE TABLE orders_settle (
    source     text        PRIMARY KEY,         -- who wrote the cards: ss (Silent Seeker), live ...
    settled_at timestamptz                      -- users and pairs taken up to this updated_at of the cards
);
INSERT INTO orders_settle (source, settled_at)
SELECT source, settled_at FROM orders_history WHERE source <> 'cash_monitor';
DROP TABLE orders_history;

-- The cards stored by the scan of the archive, if any: kept as cards, the source says where they came from.
UPDATE orders_deposit_messages SET source = 'archive' WHERE source = 'history';
UPDATE orders_withdrawals SET source = 'archive' WHERE source = 'history';

DROP FUNCTION IF EXISTS orders_history_settle(text, text[], bigint[]);

-- ---- users and players from the cards (D-ORDERS-4, D-ORDERS-5) ------------------------------------------------
-- For the cards changed since the last run of p_source:
--   * staff: people who wrote in a group of a kassa (orders_kassa_senders), and card users of a staff type
--     (CASHIER, ADMIN): role casher in rm_users, if they have no role or guest/player; support, manager, admin,
--     dev are never changed;
--   * players: the other card users: role player, if they are not in rm_users or are guests;
--   * pairs TGID - MelID of the cards go to players_links: active for players, staff for staff (they join
--     nothing); the module joins them into players (players_store.heal);
--   * names and usernames of the cards go to players_names.
-- p_exclude: the bots and the accounts of the pool: never users of a kassa.
-- Returns {roles: {tg: role} changed, demoted: [tg] (player -> casher: their active links must become staff),
-- links: n, names: n, staff: n}.
CREATE FUNCTION orders_settle_cards(p_source text, p_staff_types text[], p_exclude bigint[])
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    v_since   timestamptz;
    v_now     timestamptz := now();
    v_staff   bigint[];
    v_roles   jsonb := '{}';
    v_demoted bigint[] := '{}';
    v_links   int := 0;
    v_names   int := 0;
    v_players jsonb;
BEGIN
    INSERT INTO orders_settle (source) VALUES (p_source) ON CONFLICT (source) DO NOTHING;
    SELECT settled_at INTO v_since FROM orders_settle WHERE source = p_source FOR UPDATE;
    v_since := coalesce(v_since, '-infinity');
    SELECT array_agg(DISTINCT tg_id) INTO v_staff FROM (
        SELECT s.tg_id FROM orders_kassa_senders s JOIN orders_kassas c ON c.chat_id = s.chat_id AND c.cards > 0
        UNION
        SELECT tg_id FROM orders_deposit_messages
        WHERE tg_id IS NOT NULL AND coalesce(fields->>'user_type', '') = ANY(p_staff_types)) x
    WHERE NOT (tg_id = ANY(p_exclude)) AND tg_id NOT IN (SELECT account_id FROM accounts);
    v_staff := coalesce(v_staff, '{}');

    IF to_regclass('rm_users') IS NOT NULL THEN
        WITH cand AS (
            SELECT x.tg_id, u.role AS before FROM unnest(v_staff) x(tg_id) LEFT JOIN rm_users u ON u.tg_id = x.tg_id
            WHERE u.tg_id IS NULL OR u.role IN ('guest', 'player')
        ), done AS (
            INSERT INTO rm_users (tg_id, role, source) SELECT tg_id, 'casher', 'cards' FROM cand
            ON CONFLICT (tg_id) DO UPDATE SET role = 'casher', updated_at = now()
            RETURNING tg_id
        ), hist AS (
            INSERT INTO rm_history (author, entity, tg_id, before, after)
            SELECT NULL, 'user', c.tg_id, c.before, 'casher' FROM cand c JOIN done USING (tg_id)
            RETURNING tg_id
        )
        SELECT coalesce(jsonb_object_agg(c.tg_id::text, 'casher'), '{}'),
               coalesce(array_agg(c.tg_id) FILTER (WHERE c.before = 'player'), '{}')
        INTO v_roles, v_demoted FROM cand c;

        WITH users AS (
            SELECT DISTINCT ON (tg_id) tg_id, fields->>'username' AS username FROM (
                SELECT tg_id, fields, message_date FROM orders_deposit_messages
                WHERE tg_id IS NOT NULL AND updated_at > v_since
                  AND NOT coalesce(fields->>'user_type', '') = ANY(p_staff_types)
                UNION ALL
                SELECT tg_id, fields, message_date FROM orders_withdrawals WHERE tg_id IS NOT NULL AND updated_at > v_since
            ) a
            WHERE NOT (tg_id = ANY(v_staff)) AND NOT (tg_id = ANY(p_exclude))
            ORDER BY tg_id, message_date DESC
        ), cand AS (
            SELECT p.tg_id, p.username, u.role AS before FROM users p LEFT JOIN rm_users u ON u.tg_id = p.tg_id
            WHERE u.tg_id IS NULL OR u.role = 'guest'
        ), done AS (
            INSERT INTO rm_users (tg_id, role, source, username) SELECT tg_id, 'player', 'cards', username FROM cand
            ON CONFLICT (tg_id) DO UPDATE SET role = 'player', updated_at = now(),
                username = coalesce(rm_users.username, EXCLUDED.username)
            RETURNING tg_id
        ), hist AS (
            INSERT INTO rm_history (author, entity, tg_id, before, after)
            SELECT NULL, 'user', c.tg_id, c.before, 'player' FROM cand c JOIN done USING (tg_id)
            RETURNING tg_id
        )
        SELECT coalesce(jsonb_object_agg(c.tg_id::text, 'player'), '{}') INTO v_players FROM cand c;
        v_roles := v_roles || v_players;
    END IF;

    WITH pairs AS (
        SELECT tg_id, mel_id, min(kind) AS kind, min(chat_id::text || ':' || msg_id::text) AS ref,
               min(message_date) AS first_seen, max(message_date) AS last_seen, count(*) AS n,
               bool_or(coalesce(fields->>'user_type', '') = ANY(p_staff_types)) AS staff_type
        FROM (SELECT tg_id, mel_id, 'dep' AS kind, chat_id, msg_id, message_date, fields FROM orders_deposit_messages
              WHERE tg_id IS NOT NULL AND mel_id IS NOT NULL AND updated_at > v_since
              UNION ALL
              SELECT tg_id, mel_id, 'ww', chat_id, msg_id, message_date, fields FROM orders_withdrawals
              WHERE tg_id IS NOT NULL AND mel_id IS NOT NULL AND updated_at > v_since) a
        GROUP BY tg_id, mel_id
    ), ins AS (
        INSERT INTO players_links (tg_id, mel_id, state, source, ref, first_seen, last_seen, seen_count)
        SELECT p.tg_id, p.mel_id,
               CASE WHEN p.staff_type OR p.tg_id = ANY(v_staff) OR p.tg_id = ANY(p_exclude)
                         OR coalesce(u.role, 'guest') NOT IN ('guest', 'player') THEN 'staff' ELSE 'active' END,
               'cards:' || p.kind, p.ref, p.first_seen, p.last_seen, p.n
        FROM pairs p LEFT JOIN rm_users u ON u.tg_id = p.tg_id
        ON CONFLICT (tg_id, mel_id) DO NOTHING
        RETURNING 1
    )
    SELECT count(*) INTO v_links FROM ins;

    WITH ins AS (
        INSERT INTO players_names (tg_id, username, name, seen_at)
        SELECT tg_id, coalesce(fields->>'username', ''), coalesce(fields->>'name', ''), max(message_date)
        FROM (SELECT tg_id, fields, message_date FROM orders_deposit_messages
              WHERE tg_id IS NOT NULL AND fields ? 'name' AND updated_at > v_since
              UNION ALL
              SELECT tg_id, fields, message_date FROM orders_withdrawals
              WHERE tg_id IS NOT NULL AND fields ? 'name' AND updated_at > v_since) a
        GROUP BY 1, 2, 3
        ON CONFLICT DO NOTHING
        RETURNING 1
    )
    SELECT count(*) INTO v_names FROM ins;

    UPDATE orders_settle SET settled_at = v_now WHERE source = p_source;
    RETURN jsonb_build_object('roles', v_roles, 'demoted', to_jsonb(v_demoted), 'links', v_links, 'names', v_names,
                              'staff', cardinality(v_staff));
END $$;
