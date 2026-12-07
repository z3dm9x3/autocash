-- Outbox: a send of a text file (SS /history, D-SS-13).
-- file_name / file_text: the message is a document with this name and this content (UTF-8 text); `text` is its
-- caption. Kept in the task, so a file waiting in the queue survives a restart like any other task.

ALTER TABLE outbound_tasks
    ADD COLUMN file_name text,
    ADD COLUMN file_text text;
