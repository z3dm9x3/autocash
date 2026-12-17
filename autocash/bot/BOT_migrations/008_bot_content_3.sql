-- «⭐ Content» 3.0 (D-BOT-12, 2026-12-17): the dialog also in the work group cbc (no check of the role there); the text
-- is forwarded to cbcdb by a user account of the pool; several dates / days / times in one mailing.
ALTER TABLE bot_content_drafts
    ADD COLUMN chat_id     bigint,           -- the group cbc of the dialog; NULL - the dialog with the bot
    ADD COLUMN src_account bigint,           -- group: the user account that reads the group (its numbers of messages)
    ADD COLUMN text_msg    bigint,           -- group: the message with the text (in the numbers of `src_account`)
    ADD COLUMN fwd_key     text,             -- group: the forward of the text to cbcdb (the dedup key of the Outbox)
    ADD COLUMN dates       date[]  NOT NULL DEFAULT '{}',   -- once: the dates
    ADD COLUMN days        int[]   NOT NULL DEFAULT '{}',   -- weekly: the days, 0 (mon) .. 6
    ADD COLUMN clocks      text[]  NOT NULL DEFAULT '{}';   -- once / weekly: the times hh:mm
