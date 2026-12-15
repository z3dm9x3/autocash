-- Outbox (D-OBX-16): who of the pool writes the task - 'user' (an account), 'bot' or 'any'. NULL: the module did not
-- say; the Outbox takes outbox.sender of the config, else the natural rule (buttons - bot, react - user, else any).
ALTER TABLE outbound_tasks ADD COLUMN IF NOT EXISTS sender text;
