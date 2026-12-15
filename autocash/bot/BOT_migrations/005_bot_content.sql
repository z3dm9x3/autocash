-- «⭐ Content» of the role manager (D-BOT-10): the mailings of CB Content made in the bot.

-- The messages to the bot as Telegram has them (the express hook): the text with its formatting for a mailing.
CREATE TABLE bot_inbox (
    chat_id     bigint      NOT NULL,
    msg_id      bigint      NOT NULL,
    plain       text        NOT NULL DEFAULT '',
    entities    jsonb       NOT NULL DEFAULT '[]',
    media_type  text,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, msg_id)
);

-- A mailing in the making (one per user): the step, then what is chosen.
CREATE TABLE bot_content_drafts (
    tg_id       bigint      PRIMARY KEY,
    step        text        NOT NULL,                  -- pic | text | link | freq | day | time | confirm
    target      text        NOT NULL,                  -- the code of cbc.content_targets
    pic_msg     bigint,                                -- the picture: a message of the dialog with the bot
    pic_type    text,
    plain       text,
    entities    jsonb,
    link        text,                                  -- NULL with link_set: no link («-»)
    link_set    boolean     NOT NULL DEFAULT false,
    freq        text,                                  -- once | me | mid | three | week
    day         int,                                   -- week: 0 (mon) .. 4
    clock       text,                                  -- once / week: hh:mm
    on_date     date,                                  -- once: the date
    moved       boolean     NOT NULL DEFAULT false,    -- once: the time of today was gone - tomorrow
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- The list of the mailings, pinned: in the dialog of every user of Content and in the work group cbc.
CREATE TABLE bot_content_boards (
    chat_id     bigint      PRIMARY KEY,
    task_id     bigint,                                -- the last task of the Outbox (send / edit)
    msg_id      bigint,
    account_id  bigint,                                -- who sent it: edits go from it
    plain       text,                                  -- the text shown
    edits       integer     NOT NULL DEFAULT 0,
    attempt     integer     NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now()
);
