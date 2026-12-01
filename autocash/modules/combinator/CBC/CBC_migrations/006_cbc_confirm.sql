-- CBC: «Отправляем? да / нет» before a send (D-CBC-16): a preview of the post and a question in the group; the run
-- waits in the state `confirm` for the answer of a staff member.

ALTER TABLE cbc.runs DROP CONSTRAINT IF EXISTS runs_state_check;
ALTER TABLE cbc.runs ADD CONSTRAINT runs_state_check
    CHECK (state IN ('ask', 'wait', 'confirm', 'queued', 'done', 'failed', 'cancelled'));
ALTER TABLE cbc.runs
    ADD COLUMN confirm_at   timestamptz,          -- the preview was asked for
    ADD COLUMN confirmed_by bigint;               -- who answered «да»

-- The message a message answers: «да» / «нет» is taken as the answer to the question it replies to.
ALTER TABLE cbc.inbox ADD COLUMN reply_to bigint;
