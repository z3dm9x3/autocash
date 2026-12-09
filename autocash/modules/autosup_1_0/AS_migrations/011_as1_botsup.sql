-- AS 1.0: botsup - the appeals of the Telegram bot led by this engine (D-BOT-5, D-BOT-6, 2026-12-08).
--
-- 1. A transition may be of one origin only: `origin` '*' - every appeal (all the transitions so far), 'bot' - the
--    appeals of the bot. The engine takes the one of the origin of the appeal first (exact result, then '*').
-- 2. The stages of the bot (BS-…): the MelID of the player asked as «Ваш ID — …?» (no - the right one, kept in players),
--    the order of the player offered «Обращаетесь по заявке …?» before the receipt or the code is asked; a credited
--    deposit, a cancelled one and a paid withdrawal are answered, not handed to the operator.
-- 3. The test drive: an account of the pool may press a button of the bot (action click) and every message of the drive
--    may carry its Outbox priority (the tests - 10, the lowest).

ALTER TABLE as1_transitions ADD COLUMN origin text NOT NULL DEFAULT '*' CHECK (origin IN ('*', 'pool', 'bot'));
ALTER TABLE as1_transitions DROP CONSTRAINT as1_transitions_pkey;
ALTER TABLE as1_transitions ADD PRIMARY KEY (stage, result, origin);

INSERT INTO as1_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
  ('BS-MEL',           2, NULL, 'бот: известен ли MelID игрока', 'bs_mel', '{}', NULL, NULL, NULL),
  ('BS-MEL-CONFIRM',   2, NULL, 'бот: «Ваш ID — …?»', 'ask', '{"text": "Ваш ID — {mel}?"}', 'yes', 7200, NULL),
  ('BS-MEL-ASK',       2, NULL, 'бот: запрос ID (MelID)', 'ask',
   '{"text": "Пришлите ваш ID — номер игрового счёта"}', 'any', 7200, NULL),
  ('BS-MEL-SAVE',      2, NULL, 'бот: ID из ответа игрока — в players', 'bs_mel_save', '{}', NULL, NULL, NULL),
  ('BS-MEL-OK',        2, NULL, 'бот: ID подтверждён', 'bs_mel_ok', '{}', NULL, NULL, NULL),
  ('BS-DOP-CAND',      3, NULL, 'бот: последняя заявка игрока', 'bs_dop_candidate', '{"hours": 24}', NULL, NULL, NULL),
  ('BS-DOP-CONFIRM',   3, NULL, 'бот: «Обращаетесь по заявке …?»', 'ask',
   '{"text": "Обращаетесь по заявке {order}?"}', 'yes', 7200, NULL),
  ('BS-DOP-TAKE',      3, NULL, 'бот: заявка подтверждена игроком', 'bs_take', '{}', NULL, NULL, NULL),
  ('BS-DOP-CREDITED',  5, NULL, 'решение: депозит уже зачислен', 'send',
   '{"text": "Депозит по заявке {deposit} зачислен. Проверьте баланс"}', NULL, NULL, NULL),
  ('BS-DOP-CANCELLED', 5, NULL, 'решение: заявка отменена', 'send',
   '{"text": "Заявка {deposit} отменена. Чтобы пополнить счёт, создайте новую заявку в боте @mbkassa_rucash_bot"}',
   NULL, NULL, NULL),
  ('BS-WW-CAND',       3, NULL, 'бот: последний вывод игрока', 'bs_ww_candidate', '{"days": 7}', NULL, NULL, NULL),
  ('BS-WW-CONFIRM',    3, NULL, 'бот: «Обращаетесь по выводу …?»', 'ask',
   '{"text": "Обращаетесь по выводу {order}?"}', 'yes', 7200, NULL),
  ('BS-WW-TAKE',       3, NULL, 'бот: вывод подтверждён игроком', 'bs_take', '{}', NULL, NULL, NULL),
  ('BS-WW-PAID',       5, NULL, 'решение: вывод уже выплачен', 'send',
   '{"text": "Вывод {code} выплачен. Проверьте поступление на карту"}', NULL, NULL, NULL);

INSERT INTO as1_transitions (stage, result, origin, next_stage, close, set_category, set_case_type) VALUES
  ('BS-MEL',           'known',     'bot', 'BS-MEL-CONFIRM',   NULL, NULL, NULL),
  ('BS-MEL',           'unknown',   'bot', 'BS-MEL-ASK',       NULL, NULL, NULL),
  ('BS-MEL-CONFIRM',   'yes',       'bot', 'BS-MEL-OK',        NULL, NULL, NULL),
  ('BS-MEL-CONFIRM',   'reply',     'bot', 'BS-MEL-ASK',       NULL, NULL, NULL),
  ('BS-MEL-CONFIRM',   'timeout',   'bot', NULL,           'ignored', NULL, NULL),
  ('BS-MEL-ASK',       'reply',     'bot', 'BS-MEL-SAVE',      NULL, NULL, NULL),
  ('BS-MEL-ASK',       'timeout',   'bot', NULL,           'ignored', NULL, NULL),
  ('BS-MEL-SAVE',      'DOP',       'bot', 'BS-DOP-CAND',      NULL, NULL, NULL),
  ('BS-MEL-SAVE',      'WW',        'bot', 'BS-WW-CAND',       NULL, NULL, NULL),
  ('BS-MEL-SAVE',      'bad',       'bot', 'BS-MEL-ASK',       NULL, NULL, NULL),
  ('BS-MEL-SAVE',      '*',         'bot', 'HANDOVER',         NULL, NULL, NULL),
  ('BS-MEL-OK',        'DOP',       'bot', 'BS-DOP-CAND',      NULL, NULL, NULL),
  ('BS-MEL-OK',        'WW',        'bot', 'BS-WW-CAND',       NULL, NULL, NULL),
  ('BS-MEL-OK',        '*',         'bot', 'HANDOVER',         NULL, NULL, NULL),
  ('BS-DOP-CAND',      'found',     'bot', 'BS-DOP-CONFIRM',   NULL, NULL, NULL),
  ('BS-DOP-CAND',      'none',      'bot', 'DOP-ASK-RECEIPT',  NULL, NULL, NULL),
  ('BS-DOP-CONFIRM',   'yes',       'bot', 'BS-DOP-TAKE',      NULL, NULL, NULL),
  ('BS-DOP-CONFIRM',   'reply',     'bot', 'DOP-ASK-RECEIPT',  NULL, NULL, NULL),
  ('BS-DOP-CONFIRM',   'timeout',   'bot', NULL,           'ignored', NULL, NULL),
  ('BS-DOP-TAKE',      'found',     'bot', 'DOP-STATUS',       NULL, NULL, NULL),
  ('BS-DOP-TAKE',      '*',         'bot', 'DOP-ASK-RECEIPT',  NULL, NULL, NULL),
  ('DOP-STATUS',       'success',   'bot', 'BS-DOP-CREDITED',  NULL, NULL, NULL),
  ('DOP-STATUS',       'cancelled', 'bot', 'BS-DOP-CANCELLED', NULL, NULL, NULL),
  ('BS-DOP-CREDITED',  'sent',      'bot', 'MORE',             NULL, NULL, NULL),
  ('BS-DOP-CANCELLED', 'sent',      'bot', 'MORE',             NULL, NULL, NULL),
  ('BS-WW-CAND',       'found',     'bot', 'BS-WW-CONFIRM',    NULL, NULL, NULL),
  ('BS-WW-CAND',       'none',      'bot', 'WW-ASK-CODE',      NULL, NULL, NULL),
  ('BS-WW-CONFIRM',    'yes',       'bot', 'BS-WW-TAKE',       NULL, NULL, NULL),
  ('BS-WW-CONFIRM',    'reply',     'bot', 'WW-ASK-CODE',      NULL, NULL, NULL),
  ('BS-WW-CONFIRM',    'timeout',   'bot', NULL,           'ignored', NULL, NULL),
  ('BS-WW-TAKE',       'found',     'bot', 'WW-STATUS',        NULL, NULL, NULL),
  ('BS-WW-TAKE',       '*',         'bot', 'WW-ASK-CODE',      NULL, NULL, NULL),
  ('WW-STATUS',        'paid',      'bot', 'BS-WW-PAID',       NULL, NULL, NULL),
  ('WW-STATUS',        'open',      'bot', 'WW<48-FACT',       NULL, NULL, 'WW<48'),
  ('BS-WW-PAID',       'sent',      'bot', 'MORE',             NULL, NULL, NULL),
  -- the topic named (a button «Депозит / Вывод», or the text): the bot asks the MelID and offers the order first
  ('GREET',            'DOP',       'bot', 'BS-MEL',           NULL, 'DOP', 'DOP-GEN'),
  ('GREET',            'WW',        'bot', 'BS-MEL',           NULL, 'WW',  'WW-GEN'),
  ('SORT',             'DOP',       'bot', 'BS-MEL',           NULL, 'DOP', 'DOP-GEN'),
  ('SORT',             'WW',        'bot', 'BS-MEL',           NULL, 'WW',  'WW-GEN'),
  ('ASK-TOPIC',        'DOP',       'bot', 'BS-MEL',           NULL, 'DOP', 'DOP-GEN'),
  ('ASK-TOPIC',        'WW',        'bot', 'BS-MEL',           NULL, 'WW',  'WW-GEN'),
  ('ASK-DOPWW',        'DOP',       'bot', 'BS-MEL',           NULL, 'DOP', 'DOP-GEN'),
  ('ASK-DOPWW',        'WW',        'bot', 'BS-MEL',           NULL, 'WW',  'WW-GEN');

ALTER TABLE as1_drive ADD COLUMN action text NOT NULL DEFAULT 'send' CHECK (action IN ('send', 'click'));
ALTER TABLE as1_drive ADD COLUMN target_msg_id bigint;  -- click: the message with the button (of the account)
ALTER TABLE as1_drive ADD COLUMN priority int NOT NULL DEFAULT 5;
