-- Saved Sync (SVS_readme.md, D-SVS-1): the folder Send of a pool account <-> its Saved Messages.
-- One row per content (sha256) of a file per account: a file sent from the folder ('out') or downloaded into it
-- ('in'). A content known here is never sent or downloaded again - that is what stops the echo.
CREATE TABLE svs_files (
    id          bigserial   PRIMARY KEY,
    account_id  bigint      NOT NULL,
    sha256      text        NOT NULL,
    name        text        NOT NULL,              -- the file name in the folder
    size        bigint      NOT NULL,
    direction   text        NOT NULL CHECK (direction IN ('out', 'in')),
    msg_id      bigint,                            -- the message in Saved Messages, when known
    task_id     bigint,                            -- the Outbox task of an 'out' file
    at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (account_id, sha256)
);
CREATE INDEX svs_files_name ON svs_files (account_id, name) WHERE direction = 'out' AND msg_id IS NULL;
