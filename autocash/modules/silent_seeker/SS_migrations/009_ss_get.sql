-- SS: «get» (D-SS-12): a queue of file downloads from the history of a chat (SS_cli get); the running Autocash saves
-- them to a folder of the machine. Reads only; nothing is written to Telegram.
CREATE TABLE ss_gets (
    id         bigserial   PRIMARY KEY,
    chat_id    bigint      NOT NULL,
    ext        text        NOT NULL,
    dir        text        NOT NULL,
    days       numeric     NOT NULL DEFAULT 60,
    state      text        NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'done', 'failed')),
    result     text,
    created_at timestamptz NOT NULL DEFAULT now(),
    done_at    timestamptz
);
