-- AW (away) is a submodule of Autosup 1.0 (TZ-13 part 2.1): its table of its own, no tables of Autosup 0.5.
-- The rows of as_away (0.5) are copied once, so no player gets a second away reply in a period that began before;
-- as_away stays until 0.5 is removed (TZ-13 part 5).
CREATE TABLE IF NOT EXISTS as1_away (
    tg_id      bigint      NOT NULL,             -- the player
    account_id bigint      NOT NULL,             -- the account he wrote to (its schedule)
    sent_at    timestamptz NOT NULL,             -- the last away reply: one per non-working period
    PRIMARY KEY (tg_id, account_id)
);
DO $$
BEGIN
    IF to_regclass('as_away') IS NOT NULL THEN
        INSERT INTO as1_away (tg_id, account_id, sent_at)
        SELECT tg_id, account_id, sent_at FROM as_away ON CONFLICT DO NOTHING;
    END IF;
END $$;
