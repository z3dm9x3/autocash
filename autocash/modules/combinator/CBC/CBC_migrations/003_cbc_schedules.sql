-- CBC: regular posts, standard times, the copy of the template, deleting what was taken (D-CBC-11).

-- The schedule of a post: once / weekly / monthly / daily. `run_at` is the moment of its current send.
ALTER TABLE cbc.runs
    ADD COLUMN sched      text CHECK (sched IN ('once', 'weekly', 'monthly', 'daily')),
    ADD COLUMN sday       int,                    -- weekly: 0 (mon) .. 6; monthly: the day of the month
    ADD COLUMN son        date,                   -- once: the date
    ADD COLUMN year_given boolean NOT NULL DEFAULT true,
    ADD COLUMN clock      text[],                 -- hh:mm of a day; NULL: the standard time `std`, as it is now
    ADD COLUMN std        int,                    -- the standard time stN
    ADD COLUMN missing    boolean NOT NULL DEFAULT false,  -- run_at stands for a day the month has not
    -- The template as it was at the command: numbers of templates are used again (D-CBC-9).
    ADD COLUMN plain      text,
    ADD COLUMN entities   jsonb,
    ADD COLUMN media_chat bigint,                 -- where the picture is read: the channel, or the copy
    ADD COLUMN media_msg  bigint,
    ADD COLUMN sent       int NOT NULL DEFAULT 0,
    ADD COLUMN failed     int NOT NULL DEFAULT 0,
    ADD COLUMN last_at    timestamptz,            -- the moment of the last send done
    ADD COLUMN last_error text,                   -- the error of the last send that failed
    ADD COLUMN removed    text;                   -- a message of the group that could not be deleted

-- Every send of a post: delivered, failed or skipped (a moment Autocash was down at).
CREATE TABLE cbc.sends (
    run_id   bigint NOT NULL,
    at       timestamptz NOT NULL,
    ok       boolean NOT NULL,
    error    text,
    done_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, at)
);

-- Standard times: /cbc addtime N hh:mm, hh:mm -> stN.
CREATE TABLE cbc.times (
    n          int PRIMARY KEY,
    clock      text[] NOT NULL,
    author     bigint NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Templates: how many УЧАСТВОВАТЬ became the link (no other link in the text).
ALTER TABLE cbc.texts ADD COLUMN words int NOT NULL DEFAULT 0;
