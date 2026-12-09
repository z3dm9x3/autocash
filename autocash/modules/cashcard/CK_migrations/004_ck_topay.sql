-- CK: 👍 / 👎 on the deposits of Top Pay by their result (D-CK-12, customer 2026-12-09).
-- ck_topay: the reaction put on the receipt card of a deposit; a new status (success -> rejected) puts the other one.
CREATE TABLE IF NOT EXISTS ck_topay (
    deposit_id  bigint PRIMARY KEY,
    status      text NOT NULL,           -- success | rejected: the result the reaction shows
    chat_id     bigint NOT NULL,
    msg_id      bigint NOT NULL,         -- the [ДЕПОЗИТ] card with the receipt
    emoji       text NOT NULL,
    task_id     bigint,
    at          timestamptz NOT NULL DEFAULT now()
);
-- Only the results that come after the switch on: the old deposits get no reaction.
CREATE TABLE IF NOT EXISTS ck_topay_since (
    one   boolean PRIMARY KEY DEFAULT true CHECK (one),
    since timestamptz NOT NULL DEFAULT now(),
    mark  timestamptz NOT NULL DEFAULT now()  -- orders_deposits.updated_at seen up to (minus an overlap)
);
INSERT INTO ck_topay_since (one) VALUES (true) ON CONFLICT DO NOTHING;
