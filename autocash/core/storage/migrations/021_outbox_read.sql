-- Outbox: the action "read" (D-OBX-12): the private dialog chat_id is marked read up to target_msg_id; read_after -
-- a send / forward that, delivered, makes such a task (the lowest priority).
ALTER TABLE outbound_tasks ADD COLUMN read_after boolean NOT NULL DEFAULT false;
ALTER TABLE outbound_tasks DROP CONSTRAINT IF EXISTS outbound_tasks_action_check;
ALTER TABLE outbound_tasks
    ADD CONSTRAINT outbound_tasks_action_check
    CHECK (action IN ('send', 'pin', 'delete', 'forward', 'edit', 'react', 'invite', 'read'));
