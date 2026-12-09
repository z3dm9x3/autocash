-- orders (2026-12-09, D-ORDERS-19): twins of a withdrawal. In a basic group (not a supergroup) every account has
-- its own numbers of messages, so the same card of a withdrawal is stored once per account: same chat, code, MelID
-- and time, other msg_id. The main one is the smallest msg_id; the rest are twins (orders_ww_main).

CREATE INDEX IF NOT EXISTS orders_withdrawals_code ON orders_withdrawals (chat_id, code);

CREATE FUNCTION orders_ww_main(p_chat bigint, p_msg bigint) RETURNS bigint LANGUAGE sql STABLE AS $$
    SELECT coalesce(min(t.msg_id), p_msg) FROM orders_withdrawals w
    JOIN orders_withdrawals t ON t.chat_id = w.chat_id AND t.code = w.code
        AND t.mel_id IS NOT DISTINCT FROM w.mel_id AND t.message_date = w.message_date
    WHERE w.chat_id = p_chat AND w.msg_id = p_msg
$$;
