-- orders: `/rq <type> <number>` - a request made by hand, and the search of an order by its number (customer
-- 2026-12-23, D-ORDERS-30). `manual`: the watchdog sends such a request with the switch /rq off too.
-- `seen_by` NULL: no account of the pool is known to have the card (an old order of a basic group, taken by a scan) -
-- the request is sent, the 🕊 cannot be put, so it is closed as soon as it is sent.
ALTER TABLE orders_requests ADD COLUMN manual boolean NOT NULL DEFAULT false;
ALTER TABLE orders_requests ALTER COLUMN seen_by DROP NOT NULL;
CREATE OR REPLACE VIEW orders_v_requests AS SELECT * FROM orders_requests;
-- The code of a withdrawal in every kassa, the case aside (orders_withdrawals_code is per chat).
CREATE INDEX orders_withdrawals_code_lower ON orders_withdrawals (lower(code));
