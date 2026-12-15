-- TZ-14 (D-ARCH-1): the kassas with CassaID (D-ORDERS-20) for other modules (the bot: the kassa and the manager of a
-- cashier) - read only this view.
CREATE OR REPLACE VIEW orders_v_cassa AS SELECT * FROM orders_cassa;
