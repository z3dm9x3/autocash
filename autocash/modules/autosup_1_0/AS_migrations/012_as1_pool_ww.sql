-- AS 1.0: the withdrawal of the pool as of the bot (customer 2026-12-09, D-AS-42, appeal #191):
-- 1. no code in the messages - the newest withdrawal of the player (his TGIDs and MelIDs, 7 days) is offered
--    «Обращаетесь по выводу …?»; no - the code is asked as before;
-- 2. a withdrawal with no ✅ yet is the case WW<48: the factage «до 48 часов», not the operator.

INSERT INTO as1_transitions (stage, result, origin, next_stage, close, set_category, set_case_type) VALUES
  ('WW-FIND',       'no_code', '*', 'BS-WW-CAND',    NULL, NULL, NULL),
  ('BS-WW-CAND',    'found',   '*', 'BS-WW-CONFIRM', NULL, NULL, NULL),
  ('BS-WW-CAND',    'none',    '*', 'WW-ASK-CODE',   NULL, NULL, NULL),
  ('BS-WW-CONFIRM', 'yes',     '*', 'BS-WW-TAKE',    NULL, NULL, NULL),
  ('BS-WW-CONFIRM', 'reply',   '*', 'WW-ASK-CODE',   NULL, NULL, NULL),
  ('BS-WW-CONFIRM', 'timeout', '*', NULL,       'ignored', NULL, NULL),
  ('BS-WW-TAKE',    'found',   '*', 'WW-STATUS',     NULL, NULL, NULL),
  ('BS-WW-TAKE',    '*',       '*', 'WW-ASK-CODE',   NULL, NULL, NULL),
  ('WW-STATUS',     'open',    '*', 'WW<48-FACT',    NULL, NULL, 'WW<48')
ON CONFLICT (stage, result, origin) DO UPDATE SET next_stage = EXCLUDED.next_stage, close = EXCLUDED.close,
  set_category = EXCLUDED.set_category, set_case_type = EXCLUDED.set_case_type;
