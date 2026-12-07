-- TS: an appeal is the dialog of the player with ONE account of the pool (customer 2026-12-03, D-TS-15): the player
-- may write to Dmitry and to Alex at the same time - two appeals, each led by its own account, in parallel.
DROP INDEX ts_appeals_one_open;
CREATE UNIQUE INDEX ts_appeals_one_open ON ts_appeals (tg_id, account_id) WHERE is_open;
