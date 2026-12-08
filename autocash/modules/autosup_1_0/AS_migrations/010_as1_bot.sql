-- AS 1.0: appeals opened in the Telegram bot of Autosup (D-BOT-2, 2026-12-08). The bot (module `bot`) opens them by
-- the buttons «Позвать оператора» / «Почему меня заблокировали?» through AS_api: account_id is the bot, the status
-- `operator` at once (the engine does not lead them, it only keeps the messages); the bot closes them itself
-- («Закрыть обращение»), the idle sweep of operator appeals passes them by.
-- origin: pool - a private dialog of an account of the pool; bot - the bot.

ALTER TABLE as1_appeals ADD COLUMN origin text NOT NULL DEFAULT 'pool' CHECK (origin IN ('pool', 'bot'));
