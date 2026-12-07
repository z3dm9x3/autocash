-- Autosup 1.0: the debug mode /asd (customer, 2026-12-07, D-AS-30). A tester (staff or `debug_users`) turns it on in
-- a private dialog with an account of the pool: Autosup 1.0 runs there whatever `accounts` says; its appeals are
-- marked `debug`, never counted, and are deleted by /asd restart and /asd off. The ticket card lives in memory only.

ALTER TABLE as1_appeals ADD COLUMN debug boolean NOT NULL DEFAULT false;

CREATE TABLE as1_debug (
    tg_id       bigint      NOT NULL,          -- the tester
    account_id  bigint      NOT NULL,          -- the account of the dialog
    trace       boolean     NOT NULL DEFAULT false,  -- /asd trace: a line per step to the tester
    fast        boolean     NOT NULL DEFAULT false,  -- /asd fast: short timers
    as_tg       bigint,                        -- /asd as <TGID|MelID>: the deposits of this player too
    as_mel      text,
    since       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tg_id, account_id)
);
