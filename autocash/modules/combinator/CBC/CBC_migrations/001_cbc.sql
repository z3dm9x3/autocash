-- CBC: CB Content (CBC_readme.md). Its own schema `cbc`, apart from the data of every other module (D-CBC-2):
-- the content of a channel has nothing to do with deposits and withdrawals. Texts are kept raw: the plain text
-- and its Telegram entities (custom emoji, links, ...), offsets in UTF-16 units.

CREATE SCHEMA IF NOT EXISTS cbc;

-- Templates: the number is the textID of /cbc. Every link of a template points to `nullink`.
CREATE TABLE cbc.texts (
    id          serial PRIMARY KEY,
    plain       text NOT NULL,
    entities    jsonb NOT NULL DEFAULT '[]',
    links       int  NOT NULL DEFAULT 0,          -- links replaced with nullink when it was added
    chat_id     bigint NOT NULL,                  -- where it was added
    src_msg     bigint NOT NULL,
    author      bigint NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Posts of the channel (config `channel`), raw. The channel is not read by the core (policy ignore).
CREATE TABLE cbc.posts (
    channel_id  bigint NOT NULL,
    msg_id      bigint NOT NULL,
    msg_date    timestamptz,
    plain       text NOT NULL DEFAULT '',
    entities    jsonb NOT NULL DEFAULT '[]',
    media_type  text,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (channel_id, msg_id)
);
CREATE INDEX cbc_posts_plain ON cbc.posts (channel_id, md5(plain));

-- Messages of the groups with the role cbc (not commands, not from the pool): what /cbc waits for. One row per
-- receiving account: ids of a basic group differ between accounts. Kept `inbox_keep_days`.
CREATE TABLE cbc.inbox (
    account_id  bigint NOT NULL,
    chat_id     bigint NOT NULL,
    msg_id      bigint NOT NULL,
    sender_id   bigint,
    msg_date    timestamptz,
    plain       text NOT NULL DEFAULT '',
    entities    jsonb NOT NULL DEFAULT '[]',
    forwarded   boolean NOT NULL DEFAULT false,
    fwd_chat_id bigint,                           -- a forwarded channel post: the channel (NULL: hidden)
    fwd_msg_id  bigint,                           -- and its number
    media_type  text,
    used_by     bigint,                           -- the run that took it
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, chat_id, msg_id)
);

-- Runs of /cbc: addtext (wait -> done) and post (wait -> queued -> done); failed at any step.
CREATE TABLE cbc.runs (
    id             bigserial PRIMARY KEY,
    trace_id       uuid NOT NULL UNIQUE,
    kind           text NOT NULL CHECK (kind IN ('addtext', 'post')),
    chat_id        bigint NOT NULL,
    cmd_msg_id     bigint NOT NULL,
    cmd_account_id bigint NOT NULL,
    author         bigint NOT NULL,
    command        text NOT NULL,
    state          text NOT NULL CHECK (state IN ('wait', 'queued', 'done', 'failed')),
    text_id        int,                           -- post: the template; addtext: the number it got
    run_at         timestamptz,                   -- post: when it is sent
    src_msg        bigint,                        -- the message taken from cbc.inbox
    post_msg       bigint,                        -- post: the number of the post in the channel
    link           text,
    target         bigint,                        -- the bot
    account_id     bigint,                        -- the account that sends
    error          text,
    shown          text,                          -- the text of the report as last sent
    edits          int NOT NULL DEFAULT 0,
    closed         boolean NOT NULL DEFAULT false,
    created_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz
);
CREATE INDEX cbc_runs_open ON cbc.runs (id) WHERE NOT closed;
