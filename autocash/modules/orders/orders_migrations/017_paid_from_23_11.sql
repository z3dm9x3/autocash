-- orders: the paid withdrawals are matched from 23.11 (customer 2026-12-14, D-ORDERS-22): a one-off backfill of 💯
-- on the old ones, slowly (the lowest priority) and without the log in wwlogs (`paid_log_from` in the config).
UPDATE orders_match_settings SET since = '2026-11-23 00:00:00+03' WHERE id = 1;
UPDATE orders_paid_sweep SET last_at = NULL WHERE id = 1;  -- the next pass walks every group
