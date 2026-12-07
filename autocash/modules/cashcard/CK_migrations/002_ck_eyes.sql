-- CK: 👀 of a pool account on a request card in a group of a kassa sends it into the group `sup` (customer
-- 2026-12-04, D-CK-6): a deposit becomes a card of Cashcard (once per deposit, the triangle and the card with the
-- receipt are one request), a withdrawal is forwarded as is. 👀 taken back from all cards of the request: the card
-- (the forward) is deleted from `sup`.

-- The 👀 that stand now: one per message and account.
CREATE TABLE ck_eyes_marks (
    chat_id     bigint      NOT NULL,
    msg_id      bigint      NOT NULL,
    account_id  bigint      NOT NULL,
    order_key   text        NOT NULL,              -- d:<deposit_id> / w:<chat_id>:<msg_id>
    at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, msg_id, account_id)
);
CREATE INDEX ck_eyes_marks_order ON ck_eyes_marks (order_key);

-- A request in `sup` by 👀: alive while removed_at IS NULL; a new 👀 after the removal brings it back (lives + 1).
CREATE TABLE ck_eyes (
    order_key    text        PRIMARY KEY,
    kind         text        NOT NULL CHECK (kind IN ('deposit', 'withdrawal')),
    sup_chat     bigint      NOT NULL,
    src_chat     bigint      NOT NULL,             -- the card 👀 was put on first
    src_msg      bigint      NOT NULL,
    src_account  bigint,
    card_id      bigint,                           -- a deposit: the card of Cashcard
    fwd_task     bigint,                           -- a withdrawal: the forward
    del_task     bigint,                           -- a withdrawal: the delete of the forward
    lives        int         NOT NULL DEFAULT 1,
    created_at   timestamptz NOT NULL DEFAULT now(),
    removed_at   timestamptz
);

ALTER TABLE ck_cards ADD COLUMN removed_at timestamptz;  -- 👀 taken back: the card is deleted, not «решено»
