-- RM (customer 2026-12-23, D-RM-35): the group role `cbc_design` - the group where the designers post the pictures of
-- «Актуал матч» as files (CBC_design.py). Not read by the core (policy presence): CBC takes the files itself.
INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('cbc_design', 'group', 'CBC Design', 'presence', 24)
ON CONFLICT (code) DO NOTHING;

-- The group «Content MK l Design» gets the role. Only in the base that knows this chat (the live one; a new base,
-- tests: nothing). A group with another role keeps it.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM chat_membership WHERE chat_id IN (-5076808339, -1005076808339)) THEN
        RETURN;
    END IF;
    WITH before AS (
        SELECT (SELECT role FROM rm_groups WHERE group_tg_id = 5076808339) AS role
    ),
    added AS (
        INSERT INTO rm_groups (group_tg_id, title, role) VALUES (5076808339, 'Content MK l Design', 'cbc_design')
        ON CONFLICT (group_tg_id) DO UPDATE SET role = 'cbc_design', updated_at = now()
        WHERE rm_groups.role IS NULL OR rm_groups.role = 'other'
        RETURNING group_tg_id
    )
    INSERT INTO rm_history (author, entity, tg_id, before, after)
    SELECT NULL, 'group', a.group_tg_id, COALESCE(b.role, 'other'), 'cbc_design' FROM added a CROSS JOIN before b;
END $$;
