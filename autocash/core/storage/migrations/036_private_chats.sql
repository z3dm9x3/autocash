-- For the chats of Autosup 1.5 (D-AS-55): the order of the deletions, and the tasks of a private dialog by their message.
ALTER TABLE message_deletions ADD COLUMN IF NOT EXISTS id bigserial;
CREATE UNIQUE INDEX IF NOT EXISTS message_deletions_id ON message_deletions (id);
CREATE INDEX IF NOT EXISTS outbound_private_delivered ON outbound_tasks (chat_id, delivered_msg_id)
    WHERE chat_id > 0 AND delivered_msg_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS outbound_private_deleted ON outbound_tasks (chat_id, target_msg_id)
    WHERE chat_id > 0 AND action = 'delete';
