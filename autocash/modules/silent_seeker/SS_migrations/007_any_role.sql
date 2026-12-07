-- SS (customer, 2026-12-02, D-SS-11): /scan reads groups of any role but `other`.
--   * ss_chats.role: any group role (dop / ww: cards into orders; the rest: every message into the core pipeline
--     as history, source backfill). The check (dop, ww) is dropped.
--   * ss_apply_page: only a dop / ww chat is a kassa (orders_kassas); the rest is as in 006.

DO $$
DECLARE
    n text;
BEGIN
    FOR n IN SELECT conname FROM pg_constraint
              WHERE conrelid = 'ss_chats'::regclass AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%role%'
    LOOP
        EXECUTE format('ALTER TABLE ss_chats DROP CONSTRAINT %I', n);
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION ss_apply_page(p_run bigint, p_chat bigint, p_account bigint, p_last bigint, p_seen int,
                              p_done boolean, p_cards jsonb, p_senders jsonb, p_issues jsonb,
                              p_dfrom timestamptz DEFAULT NULL, p_dto timestamptz DEFAULT NULL,
                              p_back boolean DEFAULT false)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    c      jsonb;
    f      jsonb;
    v_dep  int := 0;
    v_ww   int := 0;
    v_req  int;
    v_min  timestamptz;
    v_max  timestamptz;
BEGIN
    FOR c IN SELECT * FROM jsonb_array_elements(coalesce(p_cards, '[]')) LOOP
        f := orders_take_card(p_chat, (c->>'msg')::bigint, (c->>'sender')::bigint, (c->>'reply')::bigint,
                              (c->>'date')::timestamptz, (c->>'edit')::timestamptz, c->>'media', c->>'file',
                              c->>'text', 'ss', NULL);
        CONTINUE WHEN f IS NULL;
        IF f->>'kind' = 'withdrawal' THEN
            v_ww := v_ww + 1;
        ELSE
            v_dep := v_dep + 1;
        END IF;
        v_min := least(v_min, (c->>'date')::timestamptz);
        v_max := greatest(v_max, (c->>'date')::timestamptz);
    END LOOP;
    v_req := orders_add_requisites(p_chat, p_issues, 'ss');
    INSERT INTO orders_kassas AS h (chat_id, title, kassa, role, cards, first_at, last_at)
    SELECT p_chat, s.title, orders_kassa_name(s.title), s.role, v_dep + v_ww, v_min, v_max
    FROM ss_chats s WHERE s.chat_id = p_chat AND s.role IN ('dop', 'ww')
    ON CONFLICT (chat_id) DO UPDATE SET title = coalesce(nullif(EXCLUDED.title, ''), h.title),
        kassa = coalesce(h.kassa, EXCLUDED.kassa), role = coalesce(h.role, EXCLUDED.role),
        cards = h.cards + EXCLUDED.cards, first_at = coalesce(least(h.first_at, EXCLUDED.first_at), h.first_at),
        last_at = coalesce(greatest(h.last_at, EXCLUDED.last_at), h.last_at);
    INSERT INTO orders_kassa_senders AS k (chat_id, tg_id, messages, first_at, last_at)
    SELECT p_chat, (x->>'tg')::bigint, (x->>'n')::bigint, (x->>'first')::timestamptz, (x->>'last')::timestamptz
    FROM jsonb_array_elements(coalesce(p_senders, '[]')) x
    ON CONFLICT (chat_id, tg_id) DO UPDATE SET messages = k.messages + EXCLUDED.messages,
        first_at = least(k.first_at, EXCLUDED.first_at), last_at = greatest(k.last_at, EXCLUDED.last_at);
    IF p_back THEN
        UPDATE ss_chats SET back_msg_id = CASE WHEN p_done THEN 0 ELSE greatest(back_msg_id, p_last) END,
            account_id = p_account, messages = messages + p_seen, cards = cards + v_dep + v_ww,
            deposits = deposits + v_dep, withdrawals = withdrawals + v_ww, errors = 0, last_error = NULL,
            back_from = CASE WHEN p_done THEN NULL ELSE coalesce(back_from, p_dfrom) END,
            covered_from = CASE WHEN p_done THEN least(covered_from, coalesce(back_from, p_dfrom)) ELSE covered_from END,
            older_from = CASE WHEN p_done THEN NULL ELSE older_from END,
            state = CASE WHEN p_done THEN 'done' ELSE 'scan' END,
            done_at = CASE WHEN p_done THEN now() ELSE done_at END, updated_at = now()
        WHERE chat_id = p_chat;
    ELSE
        UPDATE ss_chats SET last_msg_id = greatest(last_msg_id, p_last), account_id = p_account,
            messages = messages + p_seen, cards = cards + v_dep + v_ww, deposits = deposits + v_dep,
            withdrawals = withdrawals + v_ww, errors = 0, last_error = NULL,
            covered_from = least(covered_from, p_dfrom), covered_to = greatest(covered_to, p_dto),
            state = CASE WHEN p_done THEN 'done' ELSE 'scan' END,
            done_at = CASE WHEN p_done THEN now() ELSE done_at END, updated_at = now()
        WHERE chat_id = p_chat;
    END IF;
    UPDATE ss_runs SET pages = pages + 1, messages = messages + p_seen, cards = cards + v_dep + v_ww,
        updated_at = now()
    WHERE run_id = p_run;
    RETURN jsonb_build_object('cards', v_dep + v_ww, 'deposits', v_dep, 'withdrawals', v_ww, 'requisites', v_req);
END $$;
