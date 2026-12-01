-- orders: cashiers are those who issue requisites in a DOP group (D-ORDERS-10, customer 2026-11-25).
--   * a requisite is issued when the platform bot answers a message by «Реквизиты успешно отправлены …»: the
--     sender of the answered message is the cashier of the kassa of that group (knowledge/cashiers.md §3);
--   * «Тип пользователя» of the cards (USER, TRUSTED, NEW, CASHIER, ADMIN) is a status of another system and
--     means nothing to Autocash: it is no longer read;
--   * writing in a group of a kassa no longer makes anyone staff (orders_kassa_senders stays a statistic).

-- One issued requisite: the answer of the bot is the key, so a page read again or a live copy adds nothing.
CREATE TABLE orders_requisites (
    chat_id     bigint      NOT NULL,           -- the DOP group (chat_id as Telegram gives it)
    msg_id      bigint      NOT NULL,           -- the answer of the bot «Реквизиты успешно отправлены …»
    cashier_tg  bigint      NOT NULL,           -- the sender of the answered message
    cashier_msg bigint      NOT NULL,           -- the message with the requisite
    player_tg   bigint,                         -- «пользователю ID <TGID>» of the answer
    issued_at   timestamptz NOT NULL,
    source      text        NOT NULL,           -- ss, live
    PRIMARY KEY (chat_id, msg_id)
);
CREATE INDEX orders_requisites_cashier ON orders_requisites (cashier_tg);

-- The cashiers of every kassa: a person may be a cashier of several kassas (he issued requisites in their groups).
CREATE VIEW orders_kassa_cashiers AS
SELECT k.kassa, r.chat_id, r.cashier_tg AS tg_id, count(*) AS issued, min(r.issued_at) AS first_at,
       max(r.issued_at) AS last_at
FROM orders_requisites r LEFT JOIN orders_kassas k ON k.chat_id = r.chat_id
GROUP BY k.kassa, r.chat_id, r.cashier_tg;

-- p_issues: [{msg, cashier, cashier_msg, player, date}]; returns how many were new.
CREATE FUNCTION orders_add_requisites(p_chat bigint, p_issues jsonb, p_source text) RETURNS int
LANGUAGE sql AS $$
    WITH ins AS (
        INSERT INTO orders_requisites (chat_id, msg_id, cashier_tg, cashier_msg, player_tg, issued_at, source)
        SELECT p_chat, (x->>'msg')::bigint, (x->>'cashier')::bigint, (x->>'cashier_msg')::bigint,
               (x->>'player')::bigint, (x->>'date')::timestamptz, p_source
        FROM jsonb_array_elements(coalesce(p_issues, '[]')) x
        WHERE (x->>'cashier') IS NOT NULL AND (x->>'date') IS NOT NULL
        ON CONFLICT (chat_id, msg_id) DO NOTHING
        RETURNING 1
    )
    SELECT count(*)::int FROM ins
$$;

DROP FUNCTION IF EXISTS orders_settle_cards(text, text[], bigint[]);

-- ---- users and players from the cards (D-ORDERS-4, D-ORDERS-5, D-ORDERS-10) ---------------------------------
--   * cashiers: those who issued a requisite (orders_requisites) and have no other role: role casher in rm_users
--     if they have no role or guest/player; support, manager, admin, dev are never changed;
--   * players: the users of the cards changed since the last run of p_source, not staff: role player if they
--     are not in rm_users or are guests;
--   * pairs TGID - MelID of those cards go to players_links: active when the user is not staff, staff when he is
--     (casher, support, manager, admin, dev, a bot or an account of the pool): staff pairs join nothing;
--   * names and usernames of the cards go to players_names.
-- p_exclude: the bots and the accounts of the pool: never users of a kassa.
-- Returns {roles: {tg: role} changed, demoted: [tg] (player -> casher: their active links must become staff),
-- links: n, names: n, cashiers: n}.
CREATE FUNCTION orders_settle_cards(p_source text, p_exclude bigint[])
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    v_since   timestamptz;
    v_now     timestamptz := now();
    v_cash    bigint[];
    v_roles   jsonb := '{}';
    v_demoted bigint[] := '{}';
    v_links   int := 0;
    v_names   int := 0;
    v_players jsonb;
BEGIN
    INSERT INTO orders_settle (source) VALUES (p_source) ON CONFLICT (source) DO NOTHING;
    SELECT settled_at INTO v_since FROM orders_settle WHERE source = p_source FOR UPDATE;
    v_since := coalesce(v_since, '-infinity');
    SELECT array_agg(DISTINCT cashier_tg) INTO v_cash FROM orders_requisites
    WHERE NOT (cashier_tg = ANY(p_exclude)) AND cashier_tg NOT IN (SELECT account_id FROM accounts);
    v_cash := coalesce(v_cash, '{}');

    IF to_regclass('rm_users') IS NOT NULL THEN
        WITH cand AS (
            SELECT x.tg_id, u.role AS before FROM unnest(v_cash) x(tg_id) LEFT JOIN rm_users u ON u.tg_id = x.tg_id
            WHERE u.tg_id IS NULL OR u.role IN ('guest', 'player')
        ), done AS (
            INSERT INTO rm_users (tg_id, role, source) SELECT tg_id, 'casher', 'requisites' FROM cand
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
                UNION ALL
                SELECT tg_id, fields, message_date FROM orders_withdrawals WHERE tg_id IS NOT NULL AND updated_at > v_since
            ) a
            WHERE NOT (tg_id = ANY(v_cash)) AND NOT (tg_id = ANY(p_exclude))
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
               min(message_date) AS first_seen, max(message_date) AS last_seen, count(*) AS n
        FROM (SELECT tg_id, mel_id, 'dep' AS kind, chat_id, msg_id, message_date FROM orders_deposit_messages
              WHERE tg_id IS NOT NULL AND mel_id IS NOT NULL AND updated_at > v_since
              UNION ALL
              SELECT tg_id, mel_id, 'ww', chat_id, msg_id, message_date FROM orders_withdrawals
              WHERE tg_id IS NOT NULL AND mel_id IS NOT NULL AND updated_at > v_since) a
        GROUP BY tg_id, mel_id
    ), ins AS (
        INSERT INTO players_links (tg_id, mel_id, state, source, ref, first_seen, last_seen, seen_count)
        SELECT p.tg_id, p.mel_id,
               CASE WHEN p.tg_id = ANY(v_cash) OR p.tg_id = ANY(p_exclude)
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
                              'cashiers', cardinality(v_cash));
END $$;
