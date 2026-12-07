-- CK - Cashcard (customer, 2026-12-02, D-CK-1..5): a deposit request forwarded into a group with the role
-- `failcheck` or `sup` becomes a short card for the kassa; the answer of an operator is its reason, "+" of a
-- manager closes it. `sup` also has a pinned board of the open cards and a daily report into the group `ts`.

CREATE TABLE ck_cards (
    id            bigserial   PRIMARY KEY,
    chat_id       bigint      NOT NULL,
    role          text        NOT NULL CHECK (role IN ('failcheck', 'sup')),
    src_msg_id    bigint      NOT NULL,            -- the forwarded request (deleted once the card is made)
    src_account   bigint,                          -- the account that saw it
    author        bigint,                          -- who forwarded it
    deposit_id    bigint,
    mel_id        text,
    tg_id         bigint,
    tg_name       text,
    deposits_ok   int,                             -- «Успешных депозитов» of the request
    kassa         text,                            -- the kassa by orders, else the method of the request
    amount        numeric,
    reason        text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    closed_at     timestamptz,
    closed_by     bigint,
    card_task     bigint,                          -- the task that sends the card
    card_msg_id   bigint,                          -- where the card is now (the last delivered task)
    card_account  bigint,
    edit_task     bigint,                          -- the last edit
    plain         text,                            -- the text last given to the Outbox
    queued_at     timestamptz,
    edits         int         NOT NULL DEFAULT 0,
    UNIQUE (chat_id, src_msg_id)
);
CREATE INDEX ck_cards_open ON ck_cards (chat_id) WHERE closed_at IS NULL;
CREATE INDEX ck_cards_msg ON ck_cards (chat_id, card_msg_id);

-- Messages to delete: the request, the reason, the "+". A failed delete (no rights) is told to `logs` by the Outbox.
CREATE TABLE ck_trash (
    id          bigserial   PRIMARY KEY,
    chat_id     bigint      NOT NULL,
    msg_id      bigint      NOT NULL,
    account_id  bigint,
    kind        text        NOT NULL,              -- request / reason / plus
    card_id     bigint,
    task_id     bigint,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (chat_id, msg_id)
);

-- The board of a sup group: one per slot of the day (07:00, 12:00, 17:00, 22:00 MSK by default).
CREATE TABLE ck_boards (
    id           bigserial   PRIMARY KEY,
    chat_id      bigint      NOT NULL,
    day          date        NOT NULL,
    slot         int         NOT NULL,
    attempt      int         NOT NULL DEFAULT 0,
    task_id      bigint,
    msg_id       bigint,
    account_id   bigint,
    plain        text,
    entities     jsonb,
    queued_at    timestamptz,
    edits        int         NOT NULL DEFAULT 0,
    delete_task  bigint,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (chat_id, day, slot)
);

-- The daily report of the sup cards into the group `ts`: once per day.
CREATE TABLE ck_reports (
    day        date        PRIMARY KEY,
    chat_id    bigint,
    task_id    bigint,
    text       text,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- /ck on|off per group; no row: the default of the role (config `default_on`).
CREATE TABLE ck_groups (
    chat_id     bigint      PRIMARY KEY,
    enabled     boolean     NOT NULL,
    changed_by  bigint,
    changed_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ck_journal (
    id       bigserial   PRIMARY KEY,
    at       timestamptz NOT NULL DEFAULT now(),
    card_id  bigint,
    board_id bigint,
    event    text        NOT NULL,
    note     text
);
