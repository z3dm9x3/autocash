-- CK: the board is built only when something changed (customer 2026-12-10, D-CK-19).
-- 1. The time of the request is kept in the card when it is made (not looked up in orders on every build).
ALTER TABLE ck_cards ADD COLUMN request_at timestamptz;

CREATE FUNCTION ck_request_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.request_at IS NULL AND to_regclass('orders_deposits') IS NOT NULL THEN
        NEW.request_at := coalesce(
            (SELECT d.created_at FROM orders_deposits d WHERE d.deposit_id = NEW.deposit_id),
            (SELECT w.message_date FROM orders_withdrawals w
              WHERE w.chat_id = NEW.src_chat AND w.msg_id = NEW.src_msg LIMIT 1),
            NEW.created_at, now());
    END IF;
    NEW.request_at := coalesce(NEW.request_at, NEW.created_at, now());
    RETURN NEW;
END $$;
CREATE TRIGGER ck_cards_request_at BEFORE INSERT ON ck_cards FOR EACH ROW EXECUTE FUNCTION ck_request_at();

DO $$
BEGIN
    IF to_regclass('orders_deposits') IS NOT NULL THEN
        UPDATE ck_cards c SET request_at = coalesce(
            (SELECT d.created_at FROM orders_deposits d WHERE d.deposit_id = c.deposit_id),
            (SELECT w.message_date FROM orders_withdrawals w
              WHERE w.chat_id = c.src_chat AND w.msg_id = c.src_msg LIMIT 1),
            c.created_at);
    END IF;
    UPDATE ck_cards SET request_at = created_at WHERE request_at IS NULL;
END $$;

-- 2. The version of the cards and boards: any change (by the code or by hand) bumps it; the boards are built when
-- it moved, else once in 5 minutes.
CREATE TABLE ck_version (one boolean PRIMARY KEY DEFAULT true CHECK (one), v bigint NOT NULL DEFAULT 0);
INSERT INTO ck_version DEFAULT VALUES;

CREATE FUNCTION ck_bump() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE ck_version SET v = v + 1;
    RETURN NULL;
END $$;
CREATE TRIGGER ck_cards_bump AFTER INSERT OR UPDATE OR DELETE ON ck_cards FOR EACH STATEMENT
    EXECUTE FUNCTION ck_bump();
CREATE TRIGGER ck_boards_bump AFTER INSERT OR UPDATE OR DELETE ON ck_boards FOR EACH STATEMENT
    EXECUTE FUNCTION ck_bump();
