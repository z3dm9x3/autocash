-- Content of the bot (D-BOT-10): mailings made in the bot («⭐ Content» of /bot manager) are runs of CBC with
-- how = 'content' (kind post, made confirmed: state queued). The text is ready (the link is already in it); a
-- channel gets the link as a button «Участвовать».

-- The addresses of Content. Added by a migration for now (knowledge/tasks.md: a way to add them).
CREATE TABLE cbc.content_targets (
    code       text PRIMARY KEY,
    title      text NOT NULL,                     -- the button in the bot
    kind       text NOT NULL CHECK (kind IN ('bot', 'channel')),  -- bot: a user account sends, then the command
    chat_ref   text NOT NULL,                     -- @username or a marked id
    link       text,                              -- «Стандартная ссылка»
    sort       int  NOT NULL DEFAULT 0,
    active     boolean NOT NULL DEFAULT true
);
INSERT INTO cbc.content_targets (code, title, kind, chat_ref, link, sort) VALUES
    ('rucash_bot', 'RUCASH Bot', 'bot', '@mbkassa_rucash_bot', 'https://t.me/mbkassa_rucash_bot', 1),
    ('promo4', 'RUCASH Promo #4', 'channel', '-1005881300389', 'https://t.me/mbkassa_rucash_bot', 2),
    ('promo5', 'TESTCASH Promo #5', 'channel', '-1005865745040', 'https://t.me/mbkassa_rucash_bot', 3)
ON CONFLICT (code) DO NOTHING;

ALTER TABLE cbc.runs
    ADD COLUMN ctarget    text,                   -- content: the code of the address
    ADD COLUMN button_url text,                   -- content to a channel: the link of the button
    ADD COLUMN cancel_req bigint;                 -- content: «N отмена» in the bot, by this TGID; done by CBC

-- A picture of Content comes from the dialog of the bot: the account that reads it there makes its card in cbcdb.
ALTER TABLE cbc.pics ADD COLUMN src_account bigint;
