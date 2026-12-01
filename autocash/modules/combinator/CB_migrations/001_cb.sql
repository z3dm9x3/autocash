-- CB: Combinator - one row per /cb command (CB_readme.md).
-- state: wait_next (fwd:next waits for the forwarded message) -> new (to be queued) -> queued (the tasks are in
-- the Outbox) -> done / failed. closed: the status message reached its final text (or can not be edited).

CREATE TABLE cb_runs (
    id             bigserial   PRIMARY KEY,
    trace_id       uuid        NOT NULL UNIQUE,  -- the command message
    chat_id        bigint      NOT NULL,         -- where the command was given; the status goes there
    cmd_msg_id     bigint      NOT NULL,
    cmd_account_id bigint      NOT NULL,         -- the account that received the command
    author         bigint,
    command        text        NOT NULL,         -- the text of the command, parsed again by the worker
    state          text        NOT NULL CHECK (state IN ('wait_next', 'new', 'queued', 'done', 'failed')),
    src_chat       bigint,                       -- the message a fwd step forwards
    src_msg        bigint,
    src_account    bigint,                       -- ids of a basic group / dialog are per account: only it
    target         bigint,                       -- the resolved receiver
    account_id     bigint,                       -- the account that runs every step
    steps          int,
    error          text,
    shown          text,                         -- the status text sent or edited last
    edits          int         NOT NULL DEFAULT 0,
    closed         boolean     NOT NULL DEFAULT false,
    created_at     timestamptz NOT NULL DEFAULT now(),
    queued_at      timestamptz,
    finished_at    timestamptz
);

CREATE INDEX cb_runs_open ON cb_runs (id) WHERE NOT closed;
