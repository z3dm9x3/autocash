-- Bot (D-BOT-1, 2026-12-08): the users of the Telegram bot of Autosup and their roles in the bot.
-- A user who writes to the bot for the first time is stored as `user`; OWNER_ID of the bot .env is always `dev`.
-- `role` is the real role (rights); `view_role` - the role the person looks at the bot as (/bot role <role>,
-- admin and dev only), NULL - as the real one.

CREATE TABLE bot_users (
    tg_id         bigint      PRIMARY KEY,
    username      text,
    first_name    text,
    role          text        NOT NULL DEFAULT 'user'
                  CHECK (role IN ('user', 'casher', 'support', 'manager', 'admin', 'dev')),
    view_role     text
                  CHECK (view_role IN ('user', 'casher', 'support', 'manager', 'admin', 'dev')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    last_seen_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX bot_users_username ON bot_users (lower(username));
