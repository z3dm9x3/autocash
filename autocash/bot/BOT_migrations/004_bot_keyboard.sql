-- The reply keyboard of the old bot (Cash Support: Доступ, Тикеты, Проверка кассы, Полигон, Пушер) stays on the
-- clients of its users (D-BOT-9): the first message of a user to the bot takes it away once; here - who is done.
CREATE TABLE IF NOT EXISTS bot_keyboard_cleared (
    tg_id bigint PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now()
);
-- Who already has the keyboard of this bot («Закрыть обращение»): the old one is gone, ours is not taken away.
INSERT INTO bot_keyboard_cleared (tg_id)
SELECT DISTINCT chat_id FROM outbound_tasks
WHERE rule IN ('bs.handover', 'bot.appeal.open') AND status = 'delivered' AND chat_id > 0
ON CONFLICT (tg_id) DO NOTHING;
