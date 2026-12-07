-- Outbox: a forward through the group bufferbox (D-OBX-10, OBX_bufferbox.py).
-- A forward bound to an account that is not in the group of the message: another account of that group forwards
-- the message to bufferbox (the relay task), the account of the task reacts on the copy, forwards it on and the
-- copy is deleted after the delivery (a task of the lowest priority).
--   relay_task  - the forward task: its relay task (to bufferbox);
--   relay_for   - the relay task: the forward task it serves;
--   relay_chat / relay_msg - the copy in bufferbox (set when the relay is delivered; fwd_* point to it then);
--   relay_src_chat / relay_src_msg - the message the forward was made for (kept for the trace);
--   relay_reacted - the reaction on the copy is done.

ALTER TABLE outbound_tasks
    ADD COLUMN relay_task     bigint,
    ADD COLUMN relay_for      bigint,
    ADD COLUMN relay_chat     bigint,
    ADD COLUMN relay_msg      bigint,
    ADD COLUMN relay_src_chat bigint,
    ADD COLUMN relay_src_msg  bigint,
    ADD COLUMN relay_reacted  boolean NOT NULL DEFAULT false;
CREATE INDEX outbound_tasks_relay_for ON outbound_tasks (relay_for) WHERE relay_for IS NOT NULL;
