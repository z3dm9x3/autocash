-- «⭐ Content» (D-BOT-10, 2026-12-15): the picture can be one of CBC (its number), not only a file of the dialog.
ALTER TABLE bot_content_drafts ADD COLUMN IF NOT EXISTS cbc_pic integer;
