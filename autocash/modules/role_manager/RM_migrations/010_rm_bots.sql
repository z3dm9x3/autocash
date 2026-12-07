-- RM: a user Telegram calls a bot (D-AS-12): remembered from the first message that carries the flag (sender_role
-- bot), so Autosup never answers it (no away, no tickets) even when a later update comes without the flag.

ALTER TABLE rm_users ADD COLUMN is_bot boolean NOT NULL DEFAULT false;
CREATE INDEX rm_users_bots ON rm_users (tg_id) WHERE is_bot;
