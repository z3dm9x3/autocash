-- RM (customer 2026-12-03, by hand, once): the DOP groups of the account Alex Support active in the last 2 weeks that
-- had no role get the role dop - so Autocash reads their cards live. MONGI DOP became a supergroup (a new id) and lost
-- its role: no card of MONGI came in since 02.12 16:28.
--   -1005620845616 MONGI DOP;  -1005806775384 Sprint Pay PRESET DOP.
-- rm_groups keeps the bare id: no minus, no 100. A group that has a role already keeps it. Only in the base that knows
-- these chats (the live one; a new base, tests: nothing).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM sources WHERE chat_id IN (-1005620845616, -1005806775384)) THEN
        RETURN;
    END IF;
    WITH g(bare, title) AS (VALUES (5620845616::bigint, 'MONGI DOP'), (5806775384::bigint, 'Sprint Pay PRESET DOP')),
    added AS (
        INSERT INTO rm_groups (group_tg_id, title, role)
        SELECT bare, title, 'dop' FROM g
        ON CONFLICT (group_tg_id) DO UPDATE SET role = 'dop', updated_at = now()
        WHERE rm_groups.role IS NULL OR rm_groups.role = 'other'
        RETURNING group_tg_id
    )
    INSERT INTO rm_history (author, entity, tg_id, before, after)
    SELECT NULL, 'group', group_tg_id, 'other', 'dop' FROM added;
END $$;
