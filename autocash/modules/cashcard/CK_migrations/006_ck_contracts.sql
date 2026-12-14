-- The data contract of Cashcard (TZ-14, D-ARCH-1): the cards for the statistics of orders (ORS «/stat sup») until the
-- appeals live in TS (TZ-13). Other modules read only this view.
CREATE OR REPLACE VIEW ck_v_cards AS SELECT * FROM ck_cards;
