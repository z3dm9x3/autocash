-- Writes of other modules into the users of Role Manager go only through these functions (TZ-14, D-ARCH-1).

-- A person seen by another module (a card of orders, …): written once as `user` with its source; the history row with
-- it. true: written now; false: the person is in the base already (nothing changes).
CREATE OR REPLACE FUNCTION rm_register_user(p_tg bigint, p_source text, p_username text DEFAULT NULL)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE added bigint;
BEGIN
    INSERT INTO rm_users (tg_id, role, source, username) VALUES (p_tg, 'user', p_source, p_username)
    ON CONFLICT (tg_id) DO NOTHING RETURNING tg_id INTO added;
    IF added IS NULL THEN
        RETURN false;
    END IF;
    INSERT INTO rm_history (author, entity, tg_id, before, after) VALUES (NULL, 'user', p_tg, NULL, 'user');
    RETURN true;
END $$;

-- An automatic role (orders: the cashier who issued a requisite): set only when the person has no role or one of
-- `p_from`; the row is locked, the history written. Returns the role before ('' - the person was new), or NULL when
-- the role was not changed.
CREATE OR REPLACE FUNCTION rm_auto_role(p_tg bigint, p_role text, p_source text, p_from text[])
RETURNS text LANGUAGE plpgsql AS $$
DECLARE prev text;
BEGIN
    SELECT role INTO prev FROM rm_users WHERE tg_id = p_tg FOR UPDATE;
    IF FOUND AND NOT (prev = ANY (p_from)) THEN
        RETURN NULL;
    END IF;
    INSERT INTO rm_users (tg_id, role, source) VALUES (p_tg, p_role, p_source)
    ON CONFLICT (tg_id) DO UPDATE SET role = p_role, updated_at = now();
    INSERT INTO rm_history (author, entity, tg_id, before, after) VALUES (NULL, 'user', p_tg, prev, p_role);
    RETURN coalesce(prev, '');
END $$;
