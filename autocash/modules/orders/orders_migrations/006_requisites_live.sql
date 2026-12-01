-- orders: issued requisites belong to their deposit; one function takes a card for the scan and the live intake;
-- «Тип пользователя» is not stored (D-ORDERS-11, customer 2026-11-25: «в карточку ордерс к депозитам нужно
-- заносить выданные реквизиты»; «Тип пользователя — не храним»).

-- ---- «Тип пользователя» is not stored ---------------------------------------------------------------------------
ALTER FUNCTION orders_parse(text, text) RENAME TO orders_parse_card;
CREATE FUNCTION orders_parse(t text, media text) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
    SELECT orders_parse_card(t, media) - 'user_type'
$$;
-- updated_at is left as it is: nothing a settle reads has changed.
UPDATE orders_deposit_messages SET fields = fields - 'user_type' WHERE fields ? 'user_type';
UPDATE orders_withdrawals SET fields = fields - 'user_type' WHERE fields ? 'user_type';

-- ---- requisites ----------------------------------------------------------------------------------------------
-- kind: cashier - a cashier's message answered by the bot «Реквизиты успешно отправлены …»; integration - the bot's
-- «✅ Реквизиты выданы» (Top Pay); auto - «🤖 Реквизит #N выдан автоматически» inside the request card (preset sum).
ALTER TABLE orders_requisites
    ALTER COLUMN cashier_tg DROP NOT NULL,       -- unknown: the cashier wrote not as a reply, or no cashier at all
    ALTER COLUMN cashier_msg DROP NOT NULL,
    ADD COLUMN kind       text NOT NULL DEFAULT 'cashier' CHECK (kind IN ('cashier', 'integration', 'auto')),
    ADD COLUMN card_msg   bigint,                -- the request card the cashier answered (or the bot, or itself)
    ADD COLUMN deposit_id bigint,
    ADD COLUMN requisite  text,                  -- «💳 Реквизиты», as is (AGENTS.md, invariant 8)
    ADD COLUMN bank       text,                  -- «🏦 Банк»
    ADD COLUMN recipient  text,                  -- «📇 ФИО получателя» («Не указан» -> NULL)
    ADD COLUMN bonus      numeric(16, 2),        -- «Бонус»
    ADD COLUMN total      numeric(16, 2),        -- «Итоговая сумма»: what the player pays
    ADD COLUMN text       text;                  -- the message of the bot, to parse it again if formats change
CREATE INDEX orders_requisites_deposit ON orders_requisites (deposit_id);
CREATE INDEX orders_requisites_open ON orders_requisites (chat_id, player_tg) WHERE deposit_id IS NULL;

CREATE OR REPLACE VIEW orders_kassa_cashiers AS
SELECT k.kassa, r.chat_id, r.cashier_tg AS tg_id, count(*) AS issued, min(r.issued_at) AS first_at,
       max(r.issued_at) AS last_at
FROM orders_requisites r LEFT JOIN orders_kassas k ON k.chat_id = r.chat_id
WHERE r.cashier_tg IS NOT NULL
GROUP BY k.kassa, r.chat_id, r.cashier_tg;

-- The requisite of a message of the bot (knowledge/deposits.md §3.3, §13, §14): {player, requisite, bank,
-- recipient, bonus, total}; NULL values are left out.
CREATE FUNCTION orders_parse_requisite(t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    m text[];
    f jsonb;
BEGIN
    IF t IS NULL THEN
        RETURN '{}';
    END IF;
    f := jsonb_build_object(
        'player', (regexp_match(t, '(?:пользователю ID|(?:^|\n)TG:)[ \t]*([0-9]+)'))[1],
        'requisite', orders_line(t, '💳 Реквизиты:'),
        'bank', orders_line(t, '🏦 Банк:'),
        'recipient', nullif(orders_line(t, '📇 ФИО получателя:'), 'Не указан'),
        'bonus', orders_num((regexp_match(t, '(?:^|\n)Бонус:[ \t]*([0-9][0-9 ,.]*)'))[1]),
        'total', orders_num((regexp_match(t, '(?:^|\n)Итоговая сумма:[ \t]*([0-9][0-9 ,.]*)'))[1]));
    IF f->>'requisite' IS NULL THEN
        -- Top Pay: «💳 Sberbank •••• 6434 / —»
        m := regexp_match(t, '(?:^|\n)💳[ \t]*([^\n•]*?)[ \t]*(•+[ \t]*[0-9]+)');
        IF m IS NOT NULL THEN
            f := f || jsonb_build_object('requisite', m[2], 'bank', nullif(btrim(m[1]), ''));
        END IF;
    END IF;
    RETURN jsonb_strip_nulls(f);
END $$;

-- The deposit of a requisite: the request card it answers, else the last request of the player in this group
-- made before it (a cashier who wrote not as a reply).
CREATE FUNCTION orders_requisite_deposit(p_chat bigint, p_card bigint, p_player bigint, p_at timestamptz)
RETURNS bigint LANGUAGE sql STABLE AS $$
    SELECT coalesce(
        (SELECT deposit_id FROM orders_deposit_messages WHERE chat_id = p_chat AND msg_id = p_card),
        (SELECT deposit_id FROM orders_deposit_messages
         WHERE chat_id = p_chat AND tg_id = p_player AND kind = 'request' AND deposit_id IS NOT NULL
           AND message_date <= p_at
         ORDER BY message_date DESC LIMIT 1))
$$;

-- The deposit shows its last issued requisite and how many were issued («⚠️ Проблема с реквизитом» -> a new one).
ALTER TABLE orders_deposits
    DROP COLUMN user_type,
    ADD COLUMN requisite      text,
    ADD COLUMN requisite_bank text,
    ADD COLUMN requisite_name text,
    ADD COLUMN requisite_kind text,
    ADD COLUMN requisite_at   timestamptz,
    ADD COLUMN cashier_tg     bigint,
    ADD COLUMN bonus          numeric(16, 2),
    ADD COLUMN total_amount   numeric(16, 2),
    ADD COLUMN requisites     int NOT NULL DEFAULT 0;
CREATE INDEX orders_deposits_cashier ON orders_deposits (cashier_tg);

CREATE FUNCTION orders_deposit_requisite(p_id bigint) RETURNS void LANGUAGE sql AS $$
    UPDATE orders_deposits o SET requisite = r.requisite, requisite_bank = r.bank, requisite_name = r.recipient,
        requisite_kind = r.kind, requisite_at = r.issued_at, cashier_tg = r.cashier_tg, bonus = r.bonus,
        total_amount = r.total, requisites = r.n, updated_at = now()
    FROM (SELECT *, count(*) OVER () AS n FROM orders_requisites WHERE deposit_id = p_id
          ORDER BY issued_at DESC, msg_id DESC LIMIT 1) r
    WHERE o.deposit_id = p_id
$$;

-- p_issues: [{msg, cashier, cashier_msg, card_msg, player, date, text, kind}] (kind: cashier by default). A
-- requisite seen again (a page read twice, the live copy and the scan) fills only what was missing.
DROP FUNCTION IF EXISTS orders_add_requisites(bigint, jsonb, text);
CREATE FUNCTION orders_add_requisites(p_chat bigint, p_issues jsonb, p_source text) RETURNS int
LANGUAGE plpgsql AS $$
DECLARE
    v_new  int;
    v_deps bigint[];
BEGIN
    WITH x AS (
        SELECT (e->>'msg')::bigint AS msg, (e->>'cashier')::bigint AS cashier, (e->>'cashier_msg')::bigint AS cmsg,
               (e->>'card_msg')::bigint AS card, (e->>'date')::timestamptz AS at, e->>'text' AS t,
               coalesce(e->>'kind', 'cashier') AS kind, orders_parse_requisite(e->>'text') AS p,
               (e->>'player')::bigint AS player
        FROM jsonb_array_elements(coalesce(p_issues, '[]')) e
        WHERE (e->>'msg') IS NOT NULL AND (e->>'date') IS NOT NULL
    ), y AS (
        SELECT x.*, coalesce((p->>'player')::bigint, player) AS who FROM x
    ), ins AS (
        INSERT INTO orders_requisites AS r (chat_id, msg_id, cashier_tg, cashier_msg, player_tg, issued_at, source,
                                            kind, card_msg, deposit_id, requisite, bank, recipient, bonus, total, text)
        SELECT p_chat, msg, cashier, cmsg, who, at, p_source, kind, card,
               orders_requisite_deposit(p_chat, card, who, at),
               p->>'requisite', p->>'bank', p->>'recipient', (p->>'bonus')::numeric, (p->>'total')::numeric, t
        FROM y
        ON CONFLICT (chat_id, msg_id) DO UPDATE SET
            cashier_tg = coalesce(r.cashier_tg, EXCLUDED.cashier_tg),
            cashier_msg = coalesce(r.cashier_msg, EXCLUDED.cashier_msg),
            player_tg = coalesce(r.player_tg, EXCLUDED.player_tg), card_msg = coalesce(r.card_msg, EXCLUDED.card_msg),
            deposit_id = coalesce(r.deposit_id, EXCLUDED.deposit_id),
            requisite = coalesce(r.requisite, EXCLUDED.requisite), bank = coalesce(r.bank, EXCLUDED.bank),
            recipient = coalesce(r.recipient, EXCLUDED.recipient), bonus = coalesce(r.bonus, EXCLUDED.bonus),
            total = coalesce(r.total, EXCLUDED.total), text = coalesce(r.text, EXCLUDED.text)
        RETURNING (xmax = 0) AS fresh, deposit_id
    )
    SELECT count(*) FILTER (WHERE fresh), array_agg(DISTINCT deposit_id) FILTER (WHERE deposit_id IS NOT NULL)
    INTO v_new, v_deps FROM ins;
    -- A separate statement: the rows just written are visible to it.
    PERFORM orders_deposit_requisite(d) FROM unnest(coalesce(v_deps, '{}')) d;
    RETURN v_new;
END $$;

-- ---- the deposit from its cards (as 001, without «Тип пользователя», with its requisite) --------------------
CREATE OR REPLACE FUNCTION orders_deposit_recompute(p_id bigint) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    req      orders_deposit_messages%ROWTYPE;
    rec      orders_deposit_messages%ROWTYPE;
    acc      orders_deposit_messages%ROWTYPE;
    cnl      orders_deposit_messages%ROWTYPE;
    who      orders_deposit_messages%ROWTYPE;
    v_status text;
    v_chats  bigint[];
    v_first  timestamptz;
BEGIN
    IF p_id IS NULL THEN
        RETURN;
    END IF;
    SELECT * INTO req FROM orders_deposit_messages WHERE deposit_id = p_id AND kind = 'request'
        ORDER BY message_date DESC, msg_id DESC LIMIT 1;
    SELECT * INTO rec FROM orders_deposit_messages WHERE deposit_id = p_id AND kind = 'receipt'
        ORDER BY (fields->>'outcome' IS NOT NULL) DESC, message_date DESC LIMIT 1;
    SELECT * INTO acc FROM orders_deposit_messages WHERE deposit_id = p_id AND kind = 'accepted'
        ORDER BY message_date DESC LIMIT 1;
    SELECT * INTO cnl FROM orders_deposit_messages WHERE deposit_id = p_id
        AND (kind = 'cancel' OR (kind = 'request' AND fields->>'outcome' = 'cancelled'))
        ORDER BY message_date DESC LIMIT 1;
    IF req.msg_id IS NULL AND rec.msg_id IS NULL AND acc.msg_id IS NULL AND cnl.msg_id IS NULL THEN
        DELETE FROM orders_deposits WHERE deposit_id = p_id;
        RETURN;
    END IF;
    SELECT array_agg(chat_id ORDER BY first_at), min(first_at) INTO v_chats, v_first
        FROM (SELECT chat_id, min(message_date) AS first_at FROM orders_deposit_messages
              WHERE deposit_id = p_id AND kind = 'request' GROUP BY chat_id) s;
    IF req.msg_id IS NOT NULL THEN
        who := req;
    ELSE
        who := rec;
    END IF;
    v_status := CASE
        WHEN acc.msg_id IS NOT NULL OR rec.fields->>'outcome' = 'success' THEN 'success'
        WHEN rec.fields->>'outcome' = 'rejected' THEN 'rejected'
        WHEN cnl.msg_id IS NOT NULL THEN 'cancelled'
        WHEN rec.msg_id IS NOT NULL THEN 'receipt'
        ELSE 'open' END;
    INSERT INTO orders_deposits AS o (deposit_id, tg_id, mel_id, user_name, amount, receipt_amount, method,
                                      chat_id, chats, status, cancel_by, cancel_reason, created_at, receipt_at,
                                      final_at, updated_at)
    VALUES (p_id,
            coalesce(who.tg_id, rec.tg_id), coalesce(who.mel_id, rec.mel_id),
            coalesce(who.fields->>'name', rec.fields->>'name'),
            (req.fields->>'amount')::numeric,
            coalesce((acc.fields->>'amount')::numeric, (rec.fields->>'amount')::numeric),
            coalesce(who.fields->>'method', rec.fields->>'method'),
            coalesce(req.chat_id, rec.chat_id, cnl.chat_id, acc.chat_id), coalesce(v_chats, '{}'),
            v_status,
            CASE v_status WHEN 'rejected' THEN rec.fields->>'cancel_by' WHEN 'cancelled' THEN cnl.fields->>'cancel_by' END,
            CASE v_status WHEN 'rejected' THEN rec.fields->>'cancel_reason'
                          WHEN 'cancelled' THEN cnl.fields->>'cancel_reason' END,
            coalesce(v_first, rec.message_date, cnl.message_date, acc.message_date),
            rec.message_date,
            CASE v_status
                WHEN 'success' THEN coalesce(acc.message_date, rec.edit_date, rec.message_date)
                WHEN 'rejected' THEN coalesce(rec.edit_date, rec.message_date)
                WHEN 'cancelled' THEN CASE WHEN cnl.kind = 'cancel' THEN cnl.message_date
                                           ELSE coalesce(cnl.edit_date, cnl.message_date) END
            END,
            now())
    ON CONFLICT (deposit_id) DO UPDATE SET
        tg_id = EXCLUDED.tg_id, mel_id = EXCLUDED.mel_id, user_name = EXCLUDED.user_name,
        amount = EXCLUDED.amount, receipt_amount = EXCLUDED.receipt_amount,
        method = EXCLUDED.method, chat_id = EXCLUDED.chat_id, chats = EXCLUDED.chats, status = EXCLUDED.status,
        cancel_by = EXCLUDED.cancel_by, cancel_reason = EXCLUDED.cancel_reason, created_at = EXCLUDED.created_at,
        receipt_at = EXCLUDED.receipt_at, final_at = EXCLUDED.final_at, updated_at = now();
    PERFORM orders_deposit_requisite(p_id);
END $$;

-- ---- one card, for the scan (Silent Seeker) and the live intake alike -----------------------------------------
-- Stores the card, its attachment, a requisite issued inside it (preset sum), attaches requisites seen before
-- their request card, recomputes the deposit. Returns the fields of the card (orders_parse) or NULL.
CREATE FUNCTION orders_take_card(p_chat bigint, p_msg bigint, p_sender bigint, p_reply bigint, p_date timestamptz,
                                 p_edit timestamptz, p_media text, p_file text, p_text text, p_source text,
                                 p_ref text) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    f   jsonb := orders_apply(p_chat, p_msg, p_sender, p_reply, p_date, p_edit, p_media, p_text, p_source, p_ref);
    dep bigint;
BEGIN
    IF f IS NULL OR f->>'kind' = 'withdrawal' THEN
        RETURN f;
    END IF;
    PERFORM orders_set_file(p_chat, p_msg, p_media, p_file);
    dep := (f->>'deposit_id')::bigint;
    IF f->>'kind' = 'request' AND dep IS NOT NULL THEN
        IF p_text ~ 'Реквизит #[0-9]+ выдан автоматически' THEN
            PERFORM orders_add_requisites(p_chat, jsonb_build_array(jsonb_build_object(
                'msg', p_msg, 'card_msg', p_msg, 'player', f->>'tg_id', 'date', p_date, 'text', p_text,
                'kind', 'auto')), p_source);
        END IF;
        UPDATE orders_requisites SET deposit_id = dep
        WHERE chat_id = p_chat AND deposit_id IS NULL
          AND (card_msg = p_msg OR (player_tg = (f->>'tg_id')::bigint AND issued_at >= p_date));
    END IF;
    PERFORM orders_deposit_recompute(dep), orders_deposit_files(dep);
    RETURN f;
END $$;
