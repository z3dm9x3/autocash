-- IF (Informator, D-IF-1): mailings of the bot to groups (dop / ww / sup) and to players (the group `info`).

-- The draft of an admin / dev in the dialog of the bot: one per person, the steps of the dialog.
-- step: text → category → groups | players → (confirm, players only).
CREATE TABLE if_drafts (
    tg_id       bigint      PRIMARY KEY,
    step        text        NOT NULL,
    category    text,                                  -- dop | ww | sup | player
    active_only boolean     NOT NULL DEFAULT true,     -- «Активные»: only the groups with the flag active
    page        int         NOT NULL DEFAULT 0,        -- the page of the list of groups
    groups      bigint[]    NOT NULL DEFAULT '{}',     -- the chosen groups (bare ids)
    who         text,                                  -- players: ids | all | vip
    players     jsonb       NOT NULL DEFAULT '[]',     -- resolved: [{"ref": "as typed", "tg": TGID}]
    missing     text[]      NOT NULL DEFAULT '{}',     -- typed, but no TGID found
    plain       text,
    entities    jsonb       NOT NULL DEFAULT '[]',
    media_type  text,                                  -- a picture / a file came with the text
    cbc_pic     int,                                   -- its number in CB Content (the card in cbcdb)
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- A mailing sent. state: queued | running | done | failed.
CREATE TABLE if_mailings (
    id          bigserial   PRIMARY KEY,
    author      bigint      NOT NULL,
    bot_id      bigint      NOT NULL,                  -- the bot the report goes through
    category    text        NOT NULL,
    who         text,                                  -- players: ids | all | vip
    plain       text        NOT NULL,
    entities    jsonb       NOT NULL DEFAULT '[]',
    cbc_pic     int,
    info_chat   bigint,                                -- players: the group info
    account_id  bigint,                                -- players: the account that wrote the text (and the commands)
    text_key    text,                                  -- players: the dedup key of the text task
    text_msg    bigint,                                -- players: the message of the text in the group info
    state       text        NOT NULL DEFAULT 'queued',
    error       text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX if_mailings_open ON if_mailings (id) WHERE state IN ('queued', 'running');

-- The parts of a mailing. kind: group (chat_id) | player (tg_id, ref - as typed) | all (the command /mailing).
-- state: wait → queued (a task of the Outbox) → delivered (a command sent, the answer of the platform awaited)
-- → sent | failed (reason).
CREATE TABLE if_items (
    id           bigserial   PRIMARY KEY,
    mailing_id   bigint      NOT NULL REFERENCES if_mailings (id),
    kind         text        NOT NULL,
    chat_id      bigint,
    tg_id        bigint,
    ref          text,
    title        text,
    state        text        NOT NULL DEFAULT 'wait',
    reason       text,
    dedup_key    text,
    msg_id       bigint,
    delivered_at timestamptz,
    UNIQUE (dedup_key)
);
CREATE INDEX if_items_mailing ON if_items (mailing_id, id);
