-- orders: the SUP groups of a kassa come from rm_v_sup_kassas - a group sup may have several kassas (D-RM-34).
-- plpgsql: the view of role_manager is looked up when called (its migrations run after these).
CREATE OR REPLACE FUNCTION orders_cassa_sup(p_cassa int) RETURNS text LANGUAGE plpgsql STABLE AS $$
BEGIN
    RETURN (SELECT string_agg(DISTINCT s.group_tg_id::text, ', ')
              FROM rm_v_sup_kassas s JOIN rm_v_groups g ON g.group_tg_id = s.group_tg_id
             WHERE g.role = 'sup' AND orders_cassa_key(s.kassa) IN
                   (SELECT n.key FROM orders_cassa_names n WHERE n.cassa_id = p_cassa));
END $$;
