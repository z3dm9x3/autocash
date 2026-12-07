-- RM (customer, 2026-12-01, D-RM-22): Polygon.
--   polygon        - a group role: the requisite groups of Polygon; read as dop (cards, SS scan, TS proofs).
--   casher_polygon - a user role: a cashier of Polygon. Personnel like casher, but his TGID - MelID pairs are
--                    active links of players (casher: staff links). Given by orders to a person who is not
--                    personnel and gives a requisite in a group of Polygon, PlayerID or not.
-- Data (once, by hand of the customer): the groups of Polygon get the role polygon; the people who gave
-- requisites only in groups of Polygon get casher_polygon; the staff of Polygon get manager / support.
-- The links of the new casher_polygon that were staff become active through players (periodic).

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES
    ('casher_polygon', 'user', 'Casher Polygon', NULL, 3),
    ('polygon', 'group', 'Polygon', 'full', 11)
ON CONFLICT (code) DO NOTHING;

DO $$
DECLARE
    poly bigint[];
BEGIN
    IF to_regclass('orders_kassas') IS NULL THEN
        RETURN;
    END IF;
    SELECT coalesce(array_agg(chat_id), '{}') INTO poly FROM orders_kassas
     WHERE title ~* '(полигон|polygon)' OR kassa ~* '(полигон|polygon)';
    IF cardinality(poly) = 0 THEN
        RETURN;  -- a base without the kassas of Polygon (a new one, tests): nothing to do by hand
    END IF;

    -- The groups: role polygon (rm_groups keeps the bare id: no minus, no 100).
    WITH g AS (
        SELECT k.chat_id, k.title,
               CASE WHEN k.chat_id < -1000000000000 THEN -k.chat_id - 1000000000000 ELSE -k.chat_id END AS bare
          FROM orders_kassas k WHERE k.chat_id = ANY (poly)
    )
    INSERT INTO rm_groups (group_tg_id, title, role)
    SELECT bare, title, 'polygon' FROM g
    ON CONFLICT (group_tg_id) DO UPDATE SET role = 'polygon';
    UPDATE orders_kassas SET role = 'polygon' WHERE chat_id = ANY (poly);

    -- The staff of Polygon (by their messages in the groups of Polygon).
    WITH s(tg_id, role) AS (VALUES
        (8222007408::bigint, 'manager'),   -- @general_polygon_mlb, the supervisor
        (8958001987, 'manager'),           -- @danil_mlb, ends the shifts
        (7973286850, 'support'),           -- @mlb_cash_supp, the coordinator
        (7854714712, 'support'),           -- @Lena_mlb, checks the payments
        (8901173139, 'support'),           -- @mbkassa_cash_support
        (8052249908, 'support')            -- @mbkasssa_support
    ), old AS (
        SELECT s.tg_id, s.role, u.role AS before FROM s LEFT JOIN rm_users u USING (tg_id)
         WHERE u.role IS DISTINCT FROM s.role AND coalesce(u.role, 'user') NOT IN ('admin', 'dev')
    ), up AS (
        INSERT INTO rm_users (tg_id, role, source) SELECT tg_id, role, 'manual' FROM old
        ON CONFLICT (tg_id) DO UPDATE SET role = EXCLUDED.role, updated_at = now()
        RETURNING tg_id
    )
    INSERT INTO rm_history (author, entity, tg_id, before, after)
    SELECT NULL, 'user', o.tg_id, o.before, o.role FROM old o JOIN up USING (tg_id);

    -- The cashiers of Polygon: requisites only in groups of Polygon, not personnel above casher.
    WITH c AS (
        SELECT q.cashier_tg AS tg_id FROM orders_requisites q
         WHERE q.cashier_tg IS NOT NULL
         GROUP BY q.cashier_tg
        HAVING bool_and(q.chat_id = ANY (poly))
    ), old AS (
        SELECT c.tg_id, u.role AS before FROM c LEFT JOIN rm_users u USING (tg_id)
         WHERE coalesce(u.role, 'user') IN ('user', 'user_vip', 'casher')
    ), up AS (
        INSERT INTO rm_users (tg_id, role, source) SELECT tg_id, 'casher_polygon', 'requisites' FROM old
        ON CONFLICT (tg_id) DO UPDATE SET role = 'casher_polygon', updated_at = now()
        RETURNING tg_id
    )
    INSERT INTO rm_history (author, entity, tg_id, before, after)
    SELECT NULL, 'user', o.tg_id, o.before, 'casher_polygon' FROM old o JOIN up USING (tg_id);
END $$;
