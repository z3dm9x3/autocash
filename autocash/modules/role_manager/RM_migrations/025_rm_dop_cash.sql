-- RM (customer 2026-12-09, by hand, once): the DOP groups of the kassas Pulpy, Gogen, Sigiz, Sportlive are named
-- "<Касса> CASH" (no "DOP" in the title), so D-RM-26 (019) did not find them by the title and their cards were not read:
-- the kassas had only their WW groups. They get the role dop. Pulpy CASH has the role dop already (it had no title) -
-- it gets its title.
--   -1002696189397 Pulpy CASH;  -1002581675423 Gogen Cash;  -1002402573779 Sigiz CASH;  -1002559834299 Sportlive CASH.
-- rm_groups keeps the bare id: no minus, no 100. A group with another role keeps it. Only in the base that knows these
-- chats (the live one; a new base, tests: nothing).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM sources
                    WHERE chat_id IN (-1002696189397, -1002581675423, -1002402573779, -1002559834299)) THEN
        RETURN;
    END IF;
    WITH g(bare, title) AS (VALUES (2696189397::bigint, 'Pulpy CASH'), (2581675423::bigint, 'Gogen Cash'),
                                   (2402573779::bigint, 'Sigiz CASH'), (2559834299::bigint, 'Sportlive CASH')),
    before AS (
        SELECT g.bare, r.role FROM g LEFT JOIN rm_groups r ON r.group_tg_id = g.bare
    ),
    added AS (
        INSERT INTO rm_groups (group_tg_id, title, role)
        SELECT bare, title, 'dop' FROM g
        ON CONFLICT (group_tg_id) DO UPDATE SET role = 'dop', title = COALESCE(rm_groups.title, EXCLUDED.title),
                                                updated_at = now()
        WHERE rm_groups.role IS NULL OR rm_groups.role IN ('other', 'dop')
        RETURNING group_tg_id
    )
    INSERT INTO rm_history (author, entity, tg_id, before, after)
    SELECT NULL, 'group', a.group_tg_id, COALESCE(b.role, 'other'), 'dop'
      FROM added a JOIN before b ON b.bare = a.group_tg_id
     WHERE b.role IS DISTINCT FROM 'dop';
END $$;
