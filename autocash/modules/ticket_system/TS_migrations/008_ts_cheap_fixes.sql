-- TS: cheap fixes of the model (customer 2026-12-01):
--   * category `unknown`: the case was defined and no category was found (NULL now means only "not defined yet");
--   * ts_tickets.vip is a boolean (was the text '-').

UPDATE ts_appeals SET category = 'unknown' WHERE category IS NULL AND classified_at IS NOT NULL;
ALTER TABLE ts_appeals DROP CONSTRAINT ts_appeals_category_check;
ALTER TABLE ts_appeals ADD CONSTRAINT ts_appeals_category_check
    CHECK (category IN ('deposit', 'withdrawal', 'promo', 'blocking', 'unknown'));

ALTER TABLE ts_tickets ALTER COLUMN vip DROP DEFAULT;
ALTER TABLE ts_tickets ALTER COLUMN vip TYPE boolean USING (vip NOT IN ('-', ''));
ALTER TABLE ts_tickets ALTER COLUMN vip SET DEFAULT false;
