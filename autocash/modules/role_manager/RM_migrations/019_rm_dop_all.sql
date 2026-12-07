-- RM (customer 2026-12-04, D-RM-26): every DOP group of a kassa (orders_kassas.role = dop, by the title) that has no
-- role and has an account of the pool in it gets the role dop - its cards are read live (the deposits of 67 kassas
-- were not found by Autosup: their groups were not read). Once, by the data of the base; a new base, tests: nothing.
DO $$
BEGIN
    IF to_regclass('orders_kassas') IS NULL OR to_regclass('chat_membership') IS NULL THEN
        RETURN;
    END IF;
    WITH g AS (
        SELECT DISTINCT CASE WHEN k.chat_id < -1000000000000 THEN -k.chat_id - 1000000000000 ELSE -k.chat_id END AS bare,
               k.title
          FROM orders_kassas k
         WHERE k.role = 'dop' AND EXISTS (SELECT 1 FROM chat_membership m WHERE m.chat_id = k.chat_id)
    ), added AS (
        INSERT INTO rm_groups (group_tg_id, title, role)
        SELECT bare, title, 'dop' FROM g
        ON CONFLICT (group_tg_id) DO UPDATE SET role = 'dop', updated_at = now()
        WHERE rm_groups.role IS NULL OR rm_groups.role = 'other'
        RETURNING group_tg_id
    )
    INSERT INTO rm_history (author, entity, tg_id, before, after)
    SELECT NULL, 'group', group_tg_id, 'other', 'dop' FROM added;
END $$;
