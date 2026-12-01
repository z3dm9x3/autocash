-- Outbox: an edit that may be resent (D-FC-3). When the account that sent the message can not edit it for long
-- (paused by a FloodWait, restricted, lost: `outbox.edit_resend_after_s`) or the message is gone, the Outbox
-- sends the new text as a new message from another account of the chat and deletes the old one. The task ends
-- delivered with the new message (delivered_msg_id) and the account that sent it (account_id).
-- edit: an edit may carry its formatting as is (entities, D-FC-4).

ALTER TABLE outbound_tasks
    ADD COLUMN may_resend boolean NOT NULL DEFAULT false;
