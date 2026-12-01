-- orders: the people of the cards are users, not players (D-RM-18, customer 2026-11-25).
--   * a card's TGID (field ID) is a person the system sees: absent from rm_users - written as `user`
--     (source cards); a user already there keeps his role. The registration happens once.
--   * his pair TGID - MelID (Номер счёта) goes to players_links: the PlayerID is the module players' business.
--   * a cashier (issued a requisite, D-ORDERS-10) gets the role casher only if he has no role or `user` and has no
--     active link (no PlayerID): a user with a PlayerID becomes staff only by hand (customer: «Только вручную,
--     это исключительный случай»). Such people are counted in `cashiers_skipped`.

DROP FUNCTION IF EXISTS orders_settle_cards(text, bigint[]);

-- Returns {roles: {tg: role} changed or added, users: n new, cashiers: n, cashiers_skipped: n, links: n, names: n}.
CREATE FUNCTION orders_settle_cards(p_source text, p_exclude bigint[])
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    v_since   timestamptz;
    v_now     timestamptz := now();
    v_cash    bigint[];
    v_skip    int := 0;
    v_roles   jsonb := '{}';
    v_users   jsonb := '{}';
    v_links   int := 0;
    v_names   int := 0;
BEGIN
    INSERT INTO orders_settle (source) VALUES (p_source) ON CONFLICT (source) DO NOTHING;
    SELECT settled_at INTO v_since FROM orders_settle WHERE source = p_source FOR UPDATE;
    v_since := coalesce(v_since, '-infinity');
    SELECT array_agg(DISTINCT cashier_tg) INTO v_cash FROM orders_requisites
    WHERE NOT (cashier_tg = ANY(p_exclude)) AND cashier_tg NOT IN (SELECT account_id FROM accounts);
    v_cash := coalesce(v_cash, '{}');

    IF to_regclass('rm_users') IS NOT NULL THEN
        -- Cashiers: no role or `user`, and no PlayerID.
        WITH cand AS (
            SELECT x.tg_id, u.role AS before FROM unnest(v_cash) x(tg_id) LEFT JOIN rm_users u ON u.tg_id = x.tg_id
            WHERE (u.tg_id IS NULL OR u.role = 'user')
              AND NOT EXISTS (SELECT 1 FROM players_links l WHERE l.tg_id = x.tg_id AND l.state = 'active')
        ), done AS (
            INSERT INTO rm_users (tg_id, role, source) SELECT tg_id, 'casher', 'requisites' FROM cand
            ON CONFLICT (tg_id) DO UPDATE SET role = 'casher', updated_at = now()
            RETURNING tg_id
        ), hist AS (
            INSERT INTO rm_history (author, entity, tg_id, before, after)
            SELECT NULL, 'user', c.tg_id, c.before, 'casher' FROM cand c JOIN done USING (tg_id)
            RETURNING tg_id
        )
        SELECT coalesce(jsonb_object_agg(c.tg_id::text, 'casher'), '{}') INTO v_roles FROM cand c;

        SELECT count(*) INTO v_skip FROM unnest(v_cash) x(tg_id) JOIN rm_users u ON u.tg_id = x.tg_id
        WHERE u.role = 'user' AND EXISTS (SELECT 1 FROM players_links l WHERE l.tg_id = x.tg_id AND l.state = 'active');

        -- Users: the people of the cards changed since the last settle who are not in rm_users yet.
        WITH people AS (
            SELECT DISTINCT ON (tg_id) tg_id, fields->>'username' AS username FROM (
                SELECT tg_id, fields, message_date FROM orders_deposit_messages
                WHERE tg_id IS NOT NULL AND updated_at > v_since
                UNION ALL
                SELECT tg_id, fields, message_date FROM orders_withdrawals WHERE tg_id IS NOT NULL AND updated_at > v_since
            ) a
            WHERE tg_id > 0 AND NOT (tg_id = ANY(p_exclude)) AND tg_id NOT IN (SELECT account_id FROM accounts)
            ORDER BY tg_id, message_date DESC
        ), done AS (
            INSERT INTO rm_users (tg_id, role, source, username)
            SELECT tg_id, 'user', 'cards', nullif(ltrim(username, '@'), '') FROM people
            ON CONFLICT (tg_id) DO NOTHING
            RETURNING tg_id
        ), hist AS (
            INSERT INTO rm_history (author, entity, tg_id, before, after)
            SELECT NULL, 'user', tg_id, NULL, 'user' FROM done
            RETURNING tg_id
        )
        SELECT coalesce(jsonb_object_agg(tg_id::text, 'user'), '{}') INTO v_users FROM done;
        v_roles := v_roles || v_users;
    END IF;

    -- Pairs: active unless the TGID is staff (a role of the personnel, a bot, an account of the pool).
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
               CASE WHEN p.tg_id = ANY(p_exclude) OR coalesce(u.role, 'user') <> 'user' THEN 'staff' ELSE 'active' END,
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
    RETURN jsonb_build_object('roles', v_roles, 'users', (SELECT count(*) FROM jsonb_object_keys(v_users)),
                              'cashiers', cardinality(v_cash),
                              'cashiers_skipped', v_skip, 'links', v_links, 'names', v_names);
END $$;
