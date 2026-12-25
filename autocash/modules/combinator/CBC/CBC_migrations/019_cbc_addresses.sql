-- The addresses of Content (D-CBC-28): their names and @usernames come from Telegram; an address added on the site goes
-- by steps - an account of the pool joins the chat, the rights are waited for, a bot gets /start.
ALTER TABLE cbc.content_targets DROP CONSTRAINT IF EXISTS content_targets_status_check;
ALTER TABLE cbc.content_targets
    ADD CONSTRAINT content_targets_status_check
        CHECK (status IN ('ok', 'check', 'invite', 'join', 'request', 'rights', 'start', 'failed')),
    ADD COLUMN username text,                          -- no @
    ADD COLUMN named_at timestamptz,                   -- when Telegram last told the name
    ADD COLUMN site     boolean     NOT NULL DEFAULT false,  -- goes by the steps of the site
    ADD COLUMN invite   text,                          -- the invite link or the @username to join by: a secret
    ADD COLUMN joiner   bigint,                        -- the account that joined or has sent a request
    ADD COLUMN attempt  integer     NOT NULL DEFAULT 0,  -- a new link or «Повторить»: new tasks of the Outbox
    ADD COLUMN step_at  timestamptz NOT NULL DEFAULT now(),  -- in this status since
    ADD COLUMN next_at  timestamptz,                   -- not looked at earlier
    ADD COLUMN error    text,                          -- why it stands or failed, in words
    ADD COLUMN need     jsonb;                         -- status rights: who needs what
-- «Название (айди)» -> «Название»: the id has a line of its own.
UPDATE cbc.content_targets SET title = regexp_replace(title, ' \(-?[0-9]+\)$', '') WHERE raw IS NOT NULL;
