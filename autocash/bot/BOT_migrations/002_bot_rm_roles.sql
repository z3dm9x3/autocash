-- Bot (D-BOT-3, customer 2026-12-08): the bot works on the common database of Autocash - the users and their roles are
-- those of Role Manager (rm_users), the bot keeps no list of its own. bot_users (D-BOT-1) is dropped; only the view
-- of the bot stays: /bot role <role> of admin / dev - the flow of which role they see (NULL - their own).

DROP TABLE IF EXISTS bot_users;

CREATE TABLE bot_views (
    tg_id       bigint      PRIMARY KEY,
    view_role   text        NOT NULL CHECK (view_role IN ('user', 'casher', 'support', 'manager', 'admin', 'dev')),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
