-- Outbox: buttons of a message of a bot account (D-BOT-2).
-- markup: {"inline": [[{"text": "...", "data": "..."}], ...]} - buttons under the message (a press comes back as
-- the event "callback"); {"keyboard": [["..."], ...]} - the reply keyboard (a press is a text message);
-- {"remove": true} - the reply keyboard is taken away. Only a bot account may send it.

ALTER TABLE outbound_tasks ADD COLUMN markup jsonb;
