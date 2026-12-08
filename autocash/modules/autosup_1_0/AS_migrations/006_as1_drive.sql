-- Autosup 1.0: the test drive (customer 2026-12-08, D-AS-34). A tester (a person or Claude) puts a message here with
-- AS_cli say; the running Autosup 1.0 sends it through the Outbox from `account_id` to `chat_id` - only between the
-- accounts of `drive_accounts` (a test player and the account under test) or into a group with the role asdebug or
-- tech. Anything else is refused (`error`).

CREATE TABLE as1_drive (
    id          bigserial   PRIMARY KEY,
    account_id  bigint      NOT NULL,          -- who writes (an account of the pool)
    chat_id     bigint      NOT NULL,          -- to whom: a TGID (private) or a group (-100…)
    text        text        NOT NULL,
    reply_to    bigint,
    created_at  timestamptz NOT NULL DEFAULT now(),
    done_at     timestamptz,
    task_id     bigint,                        -- outbound_tasks.id
    error       text
);
CREATE INDEX as1_drive_new ON as1_drive (id) WHERE done_at IS NULL;
