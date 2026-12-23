-- Content 4.0 (D-CBC-18, 2026-12-22): named mailings with a free regularity, stopped and started again.
ALTER TABLE cbc.runs DROP CONSTRAINT IF EXISTS runs_state_check;
ALTER TABLE cbc.runs ADD CONSTRAINT runs_state_check
    CHECK (state IN ('ask', 'wait', 'confirm', 'queued', 'paused', 'done', 'failed', 'cancelled'));
ALTER TABLE cbc.runs DROP CONSTRAINT IF EXISTS runs_sched_check;
ALTER TABLE cbc.runs ADD CONSTRAINT runs_sched_check
    CHECK (sched IN ('once', 'weekly', 'monthly', 'daily', 'rule'));
ALTER TABLE cbc.runs
    ADD COLUMN name     text,                         -- the name of the mailing; NULL - made without one
    ADD COLUMN rule     jsonb,                        -- sched 'rule': the regularity (CBC_rule)
    ADD COLUMN gen      integer NOT NULL DEFAULT 0,   -- how many times started again: a part of the keys of its sends
    ADD COLUMN mail_req text CHECK (mail_req IN ('start', 'stop'));  -- /cbc_start, /cbc_stop: done by the next tick

-- The name of a text and of a picture: «<mailing>: текст», «<mailing> пикча».
ALTER TABLE cbc.texts ADD COLUMN title text;
ALTER TABLE cbc.pics ADD COLUMN title text;
