-- orders (customer 2026-12-17): the geo of a kassa from the column «Структура» of the sheet; «Записаться на полигон»
-- is for the kassas of Россия / RUB only (D-BOT-14). The view of the contract is made again.
INSERT INTO orders_geo (geo, currency) VALUES ('Молдова', 'MDL'), ('Туркменистан', 'TMT') ON CONFLICT DO NOTHING;
ALTER TABLE orders_cassa_sheet ADD COLUMN IF NOT EXISTS geo text;
CREATE OR REPLACE VIEW orders_v_cassa_sheet AS SELECT * FROM orders_cassa_sheet;
