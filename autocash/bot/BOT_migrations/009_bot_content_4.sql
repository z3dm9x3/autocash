-- «⭐ Content» 4.0 (D-BOT-16, 2026-12-22): the draft of a named mailing.
ALTER TABLE bot_content_drafts
    ADD COLUMN flow     text,        -- NULL - 3.0; once - «Один раз»; mail - «Рассылка»
    ADD COLUMN name     text,        -- mail: the name of the mailing
    ADD COLUMN rule     jsonb,       -- mail: the regularity as typed (a spec), then with its start (CBC_rule)
    ADD COLUMN cbc_text integer;     -- mail: the text of CBC chosen; NULL - a new one, kept with the name
