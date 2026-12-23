-- «Лист рассылок» with buttons and the links by emoji (D-BOT-17, 2026-12-23).
ALTER TABLE bot_content_drafts
    ADD COLUMN elinks   jsonb,       -- the links by emoji, [{"e": "👀", "url": "https://…"}]
    ADD COLUMN edit_run bigint;      -- flow 'edit': the mailing (cbc.runs) that is edited
