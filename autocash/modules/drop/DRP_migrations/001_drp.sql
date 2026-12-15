-- Drop (DRP_readme.md, D-DRP-1), formerly Saved Sync (SVS, D-SVS-1): the folder Send of a pool account <-> its
-- Saved Messages. The module was renamed on 2026-12-14: its table svs_files (migration saved_sync/001_svs.sql) is
-- renamed to drp_files where it is; a new database gets drp_files at once.
-- One row per content (sha256) of a file per account: a file sent from the folder ('out') or downloaded into it
-- ('in'). A content known here is never sent or downloaded again - that is what stops the echo.
DO $$
BEGIN
    IF to_regclass('svs_files') IS NOT NULL AND to_regclass('drp_files') IS NULL THEN
        ALTER TABLE svs_files RENAME TO drp_files;
        ALTER INDEX IF EXISTS svs_files_name RENAME TO drp_files_name;
        ALTER SEQUENCE IF EXISTS svs_files_id_seq RENAME TO drp_files_id_seq;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS drp_files (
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
CREATE INDEX IF NOT EXISTS drp_files_name ON drp_files (account_id, name) WHERE direction = 'out' AND msg_id IS NULL;

-- ТЗ (D-DRP-1): a text «тз …» in the Saved Messages -> the file tz-N.txt. One row per message: a repeat of the
-- event (a retry, a recovery) does not make a second file.
CREATE TABLE IF NOT EXISTS drp_tz (
    account_id  bigint      NOT NULL,
    msg_id      bigint      NOT NULL,
    name        text        NOT NULL,              -- tz-N.txt
    at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, msg_id)
);
