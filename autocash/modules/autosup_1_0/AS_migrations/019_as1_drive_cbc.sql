-- The test drive in the group cbc (D-AS-53): the formatting of the text, a picture of CBC, the button of the bot.
ALTER TABLE as1_drive
    ADD COLUMN entities jsonb,   -- the formatting of `text` as Telethon entity dicts; NULL in cbc: the text as it is
    ADD COLUMN pic_id   int,     -- a picture of CBC (cbc.pics): goes with `text` as its caption
    ADD COLUMN bot_task bigint;  -- click: the Outbox task of the bot under whose message the button is
CREATE OR REPLACE VIEW as1_v_drive AS SELECT * FROM as1_drive;
