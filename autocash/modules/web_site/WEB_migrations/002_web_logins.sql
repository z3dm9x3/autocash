-- The login of the site by Telegram (D-WEB-11): the site asks, the module `web_site` sends the code from Dmitry's account.
-- The codes are kept only as an HMAC with the key of the file `web_login.key` of the data folder.
CREATE TABLE web_logins (
    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind       text        NOT NULL CHECK (kind IN ('code', 'once')),
    username   text        NOT NULL,               -- as typed, lower case, no @
    browser    text,                               -- code: SHA-256 of the cookie of the browser that asked
    ip         text,
    tg_id      bigint,
    state      text        NOT NULL DEFAULT 'new'
               CHECK (state IN ('new', 'sending', 'sent', 'used', 'refused', 'failed', 'cancelled')),
    secret     text,
    tries      integer     NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    made_at    timestamptz,                        -- the code was given to the Outbox
    expires_at timestamptz,
    hidden     boolean     NOT NULL DEFAULT false  -- the code is erased from the task of the Outbox
);
CREATE INDEX web_logins_browser ON web_logins (browser, id DESC);
CREATE INDEX web_logins_person ON web_logins (tg_id, made_at);
CREATE INDEX web_logins_open ON web_logins (id) WHERE state IN ('new', 'sending') OR NOT hidden;

CREATE TABLE web_login_sessions (
    key        text        PRIMARY KEY,            -- SHA-256 of the cookie
    tg_id      bigint      NOT NULL,
    username   text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX web_login_sessions_person ON web_login_sessions (tg_id);

CREATE TABLE web_login_events (                          -- what the site tells the group logs
    id    bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind  text        NOT NULL CHECK (kind IN ('login', 'ban', 'access')),
    tg_id bigint,
    ip    text,
    text  text        NOT NULL DEFAULT '',
    at    timestamptz NOT NULL DEFAULT now(),
    told  boolean     NOT NULL DEFAULT false
);
CREATE INDEX web_login_events_new ON web_login_events (id) WHERE NOT told;

ALTER TABLE web_commands ADD COLUMN tg_id bigint;  -- who is signed in; NULL - the login by the password
