-- TS: the deposit is not found by the receipt - Autosup asks the player to forward the number of the order from the
-- bot (customer 2026-12-03, D-AS-26).
INSERT INTO ts_stages (code, category, title, waits_player, step) VALUES
    ('D-number', 'deposit', 'заявка не найдена: ждём номер заявки из бота', true, 2);
