-- TS: the case of a ticket - the stage of the flow of its type (D-TS-6, TS_readme.md).
-- <type>1..<type>9: stages (WW1, WW2, D1 ...); <letter>Q-<what>: a request to the player waiting for his answer
-- (WQ-id, WQ-code); <letter>E-<what>: an error (WE-permission, WE-timeout). C and Q tickets have no stages.

ALTER TABLE ts_tickets
    ADD COLUMN case_state      text CHECK (case_state ~ '^(WW[1-9]|D[1-9]|[WD][QE]-[a-z]+)$'),
    ADD COLUMN case_at         timestamptz,   -- the case came to this stage
    ADD COLUMN case_asked_at   timestamptz,   -- the request of the stage was queued
    ADD COLUMN case_deadline   timestamptz,   -- a request: no answer by then -> <letter>E-timeout
    ADD COLUMN case_code       text,          -- WW: the withdrawal code the player sent
    ADD COLUMN case_msg_id     bigint,        -- WW: his message with the code
    ADD COLUMN case_order_chat bigint,        -- WW: the card of the withdrawal found (orders_withdrawals)
    ADD COLUMN case_order_msg  bigint;
CREATE INDEX ts_tickets_case_wait ON ts_tickets (case_deadline) WHERE case_deadline IS NOT NULL;

-- Every change of the case (observability, P-6).
CREATE TABLE ts_case_journal (
    id        bigserial   PRIMARY KEY,
    ticket_id bigint      NOT NULL REFERENCES ts_tickets (id),
    state     text        NOT NULL,
    code      text,
    msg_id    bigint,
    note      text,
    at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ts_case_journal_ticket ON ts_case_journal (ticket_id, at);
