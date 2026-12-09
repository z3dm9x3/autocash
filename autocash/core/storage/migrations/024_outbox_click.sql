-- Outbox: the action "click" (D-BOT-6) - an account of the pool presses an inline button of a bot (the test drive of
-- the bot: the test player answers the bot by its buttons). target_msg_id - the message with the button in the dialog
-- of the account, text - the data of the button.
ALTER TABLE outbound_tasks DROP CONSTRAINT IF EXISTS outbound_tasks_action_check;
ALTER TABLE outbound_tasks
    ADD CONSTRAINT outbound_tasks_action_check
    CHECK (action IN ('send', 'pin', 'delete', 'forward', 'edit', 'react', 'invite', 'read', 'click'));
