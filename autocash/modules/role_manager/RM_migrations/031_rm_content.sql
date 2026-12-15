-- The mark content (D-BOT-10): the user makes the mailings of CB Content in the bot («⭐ Content» of /bot manager).
-- `/urole <TGID> manager content` gives the role manager and the mark; `/urole <TGID> -content` takes the mark off.
-- admin and dev see Content without it.
ALTER TABLE rm_users ADD COLUMN IF NOT EXISTS content boolean NOT NULL DEFAULT false;
CREATE OR REPLACE VIEW rm_v_users AS SELECT * FROM rm_users;
