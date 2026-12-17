-- Content 3.0 (D-BOT-12, 2026-12-17): a post of Content in a channel is published by a bot (the button «Участвовать»),
-- then a user account - an admin of the channel with Premium - edits its text to the one kept in cbcdb, with the
-- custom emoji (a bot can not post them). 30 seconds and 10 tries; else the post is deleted, the group cbc is told.
CREATE TABLE cbc.post_edits (
    run_id    bigint      NOT NULL,
    at        timestamptz NOT NULL,                  -- the moment of the send (cbc.runs.run_at)
    chat_id   bigint      NOT NULL,
    msg_id    bigint,                                -- the post in the channel
    poster    bigint,                                -- the bot that posted it (it deletes it on a failure)
    posted_at timestamptz NOT NULL,
    tries     integer     NOT NULL DEFAULT 0,        -- edits given to the Outbox
    state     text        NOT NULL DEFAULT 'edit' CHECK (state IN ('edit', 'done', 'failed')),
    error     text,
    PRIMARY KEY (run_id, at)
);
