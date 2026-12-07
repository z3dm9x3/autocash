-- SS: the coverage of each chat and the check of the borders (D-SS-10, SS_check.py).
--
-- A chat is read in one piece, so what was read is a stretch of dates: covered_from .. covered_to. The dates do
-- not depend on the account that read it (the ids of a basic group are the account's own, the dates are not).
-- A gap can only be at the ends: before covered_from (an account that sees an older history joined the pool) or
-- after covered_to (the scan did not run). No card is looked at twice.
--   covered_from  the date of the oldest message read (NULL: not known yet, the first check sets it)
--   covered_to    the date of the newest message read
--   checked_at    the last daily check of this chat
--   older_from    the check found messages older than covered_from, the date of the oldest of them
--   older_account the account that sees them (a hint: any member is tried, an account may be gone)
--   back_msg_id   progress of the reading back (kind 'back' of a run), apart from last_msg_id
--   back_from     the oldest date the reading back has read so far; when it is done covered_from becomes it
-- A run has a kind: 'scan' (forward, /ss scan) or 'back' (reading the older stretches found by the check) and may
-- be limited to roles (/ss scan dop). The role of a chat is not limited to dop / ww any more.

ALTER TABLE ss_runs ADD COLUMN kind text NOT NULL DEFAULT 'scan' CHECK (kind IN ('scan', 'back')),
                    ADD COLUMN roles text[];

ALTER TABLE ss_chats DROP CONSTRAINT IF EXISTS ss_chats_role_check;
ALTER TABLE ss_chats ADD COLUMN covered_from timestamptz,
                     ADD COLUMN covered_to timestamptz,
                     ADD COLUMN checked_at timestamptz,
                     ADD COLUMN older_from timestamptz,
                     ADD COLUMN older_account bigint,
                     ADD COLUMN back_msg_id bigint NOT NULL DEFAULT 0,
                     ADD COLUMN back_from timestamptz;

-- Chats read before this migration: the end of the stretch is the end of their scan; the beginning (covered_from) is
-- not known and is NOT guessed: the first check of each chat sets it exactly (the account that read the chat asks for
-- its oldest message), so nothing is taken for older than it is.
UPDATE ss_chats SET covered_to = done_at WHERE state = 'done';

-- The daily check of the borders: one row per day (checks run once a day, and are skipped when a scan is running).
CREATE TABLE ss_checks (
    check_id    bigserial   PRIMARY KEY,
    state       text        NOT NULL DEFAULT 'running' CHECK (state IN ('running', 'done', 'skipped')),
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    accounts    int         NOT NULL DEFAULT 0,
    chats       int         NOT NULL DEFAULT 0,   -- chats checked (by any account)
    probes      int         NOT NULL DEFAULT 0,   -- requests made
    found       int         NOT NULL DEFAULT 0,   -- chats where messages older than the border were found
    errors      int         NOT NULL DEFAULT 0,
    note        text
);

-- One page: as before plus the dates of the page (the coverage) and p_back (the page of a reading back: its own
-- progress back_msg_id, the forward progress last_msg_id is not touched; done: the older stretch is read).
DROP FUNCTION IF EXISTS ss_apply_page(bigint, bigint, bigint, bigint, int, boolean, jsonb, jsonb, jsonb);
CREATE FUNCTION ss_apply_page(p_run bigint, p_chat bigint, p_account bigint, p_last bigint, p_seen int,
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
