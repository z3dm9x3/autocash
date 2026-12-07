-- orders: the sweep of the paid withdrawals (D-ORDERS-16, customer 2026-12-02).
--   * the matching (orders_match) runs by itself, not only on «проверяю заявку»: every minute the groups
--     (kassa + requisite) touched since the last pass are walked again;
--   * every withdrawal of a fully paid group gets the reaction 💯 on its card (Outbox, priority 8) and a row here;
--   * the matching counts the withdrawals from 01.12.2026 00:00 MSK (customer).
UPDATE orders_match_settings SET since = '2026-12-01 00:00:00+03' WHERE id = 1;

CREATE TABLE orders_paid (
    chat_id     bigint        NOT NULL,
    msg_id      bigint        NOT NULL,       -- the card of the withdrawal
    kassa       text,
    req         text,                         -- orders_req_norm of its requisites
    amount      numeric(16, 2),               -- the sum of the group
    paid        numeric(16, 2),
    deposit_ids bigint[]      NOT NULL DEFAULT '{}',  -- the paying deposits of the group
    closed_at   timestamptz,                  -- the deposit that closed the group was given the requisite
    marked_at   timestamptz   NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, msg_id)
);

CREATE TABLE orders_paid_sweep (
    id      int PRIMARY KEY CHECK (id = 1),
    last_at timestamptz                       -- NULL: the first pass walks every group
);
INSERT INTO orders_paid_sweep (id, last_at) VALUES (1, NULL);

CREATE INDEX IF NOT EXISTS orders_deposits_updated ON orders_deposits (updated_at);
