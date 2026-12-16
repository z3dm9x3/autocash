-- IF (D-IF-1, 2026-12-16): the commands of a mailing to players are shared by every user account of the pool in the
-- group info. Each answers its own copy of the text (in an ordinary group every account numbers messages its own way).
ALTER TABLE if_mailings ADD COLUMN replies jsonb NOT NULL DEFAULT '{}';  -- account -> its number of the text (-1: none)
ALTER TABLE if_items
    ADD COLUMN account_id bigint,                      -- the account the command went to
    ADD COLUMN queued_at  timestamptz,
    ADD COLUMN tries      integer NOT NULL DEFAULT 0;  -- the command was given to another account this many times
