-- TS: the ticket of a withdrawal (D-TS-8, TS_readme.md; customer 2026-12-01).
-- Made by the operator's «проверяю заявку» in the dialog of a WW ticket at WW2 (Autosup, AS_check): the withdrawal
-- the player asks about, the deposits that pay it (orders_match) and the proofs. Kept here first; Autosup publishes
-- it in the group with the role ts.
--   visible: TicketID, MelID, the date of the withdrawal, the amount (may be changed later), the codes, the kassa,
--            the requisite (normal form), paid, matched, the deposits, proof (texts) and proof_check (files);
--   hidden:  PlayerID, the author account, created / updated, closed, the source (L1 Chat), VIP (not yet: «-»).

CREATE TABLE ts_ww_tickets (
    id           bigserial   PRIMARY KEY,
    code         text        NOT NULL UNIQUE,         -- TicketID: DDMM-GHHMM-SW (TS_wwticket.ticket_code)
    ticket_id    bigint      NOT NULL UNIQUE REFERENCES ts_tickets (id),  -- the ticket of the player (one each)
    tg_id        bigint      NOT NULL,
    mel_id       text,
    player_id    bigint,
    account_id   bigint      NOT NULL,                -- Author: the account the ticket was made through
    withdraw_at  timestamptz,                         -- the card of the withdrawal (not the request of the player)
    amount       numeric(16, 2),                      -- Ammout: the sum of the withdrawals; may be changed later
    cards_amount numeric(16, 2),                      -- the sum of the cards as found
    codes        text[]      NOT NULL DEFAULT '{}',   -- Withdraw: the codes of every withdrawal of the group
    cards        jsonb       NOT NULL DEFAULT '[]',   -- [[chat, msg], ...] the cards of the group
    kassa        text,
    req          text,                                -- the requisite in its normal form
    paid         numeric(16, 2) NOT NULL DEFAULT 0,
    paid_full    boolean     NOT NULL DEFAULT false,  -- Paid «+»
    matched      boolean     NOT NULL DEFAULT false,  -- Metch? «+»: the requisite was given to a deposit
    deposit_ids  bigint[]    NOT NULL DEFAULT '{}',   -- Metch deposit id
    match_note   text,                                -- why nothing was matched (before the update, Top Pay ...)
    source       text        NOT NULL DEFAULT 'L1 Chat',
    vip          text        NOT NULL DEFAULT '-',
    closed       boolean     NOT NULL DEFAULT false,
    closed_at    timestamptz,
    post_chat    bigint,                              -- the group ts it was published in
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ts_ww_tickets_tg ON ts_ww_tickets (tg_id);

-- Proofs: a message somebody answered with the TicketID in a group dop / ww / tech / ts. A picture or a PDF
-- (any file) -> proof_check, anything else -> proof.
CREATE TABLE ts_ww_proofs (
    id         bigserial   PRIMARY KEY,
    ww_id      bigint      NOT NULL REFERENCES ts_ww_tickets (id),
    kind       text        NOT NULL CHECK (kind IN ('proof', 'proof_check')),
    chat_id    bigint      NOT NULL,
    msg_id     bigint      NOT NULL,                  -- the proof
    reply_msg  bigint      NOT NULL,                  -- the answer with the TicketID
    author     bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (ww_id, chat_id, msg_id)
);
