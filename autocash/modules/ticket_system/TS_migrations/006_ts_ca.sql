-- TS: the CA ticket - an appeal written in the non-working hours of the account (D-TS-9; customer 2026-12-01).
--   held         the ticket waits for the morning: C-ticket collects the triggers and codes of its messages but sets
--                no type; Autosup asks «Вопрос актуален?» at the start of the working time; another answer than
--                «нет / спасибо …» releases it (TS_api.release: the type from every message so far), those close it;
--   close_reason why a ticket was closed: ca_closed (the player said the question is not actual), ca_new (a new
--                appeal in the night after the old one went quiet before that night).
-- Case stages of the CA ticket: CQ-actual (asked «Вопрос актуален?»), CE-timeout (no answer), CA-closed.

ALTER TABLE ts_tickets
    ADD COLUMN held         boolean NOT NULL DEFAULT false,
    ADD COLUMN close_reason text;

ALTER TABLE ts_tickets DROP CONSTRAINT IF EXISTS ts_tickets_case_state_check;
ALTER TABLE ts_tickets ADD CONSTRAINT ts_tickets_case_state_check
    CHECK (case_state ~ '^(WW[1-9]|D[1-9]|[WD][QE]-[a-z]+|C[AQE]-[a-z]+|Q-[a-z]+)$');
