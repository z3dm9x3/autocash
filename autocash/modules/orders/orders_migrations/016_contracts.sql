-- The data contract of orders for other modules (TZ-14, D-ARCH-1): they read only these views, never the tables.
-- A view keeps its columns when the table changes; a change of a table that touches a column of a view changes the
-- view in the same migration of orders. Writes: only the functions of orders (orders_take_card, orders_set_appeal_flag…).
CREATE OR REPLACE VIEW orders_v_deposits AS SELECT * FROM orders_deposits;
CREATE OR REPLACE VIEW orders_v_deposit_messages AS SELECT * FROM orders_deposit_messages;
CREATE OR REPLACE VIEW orders_v_withdrawals AS SELECT * FROM orders_withdrawals;
CREATE OR REPLACE VIEW orders_v_kassas AS SELECT * FROM orders_kassas;
CREATE OR REPLACE VIEW orders_v_requisites AS SELECT * FROM orders_requisites;
CREATE OR REPLACE VIEW orders_v_kassa_cashiers AS SELECT * FROM orders_kassa_cashiers;
CREATE OR REPLACE VIEW orders_v_kassa_senders AS SELECT * FROM orders_kassa_senders;
