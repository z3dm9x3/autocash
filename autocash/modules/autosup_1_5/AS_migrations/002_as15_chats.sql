-- Autosup 1.5, part «Chat» (D-AS-55): what is known of the dialog «user (TGID) + account of the pool». The part writes
-- nothing to the user and decides nothing.

CREATE TABLE as15_chats (
    id               bigserial   PRIMARY KEY,        -- ChatID: never changes, never used again
    tg_id            bigint      NOT NULL,
    account_id       bigint      NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    role             text,                           -- of the user, Role Manager
    first_msg_at     timestamptz,                    -- any side
    first_in_at      timestamptz,                    -- of the user
    last_in_at       timestamptz,
    last_in_msg_id   bigint,
    last_out_at      timestamptz,                    -- of the account, whoever wrote
    in_work_hours    boolean,                        -- the last message came in the working hours of the account
    waiting_since    timestamptz,                    -- the first message without an answer; NULL - answered
    answer_s         double precision,               -- the last answer: from the first unanswered message to it
    answered_at      timestamptz,
    answered_by      text        CHECK (answered_by IN ('autosup', 'human')),
    mel_id           text,                           -- the main MelID (players)
    pinned_mel_id    text,                           -- the MelID pinned in this chat and its message
    pinned_msg_id    bigint,
    pinned_at        timestamptz,
    history          text        NOT NULL DEFAULT 'unknown' CHECK (history IN ('unknown', 'whole', 'partial', 'full')),
    deletion_found_at timestamptz,                   -- the last deletion found
    checked_at       timestamptz,                    -- the base was compared with Telegram
    blocked_at       timestamptz,                    -- Telegram answered USER_IS_BLOCKED
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tg_id, account_id)
);
CREATE INDEX as15_chats_last_in ON as15_chats (last_in_at);
CREATE INDEX as15_chats_account ON as15_chats (account_id, last_in_at);

-- The messages of a chat deleted in Telegram; the text stays in `messages`.
CREATE TABLE as15_chat_deletions (
    chat_no    bigint      NOT NULL REFERENCES as15_chats (id),
    msg_id     bigint      NOT NULL,
    msg_date   timestamptz NOT NULL,
    deleted_at timestamptz NOT NULL,                 -- `check`: the message of the user that started the comparison
    found_at   timestamptz NOT NULL DEFAULT now(),
    how        text        NOT NULL CHECK (how IN ('live', 'check')),
    by_system  boolean     NOT NULL DEFAULT false,   -- deleted by Autocash itself (QuickKast): not counted
    PRIMARY KEY (chat_no, msg_id)
);
CREATE INDEX as15_chat_deletions_found ON as15_chat_deletions (found_at) WHERE NOT by_system;

-- Autosup sent the user to another account itself: his chat there is not a duplicate.
CREATE TABLE as15_chat_redirects (
    tg_id      bigint      NOT NULL,
    account_id bigint      NOT NULL,
    at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX as15_chat_redirects_pair ON as15_chat_redirects (tg_id, account_id, at);

-- How far the base is read; no row - the dialogs stored before are not moved into the chats yet.
CREATE TABLE as15_chat_cursor (
    one         boolean PRIMARY KEY DEFAULT true CHECK (one),
    ingest_id   bigint  NOT NULL,                    -- messages
    deletion_id bigint  NOT NULL                     -- message_deletions
);

-- mel_state: none / not_pinned / pinned / other_pinned. can_write: yes / blocked (by the user) / account (limited).
CREATE VIEW as15_v_chats AS
SELECT c.id AS chat_no, c.tg_id, c.account_id, c.created_at, c.role, c.first_in_at, c.last_in_at, c.last_out_at,
       c.in_work_hours, c.waiting_since, c.answer_s, c.answered_at, c.answered_by, c.mel_id,
       CASE WHEN c.mel_id IS NULL THEN 'none' WHEN c.pinned_mel_id IS NULL THEN 'not_pinned'
            WHEN c.pinned_mel_id = c.mel_id THEN 'pinned' ELSE 'other_pinned' END AS mel_state,
       c.pinned_mel_id, c.pinned_msg_id, c.history, c.deletion_found_at,
       CASE WHEN a.state IN ('restricted', 'lost', 'removed') THEN 'account'
            WHEN c.blocked_at > greatest(c.last_in_at, c.last_out_at, '-infinity') THEN 'blocked'
            ELSE 'yes' END AS can_write,
       c.updated_at
FROM as15_chats c LEFT JOIN accounts a ON a.account_id = c.account_id;

CREATE VIEW as15_v_chat_appeals AS
SELECT c.id AS chat_no, ch.appeal_id, ch.open, ch.active, ch.joined_at, ch.last_msg_at
FROM as15_chats c JOIN ts_v_appeal_channels ch ON ch.tg_id = c.tg_id AND ch.account_id = c.account_id;

CREATE VIEW as15_v_chat_messages AS
SELECT c.id AS chat_no, m.msg_id, m.version, m.event, m.msg_date, m.sender_id, m.origin, m.reply_to, m.text, m.media_type,
       m.media_ref, d.deleted_at
FROM as15_chats c JOIN messages m ON m.scope_id = c.account_id AND m.chat_id = c.tg_id
LEFT JOIN as15_chat_deletions d ON d.chat_no = c.id AND d.msg_id = m.msg_id;
