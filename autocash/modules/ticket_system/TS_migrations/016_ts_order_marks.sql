-- TS: the orders that are targets of appeals (customer 2026-12-07, D-TS-16). Every source that makes an order the
-- target of a ticket puts a mark here and takes it off when it is over:
--   source auto   - Autosup (ref «as1:<appeal>»): on when the appeal found the order, off when the appeal is closed;
--   source manual - 👀 of an operator on the order (ref «eyes»): on while the 👀 is there.
-- TS alone turns the marks into the flag of the order in orders (orders_set_appeal_flag):
--   an open auto mark -> auto; else an open manual -> manual; else any mark ever -> solved; none -> NULL.

CREATE TABLE ts_order_marks (
    id         bigserial   PRIMARY KEY,
    order_key  text        NOT NULL,              -- «d:<Deposit ID>» / «w:<chat_id>:<msg_id>» (as in Cashcard)
    source     text        NOT NULL CHECK (source IN ('auto', 'manual')),
    ref        text        NOT NULL,              -- who: «as1:<appeal id>», «eyes»
    opened_at  timestamptz NOT NULL DEFAULT now(),
    closed_at  timestamptz
);
CREATE UNIQUE INDEX ts_order_marks_open ON ts_order_marks (order_key, source, ref) WHERE closed_at IS NULL;
CREATE INDEX ts_order_marks_key ON ts_order_marks (order_key);
