-- Outbox: the action "react" (D-OBX-9): the reaction `text` (one emoji) on the message target_msg_id of chat_id.

ALTER TABLE outbound_tasks DROP CONSTRAINT IF EXISTS outbound_tasks_action_check;
ALTER TABLE outbound_tasks
    ADD CONSTRAINT outbound_tasks_action_check
    CHECK (action IN ('send', 'pin', 'delete', 'forward', 'edit', 'react'));
