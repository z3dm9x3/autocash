-- TS: the stages of the opening of a ticket (D-TS-7): requests of a ticket not typed yet (CQ-type: "вывод или
-- депозит?") and of a Q ticket (Q-id: neither an ID nor a trigger came), besides the stages of the types.

ALTER TABLE ts_tickets DROP CONSTRAINT IF EXISTS ts_tickets_case_state_check;
ALTER TABLE ts_tickets ADD CONSTRAINT ts_tickets_case_state_check
    CHECK (case_state ~ '^(WW[1-9]|D[1-9]|[WD][QE]-[a-z]+|CQ-[a-z]+|Q-[a-z]+)$');
