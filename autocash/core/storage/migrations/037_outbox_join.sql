-- Outbox: the action "join" (D-OBX-25): the account (via_account, chat_id is its own id) joins the group or the channel
-- of `text` - an invite link or a @username. `result_chat_id` - the marked id of the chat it is in after that.
ALTER TABLE outbound_tasks DROP CONSTRAINT IF EXISTS outbound_tasks_action_check;
ALTER TABLE outbound_tasks
    ADD CONSTRAINT outbound_tasks_action_check
    CHECK (action IN ('send', 'pin', 'delete', 'forward', 'edit', 'react', 'invite', 'read', 'click', 'join'));
ALTER TABLE outbound_tasks ADD COLUMN IF NOT EXISTS result_chat_id bigint;
