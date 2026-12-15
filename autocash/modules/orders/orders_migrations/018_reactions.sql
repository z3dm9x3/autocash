-- orders: the reactions on the messages of the requests (customer 2026-12-14, D-OBX-17 / D-ORDERS-23).
-- {"<account of the pool>": ["👀", "💯"], "all": {"👀": 2, "💯": 1}}: the own emoji of each account of the pool and
-- how many of every emoji the message has (anyone's). Filled by the reaction events and by the reaction tasks of
-- the Outbox once checked by a read; the Outbox asks it which account has a reaction there already.
ALTER TABLE orders_deposit_messages ADD COLUMN reactions jsonb;
ALTER TABLE orders_withdrawals ADD COLUMN reactions jsonb;
