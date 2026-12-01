-- FC (Focus, D-FC-1...D-FC-6): requests - tags of pool accounts in groups, notices and boards in the group focus.

-- A request: one message with a tag, however many pool accounts saw it and however many of them it tags.
-- ukey: "<chat>:<msg>" in supergroups (one id for every account); "<chat>:<sender>:<date>" in basic groups, where
-- every account has its own message ids (msg_ids: account -> id, "0" for a shared id).
CREATE TABLE fc_requests (
    id             bigserial PRIMARY KEY,
    ukey           text        NOT NULL UNIQUE,
    chat_id        bigint      NOT NULL,
    msg_id         bigint      NOT NULL,             -- as the first account saw it: the link
    msg_ids        jsonb       NOT NULL DEFAULT '{}',
    chat_title     text        NOT NULL,
    link           text,                             -- t.me/c/...; none in basic groups
    author_id      bigint,
    author_role    text,
    tagged         bigint[]    NOT NULL,             -- the pool accounts tagged
    seen_by        bigint[]    NOT NULL DEFAULT '{}',
    requested_at   timestamptz NOT NULL,             -- when the tag was received
    shift_date     date        NOT NULL,             -- the shift (board) it belongs to
    notice_task    bigint,                           -- outbound task of «Нужна помощь…»
    notice_del_task bigint,                          -- its deletion (-1: nothing to delete)
    answered_at    timestamptz,                      -- the reaction seen
    answered_by    bigint,                           -- the pool account that saw it
    closed_at      timestamptz,                      -- NULL: open
    closed_kind    text,                             -- reaction / manual
    closed_by      bigint,                           -- /fc close: who
    wait_s         integer,                          -- counted seconds to the reaction
    mark           text                              -- bolt green yellow orange red skull blue robot
);
CREATE INDEX fc_requests_open ON fc_requests (chat_id) WHERE closed_at IS NULL;
CREATE INDEX fc_requests_shift ON fc_requests (shift_date, requested_at);
CREATE INDEX fc_requests_notice ON fc_requests (id) WHERE notice_task IS NULL OR (closed_at IS NOT NULL
    AND notice_del_task IS NULL);

-- A board of a shift: published at the start of the shift and every 4 hours; the one before is deleted once the
-- new one is delivered; the last one of a shift stays. task_id: the last task of it (send or edit) - its
-- delivered message and account are where the board is now (an edit may be resent elsewhere, D-FC-3).
CREATE TABLE fc_boards (
    id          bigserial PRIMARY KEY,
    shift_date  date        NOT NULL,
    slot        integer     NOT NULL,
    chat_id     bigint      NOT NULL,
    attempt     integer     NOT NULL DEFAULT 0,
    task_id     bigint,
    msg_id      bigint,
    account_id  bigint,
    plain       text,                                -- the text of the last task
    entities    jsonb,
    edits       integer     NOT NULL DEFAULT 0,
    queued_at   timestamptz,
    delete_task bigint,                              -- its deletion (-1: nothing to delete)
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_date, slot)
);

CREATE TABLE fc_journal (
    id         bigserial PRIMARY KEY,
    request_id bigint,
    board_id   bigint,
    event      text        NOT NULL,
    note       text,
    at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX fc_journal_request ON fc_journal (request_id);
