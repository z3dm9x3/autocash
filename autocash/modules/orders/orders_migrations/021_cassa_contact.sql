-- orders (customer 2026-12-16): the contact of a kassa from the sheet («cash_work_tg_account», @username) - the card of
-- the task of a cashier shows it (D-BOT-11). The view of the contract is made again (SELECT * is fixed at its creation).
ALTER TABLE orders_cassa_sheet ADD COLUMN IF NOT EXISTS contact text;
CREATE OR REPLACE VIEW orders_v_cassa_sheet AS SELECT * FROM orders_cassa_sheet;
