-- SS: the requisites issued in the DOP groups go to orders (orders 004, D-ORDERS-10): their senders are the
-- cashiers of the kassa. The page brings them as p_issues.

DROP FUNCTION IF EXISTS ss_apply_page(bigint, bigint, bigint, bigint, int, boolean, jsonb, jsonb);

-- p_cards: [{msg, sender, reply, date, edit, media, file, text}] (already filtered: the platform bot, not
-- forwarded, a card header); p_senders: [{tg, n, first, last}] - people (not the bots, not anonymous) who wrote on
-- the page; p_issues: [{msg, cashier, cashier_msg, player, date}] - answers of the bot «Реквизиты успешно
-- отправлены …» and the senders of the answered messages. One short transaction; a page read again changes
-- nothing but the counters of the senders.
CREATE FUNCTION ss_apply_page(p_run bigint, p_chat bigint, p_account bigint, p_last bigint, p_seen int,
                              p_done boolean, p_cards jsonb, p_senders jsonb, p_issues jsonb)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    c      jsonb;
    f      jsonb;
    v_ids  bigint[] := '{}';
    v_dep  int := 0;
    v_ww   int := 0;
    v_req  int;
    v_min  timestamptz;
    v_max  timestamptz;
BEGIN
    FOR c IN SELECT * FROM jsonb_array_elements(coalesce(p_cards, '[]')) LOOP
        f := orders_apply(p_chat, (c->>'msg')::bigint, (c->>'sender')::bigint, (c->>'reply')::bigint,
                          (c->>'date')::timestamptz, (c->>'edit')::timestamptz, c->>'media', c->>'text', 'ss', NULL);
        CONTINUE WHEN f IS NULL;
        IF f->>'kind' = 'withdrawal' THEN
            v_ww := v_ww + 1;
        ELSE
            v_dep := v_dep + 1;
            PERFORM orders_set_file(p_chat, (c->>'msg')::bigint, c->>'media', c->>'file');
            IF f ? 'deposit_id' THEN
                v_ids := v_ids || (f->>'deposit_id')::bigint;
            END IF;
        END IF;
        v_min := least(v_min, (c->>'date')::timestamptz);
        v_max := greatest(v_max, (c->>'date')::timestamptz);
    END LOOP;
    PERFORM orders_deposit_recompute(d), orders_deposit_files(d) FROM (SELECT DISTINCT unnest(v_ids) AS d) s;
    v_req := orders_add_requisites(p_chat, p_issues, 'ss');
    -- The kassa: /dev dep and /dev ww show its title.
    INSERT INTO orders_kassas AS h (chat_id, title, kassa, role, cards, first_at, last_at)
    SELECT p_chat, s.title, orders_kassa_name(s.title), s.role, v_dep + v_ww, v_min, v_max
    FROM ss_chats s WHERE s.chat_id = p_chat
    ON CONFLICT (chat_id) DO UPDATE SET title = coalesce(nullif(EXCLUDED.title, ''), h.title),
        kassa = coalesce(h.kassa, EXCLUDED.kassa), role = coalesce(h.role, EXCLUDED.role),
        cards = h.cards + EXCLUDED.cards, first_at = coalesce(least(h.first_at, EXCLUDED.first_at), h.first_at),
        last_at = coalesce(greatest(h.last_at, EXCLUDED.last_at), h.last_at);
    INSERT INTO orders_kassa_senders AS k (chat_id, tg_id, messages, first_at, last_at)
    SELECT p_chat, (x->>'tg')::bigint, (x->>'n')::bigint, (x->>'first')::timestamptz, (x->>'last')::timestamptz
    FROM jsonb_array_elements(coalesce(p_senders, '[]')) x
    ON CONFLICT (chat_id, tg_id) DO UPDATE SET messages = k.messages + EXCLUDED.messages,
        first_at = least(k.first_at, EXCLUDED.first_at), last_at = greatest(k.last_at, EXCLUDED.last_at);
    UPDATE ss_chats SET last_msg_id = greatest(last_msg_id, p_last), account_id = p_account,
        messages = messages + p_seen, cards = cards + v_dep + v_ww, deposits = deposits + v_dep,
        withdrawals = withdrawals + v_ww, errors = 0, last_error = NULL,
        state = CASE WHEN p_done THEN 'done' ELSE 'scan' END,
        done_at = CASE WHEN p_done THEN now() ELSE done_at END, updated_at = now()
    WHERE chat_id = p_chat;
    UPDATE ss_runs SET pages = pages + 1, messages = messages + p_seen, cards = cards + v_dep + v_ww,
        updated_at = now()
    WHERE run_id = p_run;
    RETURN jsonb_build_object('cards', v_dep + v_ww, 'deposits', v_dep, 'withdrawals', v_ww, 'requisites', v_req);
END $$;
