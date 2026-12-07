-- orders: the flag «appeal» of a deposit and of a withdrawal (customer 2026-12-07, D-ORDERS-19).
--   NULL     - no appeal about the order ever (the default);
--   manual   - an appeal by hand: 👀 of an operator on the order (Cashcard);
--   auto     - an appeal led by Autosup: the order is the target of its ticket;
--   solved   - there was an appeal, none is open now.
-- orders keeps the flag only; Ticket System decides it (ts_order_marks) and writes it with orders_set_appeal_flag.
-- The cards of the kassas never touch it: orders_take_card writes other columns.

ALTER TABLE orders_deposits ADD COLUMN appeal_flag text CHECK (appeal_flag IN ('manual', 'auto', 'solved'));
ALTER TABLE orders_withdrawals ADD COLUMN appeal_flag text CHECK (appeal_flag IN ('manual', 'auto', 'solved'));

-- The key of an order, as Cashcard and Ticket System name it: «d:<Deposit ID>» or «w:<chat_id>:<msg_id>».
-- Returns false when there is no such order (yet).
CREATE FUNCTION orders_set_appeal_flag(order_key text, flag text) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    parts text[] := string_to_array(order_key, ':');
    n int;
BEGIN
    IF parts[1] = 'd' AND array_length(parts, 1) = 2 THEN
        UPDATE orders_deposits SET appeal_flag = flag
        WHERE deposit_id = parts[2]::bigint AND appeal_flag IS DISTINCT FROM flag;
        GET DIAGNOSTICS n = ROW_COUNT;
        RETURN n > 0 OR EXISTS (SELECT 1 FROM orders_deposits WHERE deposit_id = parts[2]::bigint);
    ELSIF parts[1] = 'w' AND array_length(parts, 1) = 3 THEN
        UPDATE orders_withdrawals SET appeal_flag = flag
        WHERE chat_id = parts[2]::bigint AND msg_id = parts[3]::bigint AND appeal_flag IS DISTINCT FROM flag;
        GET DIAGNOSTICS n = ROW_COUNT;
        RETURN n > 0 OR EXISTS (SELECT 1 FROM orders_withdrawals
                                WHERE chat_id = parts[2]::bigint AND msg_id = parts[3]::bigint);
    END IF;
    RAISE EXCEPTION 'orders_set_appeal_flag: bad order key %', order_key;
END $$;
