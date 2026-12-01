-- SS: Silent Seeker - a manual, quiet scan of the history of the DOP and WW groups into orders (SS_readme.md,
-- D-SS-1..6). The cards are parsed and written by the SQL of orders (orders_apply, orders_deposit_recompute).
-- Nothing but the cards and the progress is stored. ss_apply_page is replaced by 002_senders.sql.

-- One run of /ss scan. At most one is running; a stopped one is continued by the next /ss scan.
CREATE TABLE ss_runs (
    run_id      bigserial   PRIMARY KEY,
    state       text        NOT NULL DEFAULT 'running' CHECK (state IN ('running', 'stopped', 'done')),
    mode        text        NOT NULL DEFAULT 'resume' CHECK (mode IN ('resume', 'full')),
    started_by  bigint,                        -- Telegram id of the author of /ss scan
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    chats       int         NOT NULL DEFAULT 0,
    pages       bigint      NOT NULL DEFAULT 0, -- getHistory calls that returned
    messages    bigint      NOT NULL DEFAULT 0, -- messages read
    cards       bigint      NOT NULL DEFAULT 0, -- cards of the platform bot written through orders_apply
    floods      int         NOT NULL DEFAULT 0, -- FloodWait received
    last_error  text,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ss_runs_one_running ON ss_runs ((true)) WHERE state = 'running';

-- Every DOP / WW chat ever scanned: where its history was read up to.
CREATE TABLE ss_chats (
    chat_id     bigint      PRIMARY KEY,       -- as Telegram (Telethon) writes it: -100..., -...
    title       text,
    role        text        NOT NULL CHECK (role IN ('dop', 'ww')),
    run_id      bigint      REFERENCES ss_runs (run_id),
    state       text        NOT NULL DEFAULT 'wait' CHECK (state IN ('wait', 'scan', 'done', 'error')),
    account_id  bigint,                        -- the account that read the last page
    last_msg_id bigint      NOT NULL DEFAULT 0, -- read up to this message id (inclusive)
    messages    bigint      NOT NULL DEFAULT 0, -- totals over all runs
    cards       bigint      NOT NULL DEFAULT 0,
    deposits    bigint      NOT NULL DEFAULT 0, -- deposit cards (request, receipt, cancel, accepted)
    withdrawals bigint      NOT NULL DEFAULT 0,
    errors      int         NOT NULL DEFAULT 0, -- in a row; reset by a page that came
    last_error  text,
    started_at  timestamptz,
    done_at     timestamptz,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- One page of one chat, in one short transaction: the cards (already filtered: the platform bot, not
-- forwarded, a card header) go through orders_apply, the touched deposits are recomputed, the progress moves.
-- p_cards: [{msg, sender, reply, date, edit, media, text}]. A page read again changes nothing (orders_apply
-- keeps the newest version of a card). Returns {cards, deposits, withdrawals}.
CREATE FUNCTION ss_apply_page(p_run bigint, p_chat bigint, p_account bigint, p_last bigint, p_seen int,
                              p_done boolean, p_cards jsonb) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    c      jsonb;
    f      jsonb;
    v_ids  bigint[] := '{}';
    v_dep  int := 0;
    v_ww   int := 0;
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
            IF f ? 'deposit_id' THEN
                v_ids := v_ids || (f->>'deposit_id')::bigint;
            END IF;
        END IF;
        v_min := least(v_min, (c->>'date')::timestamptz);
        v_max := greatest(v_max, (c->>'date')::timestamptz);
    END LOOP;
    PERFORM orders_deposit_recompute(d) FROM (SELECT DISTINCT unnest(v_ids) AS d) s;
    IF v_dep + v_ww > 0 THEN
        -- The kassa of the cards: /dev dep and /dev ww show its title.
        INSERT INTO orders_history_chats AS h (chat_id, title, cards, first_at, last_at)
        SELECT p_chat, s.title, v_dep + v_ww, v_min, v_max FROM ss_chats s WHERE s.chat_id = p_chat
        ON CONFLICT (chat_id) DO UPDATE SET title = coalesce(nullif(h.title, ''), EXCLUDED.title),
            cards = h.cards + EXCLUDED.cards, first_at = least(h.first_at, EXCLUDED.first_at),
            last_at = greatest(h.last_at, EXCLUDED.last_at);
    END IF;
    UPDATE ss_chats SET last_msg_id = greatest(last_msg_id, p_last), account_id = p_account,
        messages = messages + p_seen, cards = cards + v_dep + v_ww, deposits = deposits + v_dep,
        withdrawals = withdrawals + v_ww, errors = 0, last_error = NULL,
        state = CASE WHEN p_done THEN 'done' ELSE 'scan' END,
        done_at = CASE WHEN p_done THEN now() ELSE done_at END, updated_at = now()
    WHERE chat_id = p_chat;
    UPDATE ss_runs SET pages = pages + 1, messages = messages + p_seen, cards = cards + v_dep + v_ww,
        updated_at = now()
    WHERE run_id = p_run;
    RETURN jsonb_build_object('cards', v_dep + v_ww, 'deposits', v_dep, 'withdrawals', v_ww);
END $$;
