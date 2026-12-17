-- Bot (customer 2026-12-16, D-BOT-11): the contact of the kassa (@username from the sheet) in the card of the task.
ALTER TABLE bot_tasks ADD COLUMN IF NOT EXISTS cassa_contact text;
