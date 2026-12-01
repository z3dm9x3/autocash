-- Outbox: the actions "forward" and "edit", and chains of steps on one account (D-CB-2).
-- forward: the message fwd_msg_id of the chat fwd_chat_id is forwarded to chat_id.
-- edit: target_msg_id in chat_id gets text; only the account that sent the message may edit it.
-- chain: the next steps; after delivery the first one becomes a task of the same account in the same chat,
-- with reply_to = the delivered message when the step says reply_prev. A failed step ends the chain.

ALTER TABLE outbound_tasks DROP CONSTRAINT IF EXISTS outbound_tasks_action_check;
ALTER TABLE outbound_tasks
    ADD CONSTRAINT outbound_tasks_action_check CHECK (action IN ('send', 'pin', 'delete', 'forward', 'edit')),
    ADD COLUMN fwd_chat_id bigint,  -- action forward: the chat of the message
    ADD COLUMN fwd_msg_id  bigint,  -- action forward: the message
    ADD COLUMN chain       jsonb;   -- the next steps, see OBX_tasks.chain_step
