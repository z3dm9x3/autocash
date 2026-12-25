-- Outbox (D-OBX-23): a send that Autocash treats as typed by a person from that account (the test drive in cbc): it is
-- not marked as own (origin human) and comes to the Gateway from its sender too (the echo).
ALTER TABLE outbound_tasks ADD COLUMN IF NOT EXISTS as_human boolean NOT NULL DEFAULT false;
