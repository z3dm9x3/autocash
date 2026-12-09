-- Outbox: a send of a file from the disk of the machine (Saved Sync, D-SVS-1).
-- file_path: the absolute path of the file; it is uploaded at the send and goes as a document with its own name,
-- `text` is its caption. The task keeps the path only: the file must still be there when the task is sent.

ALTER TABLE outbound_tasks
    ADD COLUMN file_path text;
