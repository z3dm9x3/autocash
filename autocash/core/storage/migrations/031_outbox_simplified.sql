-- Outbox: a task whose send failed in our own code goes again without its optional parts (TZ-09, D-OBX-15):
-- formatting, buttons, media / file, reply, pin after the send, the chain.
ALTER TABLE outbound_tasks ADD COLUMN IF NOT EXISTS simplified boolean NOT NULL DEFAULT false;
