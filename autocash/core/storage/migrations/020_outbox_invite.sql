-- Outbox: the action "invite" (D-OBX-11): the account (via_account) adds the user target_msg_id to the group chat_id.

ALTER TABLE outbound_tasks DROP CONSTRAINT IF EXISTS outbound_tasks_action_check;
ALTER TABLE outbound_tasks
    ADD CONSTRAINT outbound_tasks_action_check
    CHECK (action IN ('send', 'pin', 'delete', 'forward', 'edit', 'react', 'invite'));
