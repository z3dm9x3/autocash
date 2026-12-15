-- TZ-14 (D-ARCH-1): the Google sheet of the kassas (015_cassa_sheet, D-ORDERS-21) for the bot (the kassa and the
-- manager of a cashier, D-BOT-8) - read only this view.
CREATE OR REPLACE VIEW orders_v_cassa_sheet AS SELECT * FROM orders_cassa_sheet;
