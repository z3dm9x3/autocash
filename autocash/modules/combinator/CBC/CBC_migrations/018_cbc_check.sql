-- The check before a send (D-CBC-27, 2026-12-25): the rights in the channel and FloodWait; the site shows its result.
ALTER TABLE cbc.runs
    ADD COLUMN checked_at  timestamptz,  -- the last check; NULL: not checked yet
    ADD COLUMN check_error text;         -- why the send may not go; NULL: it may
