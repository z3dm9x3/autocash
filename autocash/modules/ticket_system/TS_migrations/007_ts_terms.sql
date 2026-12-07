-- TS: the terms of the appeals (D-TS-10, customer 2026-12-01): the base is cleared of every appeal and ticket and
-- moves to the new names. A backup of the cleared rows: data/backup/ts_<time>/ (CSV).
--   appeal   (ts_appeals)        the player's messages, his dialog with the support (was ts_tickets)
--   category deposit / withdrawal / promo / blocking (was ticket D / WW; Q = no category: NULL, category_reason)
--   class    consultation / problem;   case_type  Сбойчек, Вывод48, ... (a free name for now)
--   stage    the current step of the work (was case_state: C, CA, Q-id, WQ-code, WW1 ...)
--   status   new / in_progress / waiting_casher / waiting_player / done / cancelled / double / reject
--   ticket   (ts_tickets)        the record of a case by its template (was ts_ww_tickets), proofs: ts_ticket_proofs

DELETE FROM protocol_runs WHERE protocol LIKE 'ticket.%' OR protocol LIKE 'appeal.%';
TRUNCATE ts_ww_proofs, ts_ww_tickets, ts_case_journal, ts_ticket_messages, ts_tickets;

-- ---- appeals ----------------------------------------------------------------------------------------------------
ALTER TABLE ts_tickets RENAME TO ts_appeals;
ALTER INDEX ts_tickets_one_open RENAME TO ts_appeals_one_open;
ALTER INDEX ts_tickets_to_decide RENAME TO ts_appeals_to_decide;
ALTER INDEX ts_tickets_opened RENAME TO ts_appeals_opened;
ALTER INDEX ts_tickets_case_wait RENAME TO ts_appeals_stage_wait;

ALTER TABLE ts_appeals DROP CONSTRAINT ts_tickets_ticket_check;
ALTER TABLE ts_appeals DROP CONSTRAINT ts_tickets_reason_check;
ALTER TABLE ts_appeals DROP CONSTRAINT ts_tickets_case_state_check;
ALTER TABLE ts_appeals DROP CONSTRAINT ts_tickets_state_check;
ALTER TABLE ts_appeals RENAME COLUMN ticket TO category;
ALTER TABLE ts_appeals RENAME COLUMN reason TO category_reason;
ALTER TABLE ts_appeals RENAME COLUMN case_state TO stage;
ALTER TABLE ts_appeals RENAME COLUMN case_at TO stage_at;
ALTER TABLE ts_appeals RENAME COLUMN case_asked_at TO stage_asked_at;
ALTER TABLE ts_appeals RENAME COLUMN case_deadline TO stage_deadline;
ALTER TABLE ts_appeals RENAME COLUMN case_code TO ww_code;
ALTER TABLE ts_appeals RENAME COLUMN case_msg_id TO ww_code_msg;
ALTER TABLE ts_appeals RENAME COLUMN case_order_chat TO ww_order_chat;
ALTER TABLE ts_appeals RENAME COLUMN case_order_msg TO ww_order_msg;
ALTER TABLE ts_appeals
    ADD CONSTRAINT ts_appeals_state_check CHECK (state IN ('open', 'closed')),
    ADD CONSTRAINT ts_appeals_category_check CHECK (category IN ('deposit', 'withdrawal', 'promo', 'blocking')),
    ADD CONSTRAINT ts_appeals_category_reason_check CHECK (category_reason IN ('triggers', 'mixed', 'none', 'code')),
    ADD CONSTRAINT ts_appeals_stage_check
        CHECK (stage ~ '^(WW[1-9]|D[1-9]|[WD][QE]-[a-z]+|C[AQE]-[a-z]+|Q-[a-z]+)$'),
    ADD COLUMN class     text CHECK (class IN ('consultation', 'problem')),
    ADD COLUMN case_type text,
    ADD COLUMN status    text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'in_progress', 'waiting_casher',
                                                                     'waiting_player', 'done', 'cancelled', 'double',
                                                                     'reject'));

ALTER TABLE ts_ticket_messages RENAME TO ts_appeal_messages;
ALTER TABLE ts_appeal_messages RENAME COLUMN ticket_id TO appeal_id;
ALTER INDEX ts_ticket_messages_ticket RENAME TO ts_appeal_messages_appeal;

ALTER TABLE ts_case_journal RENAME TO ts_stage_journal;
ALTER TABLE ts_stage_journal RENAME COLUMN ticket_id TO appeal_id;
ALTER TABLE ts_stage_journal RENAME COLUMN state TO stage;
ALTER INDEX ts_case_journal_ticket RENAME TO ts_stage_journal_appeal;

-- ---- tickets ----------------------------------------------------------------------------------------------------
ALTER TABLE ts_ww_tickets RENAME TO ts_tickets;
ALTER TABLE ts_tickets RENAME COLUMN ticket_id TO appeal_id;
ALTER INDEX ts_ww_tickets_tg RENAME TO ts_tickets_tg;
ALTER TABLE ts_ww_proofs RENAME TO ts_ticket_proofs;
ALTER TABLE ts_ticket_proofs RENAME COLUMN ww_id TO ticket_id;
