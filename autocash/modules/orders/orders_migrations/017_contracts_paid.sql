-- TZ-14 step 5.4: the paid withdrawals (orders_paid, D-ORDERS-16) for Autosup 1.0 - read only this view.
CREATE OR REPLACE VIEW orders_v_paid AS SELECT * FROM orders_paid;
